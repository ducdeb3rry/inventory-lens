"""A Workspace's step reached comes with stable codes the desktop app translates (#101): every
step the engine can report has a code, every code has a string in both languages, and the
English sentence is the same as before."""

from __future__ import annotations

import re
from typing import Any

import pytest

from inventory_lens import server
from inventory_lens.app import strings

BASE: dict[str, Any] = {
    "notice_acknowledged": True, "data_sources_registered": 2, "field_mapping_confirmed": True,
    "data_landscape_confirmed": True, "discovery_complete": True, "segmentation_plan": None,
    "segmentation_runs": 0,
}


def _parts(progress: dict[str, Any] | None = None, **given: Any) -> list[Any]:
    return server._step_parts({**BASE, **(progress or {})}, stale=given.pop("stale", False),
                              **given)


def _sentence(parts: list[Any]) -> str:
    return ", ".join(text for _, _, text in parts)


def _update(step: str | None) -> dict[str, Any]:
    return {"data_sources": [{"data_source": "movements"}, {"data_source": "stock"}],
            "to_do_again": [{"step": name, "done": name != step}
                            for name in server.TO_DO_AGAIN]}


def _every_case() -> list[list[Any]]:
    waiting = [{"file": "a.csv", "measured_by": server.MEASURED_BY_WEEKLY_CHECK},
               {"file": "b.csv", "measured_by": "measure_data_update"}]
    cases = [
        _parts({"notice_acknowledged": False}),
        _parts({"data_sources_registered": 0}),
        _parts({"field_mapping_confirmed": False}),
        _parts({"data_sources_registered": 1, "field_mapping_confirmed": False}),
        _parts({"data_landscape_confirmed": False}),
        _parts({"discovery_complete": False}),
        _parts({"segmentation_plan": "draft"}),
        _parts({"segmentation_plan": "confirmed", "segmentation_runs": 1}, stale=True),
        _parts({"segmentation_plan": "unreadable", "segmentation_runs": 2}),
        _parts(waiting=waiting),
        _parts(not_confirmed=[{"more_than_one": True, "data_source": "stock",
                               "files": ["a", "b"]},
                              {"more_than_one": False, "data_source": "x", "files": ["c"]}]),
        _parts(weekly={"engine_version_differs": True, "recorded_version": "0.1.0",
                       "running_version": "0.2.0"}),
        _parts(update=_update(None)),
    ]
    cases += [_parts(update=_update(step)) for step in server.TO_DO_AGAIN]
    cases.append([(code, values, "") for code, values in [("unreadable", {"problem": "x"})]])
    return cases


def test_every_step_the_engine_can_report_has_a_code() -> None:
    reported = {code for case in _every_case() for code, _, _ in case}
    assert reported == set(server.STEP_CODES)


def test_every_code_has_a_string_in_both_languages() -> None:
    for code in server.STEP_CODES:
        assert f"step.{code}" in strings.ENGLISH, code
        assert f"step.{code}" in strings.VIETNAMESE, code
    assert {key for key in strings.ENGLISH if key.startswith("step.")} <= (
        {f"step.{code}" for code in server.STEP_CODES}
        | {"step.field_mapping_not_confirmed.one", "step.segmentation_runs.one"})


def test_a_codes_string_names_the_values_its_part_reports() -> None:
    for case in _every_case():
        for code, values, _ in case:
            for language in strings.LANGUAGES:
                text = strings.TABLES[language][f"step.{code}"]
                for name in re.findall(r"\{(\w+)\}", text):
                    assert name in values, (language, code, name)


def test_the_english_string_of_a_code_is_the_engines_text() -> None:
    for case in _every_case():
        for code, values, text in case:
            if not text:
                continue
            key = f"step.{code}"
            if values.get("count") == 1 and key + ".one" in strings.ENGLISH:
                key += ".one"
            assert strings.ENGLISH[key].format(**values) == text, code


def test_step_reached_is_unchanged() -> None:
    assert _sentence(_parts({"segmentation_plan": "confirmed", "segmentation_runs": 2})) == (
        "Discovery complete, Segmentation Plan confirmed, 2 Segmentation Runs")
    assert _sentence(_parts({"field_mapping_confirmed": False})) == (
        "2 Data Sources registered, Field Mapping not yet confirmed")
    assert _sentence(_parts({"notice_acknowledged": False})) == (
        "Workspace created, notice not yet acknowledged")
    assert _sentence(_parts(update=_update("profile_data_source"))) == (
        "Data Update of movements and stock confirmed, Profiling to do again")
    assert _sentence(_parts({"segmentation_plan": "draft", "segmentation_runs": 1},
                            stale=True)) == (
        "Discovery complete, Segmentation Plan drafted, a Stale Plan, 1 Segmentation Run")


@pytest.mark.parametrize("parts", [_parts({"segmentation_runs": 3})])
def test_the_codes_are_json_values(parts: list[Any]) -> None:
    assert server.step_reached_code(parts) == [
        {"code": "discovery_complete", "values": {}},
        {"code": "segmentation_runs", "values": {"count": 3}}]
