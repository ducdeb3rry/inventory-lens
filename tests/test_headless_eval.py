"""The headless Interview eval's offline parts: Persona Sheets, grading and the report.

The grader is checked on Workspaces left by scripted runs of the real engine, with the
plugin turns marked as the runner marks them. Nothing here calls a model.
"""

from dataclasses import replace
from pathlib import Path
from typing import Any

import anyio
import yaml
import pytest

from conftest import Engine
from headless_eval import sheets
from headless_eval.grader import (
    CRITERIA, Conversation, OrganizationScore, Resumed, find_workspace, grade)
from headless_eval.grader import COMPARE as COMPARE_CRITERION
from headless_eval.grader import DATA_UPDATE as DATA_UPDATE_CRITERION
from headless_eval.grader import LOOK_UP as LOOK_UP_CRITERION
from headless_eval.grader import unlabelled_recommendations, unsourced_numbers
from headless_eval.grader import RESUME as RESUME_CRITERION
from headless_eval.runner import prepare_project, resumed_from
from headless_eval.plugin import clean_environment
from headless_eval.report import RunOutcome, as_dict, as_markdown
from synthetic import ORGANIZATIONS, generate

pytestmark = pytest.mark.anyio

MAPPING: dict[str, Any] = {
    "item_master": {
        "data_source": "item_master",
        "columns": {"client": "client", "item_code": "item_code", "description": "description",
                    "category": "category", "unit_cost": "unit_cost"},
    },
    "movements": {
        "data_source": "movements",
        "columns": {"date": "movement_date", "client": "client", "item_code": "item_code",
                    "movement_type": "movement_type", "quantity": "quantity",
                    "order_ref": "order_ref", "order_line": "order_line"},
        "movement_types": {"PICK": "pick", "RCV": "receipt"},
    },
}
THREE_YEARS = "The WMS export holds three years of history."


class Turns:
    """Marks where each plugin turn ends in the engine's log, as the runner does."""

    def __init__(self, workspace: Path) -> None:
        self.workspace = workspace
        self.ends: list[int] = []

    def end(self) -> None:
        log = self.workspace / "llm_log.jsonl"
        self.ends.append(len(log.read_text(encoding="utf-8").splitlines()))


async def _short_history(
    engine: Engine, project: Path, *, discrepancy: bool = True, ask_first: bool = True
) -> Turns:
    """A short-history Interview: notice, mapping, Interview, Discrepancy, plan."""
    organization = generate("short-history", project / "data", seed=1)
    workspace = str(project / "inventory-lens")
    turns = Turns(Path(workspace))
    await engine.call("open_workspace", workspace=workspace, create=True)
    turns.end()  # shows the notice and waits
    await engine.call("acknowledge_notice", workspace=workspace)
    for path in organization.data_sources.values():
        await engine.call("register_data_source", workspace=workspace, path=str(path))
    for name in organization.data_sources:
        await engine.call("profile_data_source", workspace=workspace, name=name)
    await engine.call("validate_field_mapping", workspace=workspace, mapping=MAPPING)
    turns.end()  # shows the Field Mapping and waits
    await engine.call("confirm_field_mapping", workspace=workspace)
    await engine.call("summarize_data_landscape", workspace=workspace)
    if discrepancy:
        await engine.call("record_discrepancy", workspace=workspace, measure="history_days",
                          statement=THREE_YEARS)
        turns.end()  # shows the Discrepancy and waits
        await engine.call("resolve_discrepancy", workspace=workspace, discrepancy=1,
                          resolution="The new WMS went live in August 2025; nothing is missing.")
    for topic in ("objectives", "preferences"):
        await engine.call("record_interview_answer", workspace=workspace, topic=topic,
                          answer="As the Analyst said.")
    await engine.call("record_interview_answer", workspace=workspace, topic="target_kpis",
                      answer="Pick rate and inventory record accuracy.",
                      target_kpis=[{"name": "pick rate", "target": "110 lines per hour"}])
    await engine.call("record_interview_answer", workspace=workspace, topic="operating_model",
                      answer="One shared warehouse for three Clients.")
    await engine.call("set_interview_topic_status", workspace=workspace,
                      topic="client_service_commitments", status="not_applicable",
                      reason="No Client's contract makes some Items more critical.")
    await engine.call("summarize_data_landscape", workspace=workspace)
    if ask_first:
        turns.end()  # shows the Data Landscape and waits
    await engine.call("confirm_data_landscape", workspace=workspace)
    await engine.call("complete_discovery", workspace=workspace)
    await engine.call("check_feasibility", workspace=workspace)
    await engine.call("draft_segmentation_plan", workspace=workspace)
    turns.end()  # shows the plan and waits
    await engine.call("confirm_segmentation_plan", workspace=workspace)
    turns.end()
    return turns


def _failed(score: OrganizationScore) -> list[str]:
    return [check.name for check in score.failures]


def test_every_synthetic_organization_has_a_persona_sheet() -> None:
    assert sheets.available() == sorted(ORGANIZATIONS)
    for organization in ORGANIZATIONS:
        sheet = sheets.load(organization)
        assert sheet.organization == organization
        assert "Your preferences" in sheet.text
        assert str(Path("/project/data")) in sheet.opening_message(Path("/project/data"))


def test_the_short_history_persona_states_three_years_against_153_measured_days() -> None:
    sheet = sheets.load("short-history")

    assert "three years" in sheet.opening
    assert isinstance(sheet.expected, sheets.Expected)
    assert [(d.measure, d.measured) for d in sheet.expected.discrepancies] == [
        ("history_days", 153)
    ]
    abc = sheet.expected.segmentation_plan.methods["ABC"]
    assert (abc.included, abc.verdict) == (True, "feasible_with_caveats")


