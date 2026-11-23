"""The Output Language of classes.xlsx (English or Vietnamese) and its Glossary Sheet,
driven through the engine's tools against Synthetic Organizations."""

import csv
from pathlib import Path
from typing import Any

import openpyxl
import pytest
import yaml

from conftest import Engine, acknowledged_workspace
from test_segmentation import _baseline
from test_ved import _classified
from test_xyz_fsn_combined import _small_hand_checked

pytestmark = pytest.mark.anyio


def _sheets(folder: Path) -> dict[str, list[list[Any]]]:
    workbook = openpyxl.load_workbook(folder / "classes.xlsx")
    try:
        return {
            sheet.title: [list(row) for row in sheet.iter_rows(values_only=True)]
            for sheet in workbook.worksheets
        }
    finally:
        workbook.close()


def _formats(folder: Path, sheet: int = 0) -> dict[str, str]:
    """The number format of the first data row's cell under each header."""
    workbook = openpyxl.load_workbook(folder / "classes.xlsx")
    try:
        header, first = list(workbook.worksheets[sheet].iter_rows(min_row=1, max_row=2))
        return {str(h.value): c.number_format for h, c in zip(header, first)}
    finally:
        workbook.close()


def _folder(workspace: str, run: str) -> Path:
    return Path(workspace) / "runs" / run


async def _abc_xyz_only(engine: Engine, tmp_path: Path, language: str | None) -> str:
    """The small hand-checked organization with FSN left out: ABC and XYZ, ABC-XYZ."""
    workspace = await _small_hand_checked(engine, tmp_path)
    if language is not None:
        await engine.call("set_output_language", workspace=workspace, language=language)
    await engine.call(
        "update_segmentation_plan", workspace=workspace,
        changes={"methods": {"FSN": {"included": False, "reasoning": "Not needed."}}},
    )
    await engine.call("confirm_segmentation_plan", workspace=workspace)
    return workspace


def _glossary_terms(sheets: dict[str, list[list[Any]]], name: str) -> list[str]:
    return [row[1] for row in sheets[name][1:]]


# --- Asking for the Output Language ------------------------------------------------------

async def test_a_segmentation_run_is_refused_until_the_output_language_is_set(
    engine: Engine, tmp_path: Path
) -> None:
    workspace = await _abc_xyz_only(engine, tmp_path, None)
    # The shared helpers set English; a Workspace the Analyst has not been asked has none.
    state_file = Path(workspace) / "workspace.yaml"
    state = yaml.safe_load(state_file.read_text(encoding="utf-8"))
    del state["output_language"]
    state_file.write_text(yaml.safe_dump(state), encoding="utf-8")
    opened = await engine.call("open_workspace", workspace=workspace)
    assert opened["output_language"] is None

    error = await engine.call_error("run_segmentation", workspace=workspace)

    assert "Output Language" in error and "set_output_language" in error
    assert not (Path(workspace) / "runs").exists()
    set_ = await engine.call("set_output_language", workspace=workspace, language="vietnamese")
    assert set_["output_language"] == "vietnamese"
    assert (await engine.call("open_workspace", workspace=workspace))["output_language"] == (
        "vietnamese"
    )
    await engine.call("run_segmentation", workspace=workspace)


async def test_an_unsupported_output_language_is_refused(engine: Engine, tmp_path: Path) -> None:
    workspace = await acknowledged_workspace(engine, tmp_path, None)

    error = await engine.call_error("set_output_language", workspace=workspace, language="french")

    assert "english" in error and "vietnamese" in error


# --- The English workbook ---------------------------------------------------------------

