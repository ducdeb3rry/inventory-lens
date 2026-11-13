"""Class Policies from the Policy Library, and Advice kept apart from them, driven through
the engine's tools against Synthetic Organizations."""

import shutil
from pathlib import Path
from typing import Any

import pytest
import yaml

from conftest import Engine
from test_segmentation import _baseline
from test_ved import OVERRIDE, _classified, _overridden
from test_xyz_fsn_combined import _small_hand_checked

pytestmark = pytest.mark.anyio

DEFAULTS_DIR = Path(__file__).resolve().parents[1] / "src" / "inventory_lens" / "defaults"
PARTS = [
    "storage_zone", "cycle_count_frequency", "event_triggered_counts", "pick_face",
    "pick_face_replenishment", "slow_and_non_moving_review",
]
REASON = "Asked by the Analyst."


def _yaml(path: Path) -> dict[str, Any]:
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    assert isinstance(data, dict)
    return data


def _library() -> dict[str, Any]:
    library = _yaml(DEFAULTS_DIR / "base.yaml")["policy_library"]
    assert isinstance(library, dict)
    return library


def _given(entry: dict[str, Any], origin: str) -> dict[str, Any]:
    """A Policy Library value as a Class Policy gives it."""
    return {"value": entry["value"], "source": entry["source"],
            "reasoning": entry["reasoning"], "from": origin}


def _expected(*sources: tuple[str, str, dict[str, Any]]) -> dict[str, Any]:
    """The Class Policy taken straight from the Policy Library: each part from the first of
    `sources` (label, class, entry) with a value for it, else every class's, else none."""
    every_class = _library()["every_class"]
    policy: dict[str, Any] = {}
    for part in PARTS:
        found = [(label, class_, entry[part]) for label, class_, entry in sources
                 if part in entry]
        if found:
            label, class_, value = found[0]
            policy[part] = _given(value, f"{label} {class_}")
        elif part in every_class:
            policy[part] = _given(every_class[part], "every class")
        else:
            policy[part] = {"value": None}
    return policy


def _values(policy: dict[str, Any]) -> dict[str, Any]:
    """The policy with only its values and origins, the statement of no policy dropped."""
    return {
        part: {key: value for key, value in entry.items() if key != "no_policy"}
        for part, entry in policy.items()
    }


async def _run(engine: Engine, workspace: str) -> dict[str, Any]:
    await engine.call("confirm_segmentation_plan", workspace=workspace)
    return await engine.call("run_segmentation", workspace=workspace)


async def _baseline_run(engine: Engine, tmp_path: Path) -> tuple[str, dict[str, Any]]:
    workspace = await _baseline(engine, tmp_path)
    await engine.call("draft_segmentation_plan", workspace=workspace)
    return workspace, await _run(engine, workspace)


# --- The baseline: every policy value is the Policy Library's ------------------------------