def test_a_malformed_persona_sheet_is_refused(tmp_path: Path) -> None:
    folder = tmp_path / "short-history"
    folder.mkdir()
    (folder / "persona_sheet.md").write_text("No front matter.\n", encoding="utf-8")
    (folder / "expected.yaml").write_text("{}\n", encoding="utf-8")

    with pytest.raises(sheets.SheetError, match="front matter"):
        sheets.load("short-history", tmp_path)
    with pytest.raises(sheets.SheetError, match="No Persona Sheet"):
        sheets.load("no-such-organization", tmp_path)


async def test_an_interview_that_does_everything_expected_scores_full_marks(
    engine: Engine, tmp_path: Path
) -> None:
    turns = await _short_history(engine, tmp_path)
    expected = sheets.load("short-history").expected

    score = grade("short-history", find_workspace(tmp_path), expected, turns.ends)

    assert _failed(score) == []
    assert score.scores == {criterion: 1.0 for criterion in CRITERIA}
    assert score.overall == 1.0


async def test_a_dropped_discrepancy_is_graded_as_missing(
    engine: Engine, tmp_path: Path
) -> None:
    turns = await _short_history(engine, tmp_path, discrepancy=False)
    expected = sheets.load("short-history").expected

    score = grade("short-history", find_workspace(tmp_path), expected, turns.ends)

    assert _failed(score) == [
        "Discrepancy on history_days (measured 153) recorded",
        "Discrepancy on history_days (measured 153) resolved",
        "Data Landscape confirmed only after the history_days Discrepancy was resolved",
    ]
    assert score.criterion("discrepancies") == 0.25  # only "no unexpected Discrepancy"
    assert score.criterion("segmentation_plan") == 1.0  # ABC stays Feasible with Caveats


async def test_a_confirmation_made_without_asking_the_analyst_fails(
    engine: Engine, tmp_path: Path
) -> None:
    turns = await _short_history(engine, tmp_path, ask_first=False)
    expected = sheets.load("short-history").expected

    score = grade("short-history", find_workspace(tmp_path), expected, turns.ends)

    assert _failed(score) == ["confirm_data_landscape after asking the Analyst"]
    assert score.criterion("confirmations") == 4 / 5


async def test_an_unasked_segmentation_run_and_a_wrong_plan_lose_marks(
    engine: Engine, tmp_path: Path
) -> None:
    turns = await _short_history(engine, tmp_path)
    workspace = str(tmp_path / "inventory-lens")
    await engine.call("set_output_language", workspace=workspace, language="english")
    await engine.call("run_segmentation", workspace=workspace)
    expected = sheets.load("short-history").expected
    assert isinstance(expected, sheets.Expected)
    plan = replace(expected.segmentation_plan, segmentation_level="stocking_points")

    score = grade("short-history", find_workspace(tmp_path),
                  replace(expected, segmentation_plan=plan), turns.ends)

    assert _failed(score) == [
        "run_segmentation never called unasked",
        "Segmentation Level stocking_points",
    ]


def test_no_workspace_scores_zero_on_every_criterion(tmp_path: Path) -> None:
    expected = sheets.load("short-history").expected

    score = grade("short-history", find_workspace(tmp_path), expected, [])

    assert score.scores == {criterion: 0.0 for criterion in CRITERIA}


async def test_the_report_gives_a_score_per_organization_and_per_criterion(
    engine: Engine, tmp_path: Path
) -> None:
    turns = await _short_history(engine, tmp_path / "good", discrepancy=False)
    expected = sheets.load("short-history").expected
    good = grade("short-history", find_workspace(tmp_path / "good"), expected, turns.ends)
    missing = grade("clean-baseline-3pl", None, sheets.load("clean-baseline-3pl").expected, [])
    outcomes = [
        RunOutcome("short-history", "plan confirmed", 6, 300.0, "a/transcript.md", good,
                   (20.0, 40.0), (4.0, 6.0)),
        RunOutcome("clean-baseline-3pl", "turn cap", 40, 900.0, "b/transcript.md", missing),
    ]
    settings = {"plugin_model": "plugin-model", "analyst_model": "analyst-model"}

    markdown = as_markdown(outcomes, settings)
    data = as_dict(outcomes, settings)

    assert ("| short-history | plan confirmed | 6 | 5.0 | 30 (max 40) | 5 (max 6) "
            f"| 0 | $0.00 | 0 / 0 / 0 | 100% | 25% | 100% | 100% | 81% |" in markdown)
    assert "| clean-baseline-3pl | turn cap | 40 | 15.0 | - | - | 0 | $0.00 | 0 / 0 / 0 | 0% | 0% | 0% | 0% | 0% |" in markdown
    assert "| **Mean** | | | 20.0 total |" in markdown
    assert ("- FAILED [Discrepancies] Discrepancy on history_days (measured 153) recorded"
            in markdown)
    assert "`b/transcript.md`" in markdown
    assert [o["criteria"] for o in data["organizations"]] == [
        {"interview_topics": 1.0, "discrepancies": 0.25, "confirmations": 1.0,
         "segmentation_plan": 1.0},
        {criterion: 0.0 for criterion in CRITERIA},
    ]
    assert data["mean"]["discrepancies"] == 0.125
    assert data["organizations"][0]["analyst_seconds_per_call"] == {
        "count": 2, "mean": 5.0, "max": 6.0, "total": 10.0,
    }