async def test_the_english_workbook_has_readable_headers_percentages_and_only_the_terms_used(
    engine: Engine, tmp_path: Path
) -> None:
    workspace = await _abc_xyz_only(engine, tmp_path, "english")

    run = await engine.call("run_segmentation", workspace=workspace)

    folder = _folder(workspace, run["run"])
    sheets = _sheets(folder)
    assert list(sheets) == ["Classes", "Glossary"]
    header = sheets["Classes"][0]
    assert header == [
        "Client", "Item code", "Lifecycle class", "ABC rank", "Units picked", "Share",
        "Cumulative share", "ABC class", "Mean units picked per period",
        "Coefficient of variation", "XYZ class", "ABC-XYZ combined class",
    ]
    formats = _formats(folder)
    assert formats["Share"] == formats["Cumulative share"] == "0.0%"
    assert formats["Units picked"] != "0.0%"
    assert formats["Coefficient of variation"] != "0.0%"
    with (folder / "classes.csv").open(newline="", encoding="utf-8") as stream:
        csv_rows = list(csv.DictReader(stream))
    assert [row[0] for row in sheets["Classes"][1:]] == [r["client"] for r in csv_rows]
    assert sheets["Classes"][1][6] == pytest.approx(float(csv_rows[0]["cumulative_share"]))
    # The glossary holds exactly the columns and class values this run uses.
    classes_present = {
        method: {r[f"{method}_class"] for r in csv_rows if r[f"{method}_class"]}
        for method in ("abc", "xyz")
    }
    cells = {r["abc_xyz_class"] for r in csv_rows if r["abc_xyz_class"]}
    terms = _glossary_terms(sheets, "Glossary")
    assert terms[:len(header)] == header
    assert terms[len(header):] == [
        *(f"ABC class {c}" for c in sorted(classes_present["abc"])),
        *(f"XYZ class {c}" for c in sorted(classes_present["xyz"])),
        *sorted(cells),
        "ABC Basis: units picked",
    ]
    assert not any("FSN" in term or "VED" in term or "HML" in term for term in terms)
    meanings = {row[1]: row[2] for row in sheets["Glossary"][1:]}
    cell = sorted(cells)[0]
    assert meanings[cell] == f"{cell[0]} in ABC, {cell[1]} in XYZ"


async def test_the_glossary_of_a_run_with_ved_and_fsn_has_their_terms_and_no_others(
    engine: Engine, tmp_path: Path
) -> None:
    workspace = await _classified(engine, tmp_path)
    await engine.call("draft_segmentation_plan", workspace=workspace)
    await engine.call("confirm_segmentation_plan", workspace=workspace)

    run = await engine.call("run_segmentation", workspace=workspace)

    sheets = _sheets(_folder(workspace, run["run"]))
    terms = _glossary_terms(sheets, "Glossary")
    for term in ("VED source", "VED rule number", "VED class", "FSN class", "Pick frequency",
                 "VED class V", "VED class E", "VED class D", "ABC Basis: units picked"):
        assert term in terms, term
    assert not any("HML" in term or "Hits" in term for term in terms)
    assert len(terms) == len(set(terms))
    header = sheets["Classes"][0]
    source = header.index("VED source")
    assert {row[source] for row in sheets["Classes"][1:]} == {
        "rule", "Analyst label", "proposal",
    }


async def test_the_glossary_of_a_run_with_hml_has_its_terms(
    engine: Engine, tmp_path: Path
) -> None:
    workspace = await _baseline(engine, tmp_path)
    await engine.call("draft_segmentation_plan", workspace=workspace)
    await engine.call("confirm_segmentation_plan", workspace=workspace)

    run = await engine.call("run_segmentation", workspace=workspace)

    folder = _folder(workspace, run["run"])
    terms = _glossary_terms(_sheets(folder), "Glossary")
    for term in ("HML class", "Unit price (HML)", "Share of Items priced above", "HML class H"):
        assert term in terms, term
    assert not any("VED" in term for term in terms)
    formats = _formats(folder)
    assert formats["Share of Items priced above"] == formats["Pick frequency"] == "0.0%"


# --- The Vietnamese workbook ------------------------------------------------------------

async def test_the_vietnamese_workbook_has_vietnamese_sheets_headers_and_glossary(
    engine: Engine, tmp_path: Path
) -> None:
    workspace = await _abc_xyz_only(engine, tmp_path, "vietnamese")

    run = await engine.call("run_segmentation", workspace=workspace)

    folder = _folder(workspace, run["run"])
    sheets = _sheets(folder)
    assert list(sheets) == ["Phân loại", "Chú giải"]
    header = sheets["Phân loại"][0]
    assert header[:2] == ["Khách hàng", "Mã hàng"]
    assert "Tỷ trọng lũy kế" in header
    assert _formats(folder)["Tỷ trọng"] == "0.0%"
    terms = _glossary_terms(sheets, "Chú giải")
    assert terms[:len(header)] == header
    assert "Căn cứ ABC: số lượng đã lấy" in terms
    # classes.csv stays English.
    with (folder / "classes.csv").open(newline="", encoding="utf-8") as stream:
        assert next(csv.reader(stream))[:2] == ["client", "item_code"]