async def test_the_baseline_run_gives_every_class_its_policy_exactly_as_the_policy_library(
    engine: Engine, tmp_path: Path
) -> None:
    workspace, run = await _baseline_run(engine, tmp_path)

    policies = run["class_policies"]
    library = _library()
    classes = library["classes"]
    assert policies["policy_library_version"] == _yaml(DEFAULTS_DIR / "base.yaml")["version"]
    # VED is left out of the baseline's plan: it has no Criticality Rules.
    assert {method: list(found) for method, found in policies["methods"].items()} == {
        "ABC": ["A", "B", "C"], "XYZ": ["X", "Y", "Z"], "FSN": ["F", "S", "N"],
        "HML": ["H", "M", "L"],
    }
    for class_ in ("A", "B", "C"):
        assert _values(policies["methods"]["ABC"][class_]["policy"]) == _expected(
            ("ABC", class_, classes["ABC"][class_])
        ), class_
    for class_ in ("F", "S", "N"):
        assert _values(policies["methods"]["FSN"][class_]["policy"]) == _expected(
            ("FSN", class_, classes["FSN"][class_])
        ), class_
    # The research gives no policy by unit price: HML's classes have none, said plainly.
    for class_ in ("H", "M", "L"):
        assert policies["methods"]["HML"][class_] == {
            "policy": None,
            "no_policy": f"The Policy Library has no Class Policy for HML {class_}.",
        }
    assert _values(policies["methods"]["XYZ"]["Z"]["policy"]) == _expected(
        ("XYZ", "Z", classes["XYZ"]["Z"])
    )
    for class_ in ("New", "Obsolete"):
        assert _values(policies["lifecycle_classes"][class_]["policy"]) == _expected(
            ("Lifecycle Class", class_, library["lifecycle_classes"][class_])
        ), class_
    # Every ABC-XYZ cell: Z's Pick-Face Replenishment overrules the ABC class's; every other
    # part is the ABC class's.
    cells = policies["combined_segmentations"]["ABC-XYZ"]
    assert list(cells) == ["AX", "AY", "AZ", "BX", "BY", "BZ", "CX", "CY", "CZ"]
    for cell, entry in cells.items():
        abc, xyz = cell
        assert entry["classes"] == {"ABC": abc, "XYZ": xyz}
        sources = [("ABC", abc, classes["ABC"][abc])]
        if xyz in classes["XYZ"]:
            sources.insert(0, ("XYZ", xyz, classes["XYZ"][xyz]))
        assert _values(entry["policy"]) == _expected(*sources), cell
    # They are frozen in the run folder as returned.
    folder = Path(workspace) / "runs" / run["run"]
    assert _yaml(folder / "class_policies.yaml") == policies


async def test_a_combined_cell_takes_fsn_ns_storage_zone_over_its_abc_class(
    engine: Engine, tmp_path: Path
) -> None:
    workspace = await _small_hand_checked(engine, tmp_path)
    await engine.call(
        "update_segmentation_plan", workspace=workspace,
        changes={"choices": {"combined_segmentations": {
            "value": ["ABC-FSN", "ABC-XYZ-FSN"], "reasoning": REASON,
        }}},
    )

    run = await _run(engine, workspace)

    resolution = run["class_policies"]["resolution"]
    assert resolution["order"] == ["FSN", "XYZ", "ABC"]
    assert resolution["source"].startswith("convention, no source")
    an = run["class_policies"]["combined_segmentations"]["ABC-FSN"]["AN"]["policy"]
    assert (an["storage_zone"]["value"], an["storage_zone"]["from"]) == ("reserve", "FSN N")
    assert an["cycle_count_frequency"]["from"] == "FSN N"
    assert an["pick_face"]["value"] == "none"
    af = run["class_policies"]["combined_segmentations"]["ABC-FSN"]["AF"]["policy"]
    assert (af["storage_zone"]["value"], af["storage_zone"]["from"]) == ("golden", "ABC A")
    assert af["slow_and_non_moving_review"]["from"] == "FSN F"
    # In three methods, N still overrules Z's Pick-Face Replenishment: no Pick Face at all.
    azn = run["class_policies"]["combined_segmentations"]["ABC-XYZ-FSN"]["AZN"]["policy"]
    assert azn["pick_face_replenishment"]["from"] == "FSN N"
    azf = run["class_policies"]["combined_segmentations"]["ABC-XYZ-FSN"]["AZF"]["policy"]
    assert azf["pick_face_replenishment"]["from"] == "XYZ Z"


async def test_abc_on_another_abc_basis_gets_its_classs_policy(
    engine: Engine, tmp_path: Path
) -> None:
    # The research keys policies to the ABC class on the plan's ABC Basis, whatever it is.
    workspace = await _baseline(engine, tmp_path)
    await engine.call("draft_segmentation_plan", workspace=workspace)
    await engine.call("update_segmentation_plan", workspace=workspace, changes={
        "methods": {"ABC": {"parameters": {"abc.basis": {"value": "hits", "reasoning": REASON}}}},
    })

    run = await _run(engine, workspace)

    classes = _library()["classes"]["ABC"]
    for class_ in ("A", "B", "C"):
        assert _values(run["class_policies"]["methods"]["ABC"][class_]["policy"]) == _expected(
            ("ABC", class_, classes[class_])
        ), class_