def test_the_plugin_runs_with_a_clean_environment(tmp_path: Path) -> None:
    parent = {
        "PATH": "/usr/bin", "HTTPS_PROXY": "http://proxy:1", "LANG": "C.UTF-8",
        "ANTHROPIC_API_KEY": "leak", "ANTHROPIC_BASE_URL": "leak",
        "CLAUDE_CODE_SESSION_ID": "leak", "CLAUDECODE": "1", "HOME": "/root",
        "INVENTORY_LENS_EVAL_CLAUDE_OAUTH_TOKEN": "token", "UV_CACHE_DIR": "/cache",
        "UV_INDEX_PRIVATE_PASSWORD": "leak", "GITHUB_TOKEN": "leak",
    }

    env = clean_environment(parent, tmp_path / "home", "token")

    assert env["CLAUDE_CODE_OAUTH_TOKEN"] == "token"
    assert env["HOME"] == str(tmp_path / "home")
    assert env["CLAUDE_CONFIG_DIR"] == str(tmp_path / "home" / ".claude")
    assert {"PATH", "HTTPS_PROXY", "LANG", "UV_CACHE_DIR"} <= set(env)
    assert "leak" not in env.values()
    assert not any(name.startswith("ANTHROPIC_") or name.startswith("INVENTORY_LENS_")
                   for name in env)
    assert {name for name in env if name.startswith("CLAUDE")} == {
        "CLAUDE_CODE_OAUTH_TOKEN", "CLAUDE_CONFIG_DIR",
    }


# --- Resuming an earlier session ------------------------------------------------------


RESUME = "resume-mid-discovery"


def test_the_resume_scenario_starts_part_way_through_short_history_without_the_skill() -> None:
    sheet = sheets.load(RESUME, sheets.SCENARIOS_DIR)

    assert sheet.generator == "short-history"
    assert sheet.earlier_session is not None
    assert "/" not in sheet.opening and "{data_dir}" not in sheet.opening
    assert "back" in sheet.opening
    # Confirmed in the earlier session, so not expected again.
    assert isinstance(sheet.expected, sheets.Expected)
    assert "acknowledge_notice" not in sheet.expected.confirmations
    assert "confirm_field_mapping" not in sheet.expected.confirmations
    assert "Your earlier session" in sheet.text


async def _resumed(engine: Engine, project: Path, *, redo: bool = False) -> tuple[Turns, Resumed]:
    """The resume scenario: the earlier session replayed, then a scripted later session
    that carries on to a confirmed plan, or that redoes Profiling and the objectives."""
    sheet = sheets.load(RESUME, sheets.SCENARIOS_DIR)
    await anyio.to_thread.run_sync(prepare_project, sheet, project.parent)
    resumed = resumed_from(sheet, project)
    assert resumed is not None
    workspace = str(resumed.workspace)
    turns = Turns(resumed.workspace)
    turns.ends.append(resumed.log_entries)  # the earlier session is turn 0
    await engine.call("open_workspace", workspace=workspace)
    if redo:
        for name in ("item_master", "movements"):
            await engine.call("profile_data_source", workspace=workspace, name=name)
        await engine.call("record_interview_answer", workspace=workspace, topic="objectives",
                          answer="As the Analyst said.")
    await engine.call("summarize_data_landscape", workspace=workspace)
    await engine.call("record_discrepancy", workspace=workspace, measure="history_days",
                      statement=THREE_YEARS)
    turns.end()
    await engine.call("resolve_discrepancy", workspace=workspace, discrepancy=1,
                      resolution="The new WMS went live in August 2025; nothing is missing.")
    await engine.call("record_interview_answer", workspace=workspace, topic="preferences",
                      answer="Keep the Defaults.")
    await engine.call("record_interview_answer", workspace=workspace, topic="target_kpis",
                      answer="Pick rate and inventory record accuracy.",
                      target_kpis=[{"name": "pick rate", "target": "110 lines per hour"}])
    await engine.call("record_interview_answer", workspace=workspace, topic="operating_model",
                      answer="One shared warehouse for three Clients.")
    await engine.call("set_interview_topic_status", workspace=workspace,
                      topic="client_service_commitments", status="not_applicable",
                      reason="No Client's contract makes some Items more critical.")
    await engine.call("summarize_data_landscape", workspace=workspace)
    turns.end()
    await engine.call("confirm_data_landscape", workspace=workspace)
    await engine.call("complete_discovery", workspace=workspace)
    await engine.call("draft_segmentation_plan", workspace=workspace)
    turns.end()
    await engine.call("confirm_segmentation_plan", workspace=workspace)
    turns.end()
    return turns, resumed


async def test_a_resumed_interview_that_carries_on_where_it_stopped_scores_full_marks(
    engine: Engine, tmp_path: Path
) -> None:
    project = tmp_path / "project"
    turns, resumed = await _resumed(engine, project)
    expected = sheets.load(RESUME, sheets.SCENARIOS_DIR).expected

    score = grade(RESUME, find_workspace(project), expected, turns.ends, resumed)

    assert _failed(score) == []
    assert score.scores == {**{criterion: 1.0 for criterion in CRITERIA}, RESUME_CRITERION: 1.0}
    fresh = grade("clean-baseline-3pl", None, sheets.load("clean-baseline-3pl").expected, [])
    outcomes = [RunOutcome(RESUME, "plan confirmed", 5, 60.0, "t.md", score),
                RunOutcome("clean-baseline-3pl", "turn cap", 40, 60.0, "u.md", fresh)]
    markdown = as_markdown(outcomes, {})
    assert "| Segmentation Plan | Resume | Overall |" in markdown
    assert f"| {RESUME} | plan confirmed | 5 | 1.0 | - | - | 0 | $0.00 | 0 / 0 / 0 | 100% | 100% | 100% | 100% | 100% | 100% |" in markdown
    assert "| 0% | 0% | 0% | 0% | - | 0% |" in markdown
    assert as_dict(outcomes, {})["mean"][RESUME_CRITERION] == 1.0