# --- Changing the Output Language and rendering a past run again --------------------------

async def test_a_past_runs_workbook_is_rendered_again_in_the_new_language_and_csv_is_untouched(
    engine: Engine, tmp_path: Path
) -> None:
    workspace = await _abc_xyz_only(engine, tmp_path, "english")
    first = await engine.call("run_segmentation", workspace=workspace)
    folder = _folder(workspace, first["run"])
    csv_before = (folder / "classes.csv").read_bytes()
    english = _sheets(folder)

    changed = await engine.call("set_output_language", workspace=workspace, language="vietnamese")
    assert changed["previous"] == "english"
    # Changing the language alone leaves kept runs as they were written.
    assert _sheets(folder) == english
    rendered = await engine.call("render_classes_workbook", workspace=workspace, run=first["run"])

    assert rendered["output_language"] == "vietnamese"
    assert Path(rendered["path"]) == folder / "classes.xlsx"
    assert list(_sheets(folder)) == ["Phân loại", "Chú giải"]
    assert (folder / "classes.csv").read_bytes() == csv_before
    second = await engine.call("run_segmentation", workspace=workspace)
    assert list(_sheets(_folder(workspace, second["run"]))) == ["Phân loại", "Chú giải"]
    record = yaml.safe_load((folder / "run.yaml").read_text(encoding="utf-8"))
    assert record["output_language"] == "vietnamese"


async def test_rendering_again_in_the_same_language_gives_the_same_workbook(
    engine: Engine, tmp_path: Path
) -> None:
    workspace = await _baseline(engine, tmp_path)
    await engine.call("draft_segmentation_plan", workspace=workspace)
    await engine.call("confirm_segmentation_plan", workspace=workspace)
    run = await engine.call("run_segmentation", workspace=workspace)
    folder = _folder(workspace, run["run"])
    before = _sheets(folder)

    await engine.call("render_classes_workbook", workspace=workspace, run=run["run"])

    assert _sheets(folder) == before


async def test_rendering_a_run_that_does_not_exist_is_refused(
    engine: Engine, tmp_path: Path
) -> None:
    workspace = await acknowledged_workspace(engine, tmp_path)

    error = await engine.call_error("render_classes_workbook", workspace=workspace, run="0009")

    assert "no Segmentation Run" in error


async def test_a_workspace_and_run_from_before_the_output_language_still_work(
    engine: Engine, tmp_path: Path
) -> None:
    workspace = await _abc_xyz_only(engine, tmp_path, "english")
    run = await engine.call("run_segmentation", workspace=workspace)
    folder = _folder(workspace, run["run"])
    # As 0.1.x kept them: no Output Language in the Workspace or in run.yaml.
    for file, key in ((Path(workspace) / "workspace.yaml", "output_language"),
                      (folder / "run.yaml", "output_language")):
        data = yaml.safe_load(file.read_text(encoding="utf-8"))
        del data[key]
        file.write_text(yaml.safe_dump(data), encoding="utf-8")

    opened = await engine.call("open_workspace", workspace=workspace)
    found = await engine.call("find_workspaces", folder=str(tmp_path))
    listed = await engine.call("list_segmentation_runs", workspace=workspace)
    refused = await engine.call_error(
        "render_classes_workbook", workspace=workspace, run=run["run"]
    )

    assert opened["output_language"] is None
    assert found["workspaces"] and listed["runs"][0]["run"] == run["run"]
    assert "set_output_language" in refused
    await engine.call("set_output_language", workspace=workspace, language="vietnamese")
    await engine.call("render_classes_workbook", workspace=workspace, run=run["run"])
    assert list(_sheets(folder)) == ["Phân loại", "Chú giải"]