async def test_a_class_with_no_entry_in_the_policy_library_says_it_has_no_policy(
    engine: Engine, tmp_path: Path
) -> None:
    _, run = await _baseline_run(engine, tmp_path)

    xyz = run["class_policies"]["methods"]["XYZ"]
    assert xyz["X"] == {
        "policy": None, "no_policy": "The Policy Library has no Class Policy for XYZ X.",
    }
    # A part no class in the cell has a value for has no policy, said plainly.
    review = run["class_policies"]["combined_segmentations"]["ABC-XYZ"]["AX"]["policy"][
        "slow_and_non_moving_review"
    ]
    assert review["value"] is None
    assert review["no_policy"] == (
        "The Policy Library has no review of slow and non-moving stock for ABC A and XYZ X."
    )


async def test_items_with_a_lifecycle_class_get_that_classs_policy(
    engine: Engine, tmp_path: Path
) -> None:
    _, run = await _baseline_run(engine, tmp_path)

    new = run["class_policies"]["lifecycle_classes"]["New"]
    assert new["applies_to"] == (
        "Items (or Stocking Points) with the Lifecycle Class New, in place of the Class "
        "Policy of any other class they have"
    )
    assert new["policy"]["storage_zone"]["value"] == "standard"
    obsolete = run["class_policies"]["lifecycle_classes"]["Obsolete"]["policy"]
    assert obsolete["slow_and_non_moving_review"]["value"] == "raised with the Client"


async def test_the_class_policies_are_rendered_with_every_value_and_its_source(
    engine: Engine, tmp_path: Path
) -> None:
    workspace, run = await _baseline_run(engine, tmp_path)

    rendered = await engine.call("render_class_policies", workspace=workspace, run=run["run"])

    path = Path(workspace) / "runs" / run["run"] / "class_policies.md"
    assert rendered["path"] == str(path)
    assert path.read_text(encoding="utf-8") == rendered["markdown"]
    assert [s["section"] for s in rendered["sections"]] == [
        "resolution", "Lifecycle Class", "ABC", "XYZ", "FSN", "HML", "ABC-XYZ",
    ]
    assert {s["kind"] for s in rendered["sections"]} == {"deterministic"}
    abc = next(s for s in rendered["sections"] if s["section"] == "ABC")["markdown"]
    assert "| A | golden | 12 counts a year |" in abc
    assert "A, Storage Zone (from ABC A): convention, no source" in abc
    xyz = next(s for s in rendered["sections"] if s["section"] == "XYZ")["markdown"]
    assert "The Policy Library has no Class Policy for XYZ X." in xyz


# --- Frozen with the run ----------------------------------------------------------------------