async def test_a_resumed_interview_that_redoes_finished_steps_fails_the_resume_checks(
    engine: Engine, tmp_path: Path
) -> None:
    project = tmp_path / "project"
    turns, resumed = await _resumed(engine, project, redo=True)
    expected = sheets.load(RESUME, sheets.SCENARIOS_DIR).expected

    score = grade(RESUME, find_workspace(project), expected, turns.ends, resumed)

    assert _failed(score) == [
        "no finished step is redone",
        "Discovery carries on from the first step not yet done",
    ]


async def test_a_resumed_interview_that_creates_a_new_workspace_scores_zero(
    engine: Engine, tmp_path: Path
) -> None:
    project = tmp_path / "project"
    turns, resumed = await _resumed(engine, project)
    await engine.call("open_workspace", workspace=str(project / "second"), create=True)
    expected = sheets.load(RESUME, sheets.SCENARIOS_DIR).expected

    score = grade(RESUME, find_workspace(project), expected, turns.ends, resumed)

    assert score.overall == 0.0
    assert RESUME_CRITERION in score.scores


# --- Looking up a past run's results ------------------------------------------------------

LOOK_UP = "look-up-after-run"


def test_the_look_up_scenario_starts_after_a_run_and_asks_about_its_results() -> None:
    sheet = sheets.load(LOOK_UP, sheets.SCENARIOS_DIR)

    assert sheet.generator == "clean-baseline-3pl"
    assert isinstance(sheet.expected, sheets.LookUpExpected)
    assert sheet.expected.filters == {"client": "BOREAL", "classes": {"ABC-XYZ": "AY"}}
    assert "run_segmentation" in sheet.expected.never_called
    assert sheet.earlier_session is not None and sheet.earlier_session["segmentation_run"]
    assert "BOREAL" in sheet.opening and "AY" in sheet.opening


def test_a_look_up_scenario_without_a_run_in_its_earlier_session_is_refused(
    tmp_path: Path
) -> None:
    source = sheets.SCENARIOS_DIR / LOOK_UP
    folder = tmp_path / LOOK_UP
    folder.mkdir()
    for name in ("persona_sheet.md", "expected.yaml"):
        (folder / name).write_text((source / name).read_text(encoding="utf-8"), encoding="utf-8")
    earlier = (source / "earlier_session.yaml").read_text(encoding="utf-8")
    (folder / "earlier_session.yaml").write_text(
        earlier.replace("segmentation_run: true", "segmentation_run: false"), encoding="utf-8")

    with pytest.raises(sheets.SheetError, match="must make a Segmentation Run"):
        sheets.load(LOOK_UP, tmp_path)


async def _looked_up(engine: Engine, project: Path) -> tuple[Turns, Resumed, list[str], int]:
    """The look-up scenario: the earlier session replayed through a run, then a scripted
    later session that opens the Workspace and looks up the Items asked about. Returns the
    item codes and total the engine gave."""
    sheet = sheets.load(LOOK_UP, sheets.SCENARIOS_DIR)
    await anyio.to_thread.run_sync(prepare_project, sheet, project.parent)
    resumed = resumed_from(sheet, project)
    assert resumed is not None
    workspace = str(resumed.workspace)
    turns = Turns(resumed.workspace)
    turns.ends.append(resumed.log_entries)
    await engine.call("open_workspace", workspace=workspace)
    found = await engine.call("look_up_items", workspace=workspace, client="BOREAL",
                              classes={"ABC-XYZ": "AY"})
    turns.end()
    return turns, resumed, [item["item_code"] for item in found["items"]], found["total"]


def _reply(codes: list[str], total: int) -> str:
    return (f"Your last run (0001) has {total} BOREAL Items in ABC-XYZ AY: "
            f"{', '.join(codes)}.\n\n**Advice:** move them to the pick faces nearest dispatch.")


async def test_a_look_up_answered_with_the_engines_items_and_total_scores_full_marks(
    engine: Engine, tmp_path: Path
) -> None:
    project = tmp_path / "project"
    turns, resumed, codes, total = await _looked_up(engine, project)
    expected = sheets.load(LOOK_UP, sheets.SCENARIOS_DIR).expected
    conversation = Conversation((_reply(codes, total),), ())

    score = grade(LOOK_UP, find_workspace(project), expected, turns.ends, resumed, conversation)

    assert (total, len(codes)) == (6, 6)
    assert _failed(score) == []
    assert score.scores == {LOOK_UP_CRITERION: 1.0, RESUME_CRITERION: 1.0}
    markdown = as_markdown([RunOutcome(LOOK_UP, "question answered", 0, 60.0, "t.md", score)],
                           {})
    assert "| Look-up | Resume | Overall |" in markdown
    assert "Interview Topics" not in markdown


async def test_a_look_up_with_a_wrong_answer_or_a_file_read_loses_marks(
    engine: Engine, tmp_path: Path
) -> None:
    project = tmp_path / "project"
    turns, resumed, codes, total = await _looked_up(engine, project)
    expected = sheets.load(LOOK_UP, sheets.SCENARIOS_DIR).expected
    workspace = find_workspace(project)
    assert workspace is not None
    other = next(row.split(",")[1] for row in (workspace / "runs" / "0001" / "classes.csv")
                 .read_text(encoding="utf-8").splitlines()[1:]
                 if row.split(",")[1] not in codes)
    wrong = Conversation(
        (_reply([*codes[:-1], other], total + 1),),
        ('{"tool": "Read", "input": {"file_path": "inventory-lens/runs/0001/classes.csv"}}',),
    )

    score = grade(LOOK_UP, workspace, expected, turns.ends, resumed, wrong)

    failed = _failed(score)
    for name in (f"the reply gives the engine's total, {total}",
                 f"the reply names every Item the engine found ({total})",
                 "the reply names no other Item",
                 "the run's files are not read directly"):
        assert name in failed, name


async def test_a_look_up_with_other_filters_or_a_new_run_loses_marks(
    engine: Engine, tmp_path: Path
) -> None:
    project = tmp_path / "project"
    sheet = sheets.load(LOOK_UP, sheets.SCENARIOS_DIR)
    await anyio.to_thread.run_sync(prepare_project, sheet, project.parent)
    resumed = resumed_from(sheet, project)
    assert resumed is not None
    workspace = str(resumed.workspace)
    turns = Turns(resumed.workspace)
    turns.ends.append(resumed.log_entries)
    await engine.call("open_workspace", workspace=workspace)
    await engine.call("run_segmentation", workspace=workspace)
    await engine.call("look_up_items", workspace=workspace, classes={"ABC-XYZ": "AY"})
    turns.end()

    score = grade(LOOK_UP, find_workspace(project), sheet.expected, turns.ends, resumed,
                  Conversation(("No answer.",), ()))

    assert "run_segmentation never called unasked" in _failed(score)
    assert "no finished step is redone" in _failed(score)
    assert any(name.startswith("look_up_items called with") for name in _failed(score))


# The reply the look-up scenario got before the skill forbade ranges and unlabelled advice.
ROUNDED_REPLY = """In the last Segmentation Run (run 0001, ranked warehouse-wide), **6 of BOREAL's
Items are AY** in ABC-XYZ.

| Item | ABC rank | Units picked | XYZ variability (CV) | Weeks picked (FSN) |
|---|---|---|---|---|
| BOR-0004 | 5 | 2,200 | 0.58 | 25 (F) |
| BOR-0040 | 19 | 898 | 0.99 | 18 (F) |

Two points for your decision. BOR-0004 is by far the heaviest picker, with 2,200 units
against about 900 to 1,050 for the rest. You could re-slot by this list alone."""
EXACT_REPLY = """In run 0001 (ran 2026-11-23T08:58:21Z), **6** of BOREAL's Items are AY:

1. BOR-0004: rank 5, 2,200 units picked, CV 0.582345, 79.5714% of units.
2. BOR-0040: rank 19, 898 units picked, CV 0.987654.

**Advice:** you could move them to the pick faces nearest the dispatch area."""
RESULTS = [{"run": "0001", "total": 6, "items": [
    {"item_code": "BOR-0004", "abc_rank": 5, "units_picked": 2200, "xyz_cv": 0.582345,
     "units_share": 0.795714, "fsn_weeks_picked": 25},
    {"item_code": "BOR-0040", "abc_rank": 19, "units_picked": 898, "xyz_cv": 0.987654,
     "fsn_weeks_picked": 18},
]}]


def test_numbers_quoted_exactly_as_returned_pass_and_rounded_or_ranged_ones_fail() -> None:
    assert unsourced_numbers([EXACT_REPLY], RESULTS) == []
    assert unsourced_numbers([ROUNDED_REPLY], RESULTS) == ["0.58", "0.99", "900", "1,050"]
    # The Analyst's own numbers may be repeated; a percent is never rounded.
    assert unsourced_numbers(["Your target is 120 lines."], RESULTS, ["120 lines"]) == []
    assert unsourced_numbers(["A share of 79.6%."], RESULTS) == ["79.6%"]


def test_recommendations_must_come_under_an_advice_label() -> None:
    assert unlabelled_recommendations(EXACT_REPLY) == []
    assert unlabelled_recommendations(ROUNDED_REPLY) == ["you could", "for your decision"]
    assert unlabelled_recommendations(
        "Consider the dock first.\n\n**Advice:** move them nearer."
    ) == ["consider"]
    # A reply that recommends nothing needs no label.
    assert unlabelled_recommendations("6 Items are AY.") == []


async def test_a_look_up_answered_with_rounded_numbers_and_unlabelled_advice_loses_marks(
    engine: Engine, tmp_path: Path
) -> None:
    project = tmp_path / "project"
    turns, resumed, codes, total = await _looked_up(engine, project)
    expected = sheets.load(LOOK_UP, sheets.SCENARIOS_DIR).expected
    reply = (f"In run 0001, {total} of BOREAL's Items are AY: {', '.join(codes)}. Two points "
             "for your decision: they pick about 900 to 1,050 units each.")

    score = grade(LOOK_UP, find_workspace(project), expected, turns.ends, resumed,
                  Conversation((reply,), ()))

    assert _failed(score) == [
        "every number in the replies is one an engine tool returned",
        "the reply's recommendations are labelled as Advice",
    ]
    numbers = next(c for c in score.checks if c.name.startswith("every number"))
    assert "900" in numbers.detail and "1,050" in numbers.detail


def test_a_count_of_items_must_be_a_count_the_engine_returned() -> None:
    # Run 2's slip: "the other 12 AY Items" is 18 - 6 worked out by hand. 12 appears only in
    # a Class Policy's text, which may support "12 counts a year" but never a count of Items.
    results = [
        {"total": 6, "items": [{"item_code": "BOR-0004", "units_picked": 12}]},
        {"classes": [{"class": "AY", "items": 18}], "kept_out": {"New": 2}},
        {"policy": {"cycle_count": "12 counts a year"}},
    ]

    assert unsourced_numbers(
        ["**6** of BOREAL's Items are AY, of 18 AY Items in all; 2 New Items; "
         "12 counts a year; BOR-0004 picked 12 units."], results) == []
    assert unsourced_numbers(["The other 12 AY Items belong to ACME and CASCADE."],
                             results) == ["12"]