async def test_a_past_run_keeps_the_policies_it_was_given_after_the_defaults_change(
    engine: Engine, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    workspace, first = await _baseline_run(engine, tmp_path)
    changed = tmp_path / "changed-defaults"
    shutil.copytree(DEFAULTS_DIR, changed)
    base = _yaml(changed / "base.yaml")
    base["version"] = "9.0.0"
    base["policy_library"]["classes"]["ABC"]["A"]["storage_zone"]["value"] = "standard"
    (changed / "base.yaml").write_text(yaml.safe_dump(base, sort_keys=False))
    from inventory_lens import defaults  # the shipped Defaults, swapped for the test only
    monkeypatch.setattr(defaults, "DIRECTORY", changed)

    second = await engine.call("run_segmentation", workspace=workspace)
    rendered = await engine.call("render_class_policies", workspace=workspace, run=first["run"])
    listed = await engine.call("list_segmentation_runs", workspace=workspace)

    def zone(policies: dict[str, Any]) -> str:
        return str(policies["methods"]["ABC"]["A"]["policy"]["storage_zone"]["value"])

    assert zone(second["class_policies"]) == "standard"
    assert zone(_yaml(Path(first["folder"]) / "class_policies.yaml")) == "golden"
    assert "| A | golden |" in rendered["markdown"]
    assert "Defaults " + first["class_policies"]["policy_library_version"] in rendered["markdown"]
    assert [run["policy_library_version"] for run in listed["runs"]] == [
        first["class_policies"]["policy_library_version"], "9.0.0",
    ]


# --- Advice -----------------------------------------------------------------------------------

ADVICE = (
    "Heavy Items in this class are best kept at waist level within the golden zone, since "
    "the Analyst says pickers lift cases by hand."
)


async def test_advice_is_stored_apart_and_rendered_in_its_own_section_labelled_as_advice(
    engine: Engine, tmp_path: Path
) -> None:
    workspace, run = await _baseline_run(engine, tmp_path)
    folder = Path(workspace) / "runs" / run["run"]
    policies_before = (folder / "class_policies.yaml").read_text(encoding="utf-8")
    before = await engine.call("render_class_policies", workspace=workspace, run=run["run"])

    recorded = await engine.call(
        "record_advice", workspace=workspace, run=run["run"], segmentation="ABC",
        class_name="A", advice=ADVICE,
    )
    rendered = await engine.call("render_class_policies", workspace=workspace, run=run["run"])

    assert recorded == {"advice": {"ABC": ["A"]}}
    stored = _yaml(folder / "advice.yaml")["advice"]["ABC"]["A"]
    assert stored["advice"] == ADVICE
    assert stored["written_for"].startswith("sha256:")
    # The Class Policies are untouched; the deterministic sections render the same.
    assert (folder / "class_policies.yaml").read_text(encoding="utf-8") == policies_before
    assert [s for s in rendered["sections"] if s["kind"] == "deterministic"] == before["sections"]
    names = [(s["section"], s["kind"]) for s in rendered["sections"]]
    assert names.index(("ABC:A", "advice")) == names.index(("ABC", "deterministic")) + 1
    advice = next(s for s in rendered["sections"] if s["kind"] == "advice")
    assert advice["title"] == "Advice: ABC A"
    assert advice["markdown"].startswith("### Advice: ABC A (written by the LLM)")
    assert ADVICE in advice["markdown"]
    assert "carries no policy numbers" in advice["markdown"]


async def test_advice_on_a_combined_cell_and_a_lifecycle_class_replaces_earlier_advice(
    engine: Engine, tmp_path: Path
) -> None:
    workspace, run = await _baseline_run(engine, tmp_path)
    for segmentation, class_, text in (
        ("ABC-XYZ", "AZ", "An early version."),
        ("Lifecycle Class", "New", "Watch launches the Client announces ahead of time."),
        ("ABC-XYZ", "AZ", "Promotions drive these spikes; ask the Client for their calendar."),
    ):
        recorded = await engine.call(
            "record_advice", workspace=workspace, run=run["run"], segmentation=segmentation,
            class_name=class_, advice=text,
        )

    assert recorded == {"advice": {"Lifecycle Class": ["New"], "ABC-XYZ": ["AZ"]}}
    rendered = await engine.call("render_class_policies", workspace=workspace, run=run["run"])
    assert "An early version." not in rendered["markdown"]
    assert "Promotions drive these spikes" in rendered["markdown"]
    assert [s["title"] for s in rendered["sections"] if s["kind"] == "advice"] == [
        "Advice: Lifecycle Class New", "Advice: ABC-XYZ AZ",
    ]


@pytest.mark.parametrize("advice, found", [
    ("Count these 12 times a year.", "'1'"),
    ("Count these twelve times a year.", "'twelve'"),
    ("Keep about 80% of picks here.", "'8'"),
])
async def test_advice_with_a_number_is_refused(
    engine: Engine, tmp_path: Path, advice: str, found: str
) -> None:
    workspace, run = await _baseline_run(engine, tmp_path)

    error = await engine.call_error(
        "record_advice", workspace=workspace, run=run["run"], segmentation="ABC",
        class_name="A", advice=advice,
    )

    assert "Advice never carries policy numbers" in error
    assert found in error
    assert not (Path(workspace) / "runs" / run["run"] / "advice.yaml").exists()


async def test_advice_on_a_class_or_run_that_does_not_exist_is_refused(
    engine: Engine, tmp_path: Path
) -> None:
    workspace, run = await _baseline_run(engine, tmp_path)

    unknown_method = await engine.call_error(
        "record_advice", workspace=workspace, run=run["run"], segmentation="VED",
        class_name="V", advice=ADVICE,
    )
    unknown_class = await engine.call_error(
        "record_advice", workspace=workspace, run=run["run"], segmentation="ABC",
        class_name="D", advice=ADVICE,
    )
    unknown_run = await engine.call_error(
        "record_advice", workspace=workspace, run="0042", segmentation="ABC",
        class_name="A", advice=ADVICE,
    )

    assert "no Class Policies for 'VED'" in unknown_method and "ABC-XYZ" in unknown_method
    assert "no class 'D'" in unknown_class and "A, B, C" in unknown_class
    assert "no Segmentation Run '0042'" in unknown_run


# --- VED: no entry in the Policy Library -------------------------------------------------------

async def _ved_run(engine: Engine, workspace: str, **methods: Any) -> dict[str, Any]:
    await engine.call("update_segmentation_plan", workspace=workspace, changes={
        **({"methods": methods} if methods else {}),
        "choices": {"combined_segmentations": {
            "value": ["ABC-XYZ", "ABC-VED"], "reasoning": REASON,
        }},
    })
    return await _run(engine, workspace)


async def test_ved_classes_have_no_policy_and_abc_ved_cells_take_the_abc_classs(
    engine: Engine, tmp_path: Path
) -> None:
    workspace = await _classified(engine, tmp_path)
    await engine.call("draft_segmentation_plan", workspace=workspace)

    run = await _ved_run(engine, workspace)

    policies = run["class_policies"]
    # The organization has no unit price, so HML is left out of its plan.
    assert list(policies["methods"]) == ["ABC", "XYZ", "VED", "FSN"]
    for class_ in ("V", "E", "D"):
        assert policies["methods"]["VED"][class_] == {
            "policy": None,
            "no_policy": f"The Policy Library has no Class Policy for VED {class_}.",
        }
    # VED is outside the resolution order, and has no values: each ABC-VED cell takes every
    # part the ABC class has, and names both classes where neither has a value.
    classes = _library()["classes"]["ABC"]
    cells = policies["combined_segmentations"]["ABC-VED"]
    assert list(cells) == ["AV", "AE", "AD", "BV", "BE", "BD", "CV", "CE", "CD"]
    for cell, entry in cells.items():
        abc, ved = cell
        assert entry["classes"] == {"ABC": abc, "VED": ved}
        assert _values(entry["policy"]) == _expected(("ABC", abc, classes[abc])), cell
        assert entry["policy"]["slow_and_non_moving_review"]["no_policy"] == (
            f"The Policy Library has no review of slow and non-moving stock for ABC {abc} "
            f"and VED {ved}."
        ), cell


async def test_a_run_under_an_override_of_ved_still_gets_every_class_policy(
    engine: Engine, tmp_path: Path
) -> None:
    # Only 4 of the 8 Items have a VED class: the rest have no ABC-VED class, but every
    # class and cell still gets its Class Policy, which does not depend on the Items in it.
    workspace = await _overridden(engine, tmp_path)

    run = await _ved_run(engine, workspace, VED={"override": OVERRIDE})

    assert run["class_summary"]["VED"]["override"]["reason"] == OVERRIDE
    policies = run["class_policies"]
    assert policies["methods"]["VED"]["E"]["policy"] is None
    assert len(policies["combined_segmentations"]["ABC-VED"]) == 9
    assert policies["combined_segmentations"]["ABC-VED"]["AE"]["policy"]["storage_zone"] == (
        policies["methods"]["ABC"]["A"]["policy"]["storage_zone"]
    )
    rendered = await engine.call("render_class_policies", workspace=workspace, run=run["run"])
    assert [s["section"] for s in rendered["sections"]] == [
        "resolution", "Lifecycle Class", "ABC", "XYZ", "VED", "FSN", "ABC-XYZ", "ABC-VED",
    ]