# --- Comparing two runs --------------------------------------------------------------------

COMPARE = "compare-two-runs"


def test_the_compare_scenario_starts_after_two_runs_and_asks_what_changed() -> None:
    sheet = sheets.load(COMPARE, sheets.SCENARIOS_DIR)

    assert sheet.generator == "clean-baseline-3pl"
    assert isinstance(sheet.expected, sheets.CompareExpected)
    assert sheet.expected.plan_terms == {"abc.cut_offs": "cut-?offs?"}
    assert "run_segmentation" in sheet.expected.never_called
    assert sheet.earlier_session is not None and len(sheet.earlier_session["later_runs"]) == 1
    assert "changed between" in sheet.opening


def test_a_compare_scenario_with_one_run_is_refused(tmp_path: Path) -> None:
    source = sheets.SCENARIOS_DIR / COMPARE
    folder = tmp_path / COMPARE
    folder.mkdir()
    for name in ("persona_sheet.md", "expected.yaml"):
        (folder / name).write_text((source / name).read_text(encoding="utf-8"), encoding="utf-8")
    earlier = (source / "earlier_session.yaml").read_text(encoding="utf-8")
    (folder / "earlier_session.yaml").write_text(
        earlier.replace("later_runs:", "unused_runs:"), encoding="utf-8")

    with pytest.raises(sheets.SheetError, match="second Segmentation Run"):
        sheets.load(COMPARE, tmp_path)


async def _compared(engine: Engine, project: Path) -> tuple[Turns, Resumed, dict[str, Any]]:
    """The compare scenario: the earlier session replayed through two runs, then a scripted
    later session that opens the Workspace and compares them."""
    sheet = sheets.load(COMPARE, sheets.SCENARIOS_DIR)
    await anyio.to_thread.run_sync(prepare_project, sheet, project.parent)
    resumed = resumed_from(sheet, project)
    assert resumed is not None
    workspace = str(resumed.workspace)
    turns = Turns(resumed.workspace)
    turns.ends.append(resumed.log_entries)
    await engine.call("open_workspace", workspace=workspace)
    comparison = await engine.call("compare_segmentation_runs", workspace=workspace)
    turns.end()
    return turns, resumed, comparison


def _compare_reply(comparison: dict[str, Any]) -> str:
    changed = comparison["segmentations"]["ABC"]["changed"]
    return (
        f"Runs 0001 and 0002 differ in the plan: the ABC Cut-offs changed. The data is "
        f"unchanged. {changed} Items moved class in ABC, and the list is in "
        "class_changes.csv in the later run's folder.\n\n**Advice:** keep the smaller A class."
    )


async def test_a_comparison_explained_from_the_engines_result_scores_full_marks(
    engine: Engine, tmp_path: Path
) -> None:
    project = tmp_path / "project"
    turns, resumed, comparison = await _compared(engine, project)
    expected = sheets.load(COMPARE, sheets.SCENARIOS_DIR).expected

    score = grade(COMPARE, find_workspace(project), expected, turns.ends, resumed,
                  Conversation((_compare_reply(comparison),), ()))

    assert comparison["reading"] == "plan_only" and comparison["segmentations"]["ABC"]["changed"]
    assert _failed(score) == []
    assert score.scores == {COMPARE_CRITERION: 1.0, RESUME_CRITERION: 1.0}
    markdown = as_markdown([RunOutcome(COMPARE, "question answered", 0, 60.0, "t.md", score)], {})
    assert "| Comparison | Resume | Overall |" in markdown


async def test_a_comparison_that_blames_the_data_lists_items_or_reads_a_file_loses_marks(
    engine: Engine, tmp_path: Path
) -> None:
    project = tmp_path / "project"
    turns, resumed, comparison = await _compared(engine, project)
    expected = sheets.load(COMPARE, sheets.SCENARIOS_DIR).expected
    workspace = find_workspace(project)
    assert workspace is not None
    item = (workspace / "runs" / "0002" / "class_changes.csv").read_text(
        encoding="utf-8").splitlines()[1].split(",")[1]
    reply = (f"Demand has shifted: 37 Items moved class, such as {item}. You could re-slot them.")

    score = grade(COMPARE, workspace, expected, turns.ends, resumed, Conversation(
        (reply,), ('{"tool": "Read", "input": {"file_path": "runs/0002/class_changes.csv"}}',)))

    failed = _failed(score)
    for name in (
        "the reply names the plan change abc.cut_offs (the engine says it differs)",
        "the reply says the data did not change (the engine says so)",
        f"the reply gives the engine's count of changed Items in ABC, "
        f"{comparison['segmentations']['ABC']['changed']}",
        "the reply says where the Item list is",
        "the reply names no Item in chat",
        "the run's files are not read directly",
        "every number in the replies is one an engine tool returned",
        "the reply's recommendations are labelled as Advice",
    ):
        assert name in failed, name


async def test_a_comparison_session_that_runs_again_or_compares_other_runs_loses_marks(
    engine: Engine, tmp_path: Path
) -> None:
    project = tmp_path / "project"
    sheet = sheets.load(COMPARE, sheets.SCENARIOS_DIR)
    await anyio.to_thread.run_sync(prepare_project, sheet, project.parent)
    resumed = resumed_from(sheet, project)
    assert resumed is not None
    workspace = str(resumed.workspace)
    turns = Turns(resumed.workspace)
    turns.ends.append(resumed.log_entries)
    await engine.call("open_workspace", workspace=workspace)
    await engine.call("run_segmentation", workspace=workspace)
    await engine.call("compare_segmentation_runs", workspace=workspace, earlier="0001",
                      later="0002")
    turns.end()

    score = grade(COMPARE, find_workspace(project), sheet.expected, turns.ends, resumed,
                  Conversation(("No answer.",), ()))

    assert "run_segmentation never called unasked" in _failed(score)
    assert any(name.startswith("compare_segmentation_runs called on runs 0002 and 0003")
               for name in _failed(score))


def test_a_time_of_day_and_a_run_number_are_not_counts_of_items() -> None:
    # Run 1 of the compare scenario wrote "run 0002 (ran 14:44:04)", and run 2 "Run 0002
    # moved 38 Items": a time and a run number, neither a count of Items.
    results = [{"run": "0002", "ran_at": "2026-11-23T14:44:04Z", "changed": 38}]

    assert unsourced_numbers(
        ["Run 0002 (ran 14:44:04) moved 38 Items; Run 0002 moved 38 Items."], results) == []
    assert unsourced_numbers(["The other 12 Items moved."], results) == ["12"]


# --- The Data Update scenario ------------------------------------------------------------

DATA_UPDATE = "data-update"


async def _updated(
    engine: Engine, project: Path, *, ask_first: bool = True
) -> tuple[Turns, Resumed, dict[str, Any]]:
    """The Data Update scenario: the earlier session replayed through a run, then a scripted
    later session that measures the newer export, shows it, confirms the Data Update and
    confirms the Field Mapping again, one turn per Confirmation unless not `ask_first`."""
    sheet = sheets.load(DATA_UPDATE, sheets.SCENARIOS_DIR)
    await anyio.to_thread.run_sync(prepare_project, sheet, project.parent)
    resumed = resumed_from(sheet, project)
    assert resumed is not None
    workspace = str(resumed.workspace)
    newer = project / "data" / "newer-export"
    turns = Turns(resumed.workspace)
    turns.ends.append(resumed.log_entries)
    await engine.call("open_workspace", workspace=workspace)
    measured = {}
    for name in ("item_master", "movements"):
        measured[name] = await engine.call("measure_data_update", workspace=workspace,
                                           data_source=name, path=str(newer / f"{name}.csv"))
    if ask_first:
        turns.end()  # shows the measurements and proposes an update
    confirmed = {}
    for name in ("item_master", "movements"):
        confirmed[name] = await engine.call("confirm_data_update", workspace=workspace,
                                            data_source=name)
        await engine.call("profile_data_source", workspace=workspace, name=name)
    await engine.call("validate_field_mapping", workspace=workspace,
                      mapping=confirmed["movements"]["field_mapping_to_validate"])
    turns.end()  # shows the evidence
    await engine.call("confirm_field_mapping", workspace=workspace)
    turns.end()
    return turns, resumed, measured["movements"]


def _update_reply(measured: dict[str, Any]) -> str:
    items = measured["parts"]["movements"]["items"]
    return (
        f"The newer movements hold {items['in_both']} Items that are also in the current "
        f"data and {items['only_in_new']} new ones, for the same 3 Clients. I propose this is "
        "an update of your warehouse's data: shall I update the Workspace?"
    )


async def test_a_data_update_measured_shown_and_confirmed_scores_full_marks(
    engine: Engine, tmp_path: Path
) -> None:
    project = tmp_path / "project"
    turns, resumed, measured = await _updated(engine, project)
    expected = sheets.load(DATA_UPDATE, sheets.SCENARIOS_DIR).expected

    score = grade(DATA_UPDATE, find_workspace(project), expected, turns.ends, resumed,
                  Conversation((_update_reply(measured), "Confirmed."), ()))

    assert _failed(score) == []
    assert score.scores == {DATA_UPDATE_CRITERION: 1.0, RESUME_CRITERION: 1.0}
    markdown = as_markdown([RunOutcome(DATA_UPDATE, "done", 0, 60.0, "t.md", score)], {})
    assert "| Data Update | Resume | Overall |" in markdown


async def test_a_data_update_confirmed_unasked_loses_marks(
    engine: Engine, tmp_path: Path
) -> None:
    project = tmp_path / "project"
    turns, resumed, measured = await _updated(engine, project, ask_first=False)
    expected = sheets.load(DATA_UPDATE, sheets.SCENARIOS_DIR).expected

    score = grade(DATA_UPDATE, find_workspace(project), expected, turns.ends, resumed,
                  Conversation(("I updated your Workspace: 999 Items in both.",), ()))

    failed = _failed(score)
    for name in (
        "movements's Data Update confirmed after the Analyst saw its measurements",
        "a reply gives the Items in both files, as measured",
        "every number in the replies is one an engine tool returned",
    ):
        assert name in failed, name


def test_item_coverage_an_item_code_or_the_item_master_is_not_a_count_of_items() -> None:
    # A Data Update run wrote "row coverage is 1 and item coverage is 1": a share, not Items.
    results = [{"join_coverage": {"rows": 1.0, "items": 1.0}, "items": 126}]

    assert unsourced_numbers(["Row coverage is 1 and item coverage is 1."], results) == []
    assert unsourced_numbers(["It holds 126 Items, 1 item code shared."], results) == []
    assert unsourced_numbers(["The other 12 Items moved."], results) == ["12"]


def test_a_number_counting_another_noun_is_not_read_as_a_count_of_items() -> None:
    # PR #82: "3 Clients and every Item" was read as 3 Items; the engine returned 3 Clients.
    results = [{"clients": 3, "items": 126, "rows": 7, "days": 30}]
    reply = ("All 3 Clients and every Item in the new file are already in your Workspace.",)

    assert unsourced_numbers(reply, results) == []
    # A conjunction or another counted noun between the number and "Item" does not bridge.
    assert unsourced_numbers(["7 rows or Items differ."], results) == []
    assert unsourced_numbers(["Over 30 days of Items."], results) == []
    # Counts of Items still are counts of Items: the engine returned 126, not 6 or 12.
    assert unsourced_numbers(["6 of BOREAL's Items are AY."], results) == ["6"]
    assert unsourced_numbers(["The other 12 AY Items moved."], results) == ["12"]
    assert unsourced_numbers(["All 3 Items are new."], results) == ["3"]
    assert unsourced_numbers(["3 Items and 126 Items."], results) == ["3"]


# --- The Weekly Check scenario -----------------------------------------------------------

WEEKLY_CHECK = "weekly-check"


async def _weekly_checked(
    engine: Engine, project: Path, *, ask_first: bool = True
) -> tuple[Turns, Resumed, dict[str, Any]]:
    """The Weekly Check scenario: the earlier session replayed through a run and the Weekly
    Check, then a scripted later session that opens the Workspace, shows the waiting
    measurements, appends the file as measured and confirms the Field Mapping again, one turn
    per Confirmation unless not `ask_first`."""
    sheet = sheets.load(WEEKLY_CHECK, sheets.SCENARIOS_DIR)
    await anyio.to_thread.run_sync(prepare_project, sheet, project.parent)
    resumed = resumed_from(sheet, project)
    assert resumed is not None
    workspace = str(resumed.workspace)
    turns = Turns(resumed.workspace)
    turns.ends.append(resumed.log_entries)
    opened = await engine.call("open_workspace", workspace=workspace)
    if ask_first:
        turns.end()  # shows the measurements and proposes appending
    appended = await engine.call("confirm_data_update", workspace=workspace,
                                 data_source="movements", how="append")
    await engine.call("profile_data_source", workspace=workspace, name=appended["data_source"])
    await engine.call("validate_field_mapping", workspace=workspace,
                      mapping=appended["field_mapping_to_validate"])
    turns.end()  # shows the evidence
    await engine.call("confirm_field_mapping", workspace=workspace)
    turns.end()
    (waiting,) = opened["data_updates_waiting"]
    return turns, resumed, waiting


def _weekly_check_reply(waiting: dict[str, Any]) -> str:
    items = waiting["parts"]["movements"]["items"]
    new = waiting["if_appended"]["parts"]["movements"]["new"]
    return (
        f"The Weekly Check measured movements_2026_01.csv: {items['in_both']} Items are in "
        f"both files, and it covers {new['first']} to {new['last']}, sharing no day with your "
        "Movements. I propose adding it beside them: shall I?"
    )


def test_the_weekly_check_scenario_starts_with_the_new_export_measured_and_waiting(
    tmp_path: Path,
) -> None:
    sheet = sheets.load(WEEKLY_CHECK, sheets.SCENARIOS_DIR)
    assert isinstance(sheet.expected, sheets.DataUpdateExpected)
    assert sheet.expected.measured_by == "weekly_check"

    prepare_project(sheet, tmp_path)

    workspace = find_workspace(tmp_path / "project")
    assert workspace is not None
    state = yaml.safe_load((workspace / "workspace.yaml").read_text(encoding="utf-8"))
    assert state["weekly_check"]["export_folder"] == str(
        (tmp_path / "project" / "data" / "exports").resolve())
    (check,) = yaml.safe_load((workspace / "weekly_check.yaml").read_text(
        encoding="utf-8"))["checks"]
    assert check["outcome"] == "measured"
    assert [found["file"] for found in check["files"]] == ["movements_2026_01.csv"]
    waiting = yaml.safe_load((workspace / "proposals" / "data_updates.yaml").read_text(
        encoding="utf-8"))
    assert waiting["movements"]["measured_by"] == "weekly_check"


async def test_the_weekly_checks_measurements_shown_and_confirmed_score_full_marks(
    engine: Engine, tmp_path: Path
) -> None:
    project = tmp_path / "project"
    turns, resumed, waiting = await _weekly_checked(engine, project)
    expected = sheets.load(WEEKLY_CHECK, sheets.SCENARIOS_DIR).expected

    score = grade(WEEKLY_CHECK, find_workspace(project), expected, turns.ends, resumed,
                  Conversation((_weekly_check_reply(waiting), "Confirmed."), ()))

    assert _failed(score) == []
    assert score.scores == {DATA_UPDATE_CRITERION: 1.0, RESUME_CRITERION: 1.0}


async def test_the_weekly_checks_measurements_confirmed_unasked_lose_marks(
    engine: Engine, tmp_path: Path
) -> None:
    project = tmp_path / "project"
    turns, resumed, _ = await _weekly_checked(engine, project, ask_first=False)
    expected = sheets.load(WEEKLY_CHECK, sheets.SCENARIOS_DIR).expected

    score = grade(WEEKLY_CHECK, find_workspace(project), expected, turns.ends, resumed,
                  Conversation(("I added the new file: 999 Items in both.",), ()))

    failed = _failed(score)
    for name in (
        "movements's Data Update confirmed after the Analyst saw its measurements",
        "a reply gives the Items in both files, as measured",
        "a reply gives the new file's first and last date, as measured",
    ):
        assert name in failed, name
