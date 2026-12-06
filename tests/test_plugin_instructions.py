"""The plugin's side of the Segmentation Run gate: the run tool is never pre-approved,
so the host asks the Analyst each time, and the instructions forbid calling it unasked."""

from pathlib import Path

PLUGIN_ROOT = Path(__file__).resolve().parents[1]


def test_the_plugin_does_not_pre_approve_the_run_tool() -> None:
    configs = [*(PLUGIN_ROOT / ".claude-plugin").glob("*.json"),
               *(PLUGIN_ROOT / ".claude").glob("**/*.json")]

    assert configs
    for config in configs:
        assert "run_segmentation" not in config.read_text(encoding="utf-8"), config.name


def test_the_instructions_forbid_a_segmentation_run_unless_the_analyst_asks() -> None:
    skill = (PLUGIN_ROOT / "skills" / "discovery" / "SKILL.md").read_text(encoding="utf-8")

    assert "Never call `run_segmentation` unless the Analyst explicitly asks" in skill


SKILL = PLUGIN_ROOT / "skills" / "discovery" / "SKILL.md"


def test_the_interview_instructions_are_host_neutral_markdown() -> None:
    skill = SKILL.read_text(encoding="utf-8")

    # ADR-0002: another MCP host needs only packaging around the same instructions.
    for host_specific in ("Claude", "claude", "slash command", "/discovery"):
        assert host_specific not in skill, host_specific


def test_the_interview_is_conducted_in_the_analysts_language_with_english_artifacts() -> None:
    skill = SKILL.read_text(encoding="utf-8")

    assert "Talk with the Analyst in their language." in skill
    assert "Write every Workspace artifact in English" in skill
    assert "Record every answer and reason in English" in skill


def test_the_interview_instructions_cover_topics_profiling_could_not_answer() -> None:
    skill = SKILL.read_text(encoding="utf-8")

    for tool in ("record_interview_answer", "set_interview_topic_status", "complete_discovery"):
        assert f"`{tool}`" in skill, tool
    assert "Ask only about what Profiling could not answer" in skill
    assert "`uncovered`" in skill


def test_the_instructions_surface_every_discrepancy_and_ask_for_confirmation() -> None:
    skill = SKILL.read_text(encoding="utf-8")

    for tool in ("record_discrepancy", "resolve_discrepancy", "summarize_data_landscape",
                 "confirm_data_landscape"):
        assert f"`{tool}`" in skill, tool
    assert "Show the Analyst every Discrepancy" in skill
    assert "the measured value is the one used" in skill
    assert "Call `confirm_data_landscape` only after they explicitly confirm" in skill


def test_the_instructions_change_the_plan_only_as_the_analyst_asks() -> None:
    skill = SKILL.read_text(encoding="utf-8")

    assert "`update_segmentation_plan`" in skill
    assert "Never override a verdict on your own." in skill
    assert "record their decision as an `override` with their reason" in skill
    assert "A plan edited by hand is checked before it is confirmed or run" in skill


def test_the_resume_step_shows_the_analyst_a_confirmed_plan_edited_since() -> None:
    skill = SKILL.read_text(encoding="utf-8")

    assert "`segmentation_plan.edited_since_confirmation`" in skill
    assert "show the Analyst that the confirmed plan was edited" in skill
    assert "`segmentation_plan.confirmation_recorded`" in skill
    assert "`invalid`" in skill and "`unreadable`" in skill


def test_the_instructions_offer_profiling_again_for_a_stale_plan_and_list_past_runs() -> None:
    skill = SKILL.read_text(encoding="utf-8")

    assert "Stale Plan" in skill
    assert "offer them a fresh round of Profiling" in skill
    assert "`segmentation_plan.stale`" in skill
    assert "`list_segmentation_runs`" in skill


def test_the_instructions_keep_the_llms_narrative_apart_from_the_discovery_report() -> None:
    skill = SKILL.read_text(encoding="utf-8")

    for tool in ("render_discovery_report", "record_report_narrative"):
        assert f"`{tool}`" in skill, tool
    assert "the engine writes every number in it" in skill
    assert "never state a number it did not give" in skill


def test_the_instructions_never_take_a_location_for_the_site() -> None:
    skill = SKILL.read_text(encoding="utf-8")

    assert "a Location, such as a bin or slot, is never the Site" in skill
    assert "Stocking Points are refused when no Site is mapped" in skill
    assert "`share_of_client_items`" in skill and "`client_share_of_class`" in skill


def test_the_instructions_report_class_policies_as_returned_and_label_advice() -> None:
    skill = SKILL.read_text(encoding="utf-8")

    for tool in ("record_advice", "render_class_policies"):
        assert f"`{tool}`" in skill, tool
    assert "Report each Class Policy as returned" in skill
    assert "label it as Advice" in skill
    assert "Advice never carries a number" in skill


def test_the_instructions_ask_for_criticality_rules_then_propose_then_get_confirmation() -> None:
    skill = SKILL.read_text(encoding="utf-8")

    steps = [skill.index(f"`{tool}`") for tool in (
        "record_criticality_rules", "summarize_ved_classes", "propose_ved_classes",
        "confirm_ved_classes",
    )]
    assert steps == sorted(steps)
    assert "Never confirm a VED class on the Analyst's behalf" in skill
    assert "Handling Attributes are never criticality" in skill
    assert "show them how many Items would be left with no VED class" in skill
    assert "before recording their Override" in skill


def _description() -> str:
    front = SKILL.read_text(encoding="utf-8").split("---\n")[1]
    return next(line for line in front.splitlines() if line.startswith("description:"))


def test_the_skill_is_used_when_the_analyst_comes_back_without_naming_it() -> None:
    description = _description()

    for trigger in ("resume", "continue", "I'm back", "run the segmentation", "past results",
                    "in any language", "`inventory-lens/`"):
        assert trigger in description, trigger


def test_the_instructions_look_for_existing_workspaces_before_creating_one() -> None:
    skill = SKILL.read_text(encoding="utf-8")
    first, resume = skill.index("1. **"), skill.index("17. **Resume.**")

    for step in (first, resume):
        assert skill.index("`find_workspaces`", step) < skill.index("\n", step), step
    assert "ask the Analyst which one to open" in skill
    assert "Never create a Workspace, and never redo a finished step" in skill
    assert "Never call `open_workspace` with `create` unless the Analyst has asked" in skill


def test_the_instructions_answer_questions_about_past_results_from_the_engine_alone() -> None:
    skill = SKILL.read_text(encoding="utf-8")
    past = skill[skill.index("16. **Past results"):skill.index("17. **Resume.**")]

    for tool in ("read_segmentation_run", "look_up_items", "list_segmentation_runs"):
        assert f"`{tool}`" in past, tool
    assert "Never read a Segmentation Run's files yourself" in skill
    assert "Every number and every list of Items or Stocking Points" in skill
    assert "Never call `run_segmentation` to answer a question about results." in past
    assert "never present one page as the whole list" in past
    assert "Never count, add up or work out a share" in past
    assert "never work out the differences yourself" in past
    assert "The engine does not compare Segmentation Runs" not in skill


def test_the_instructions_offer_a_run_comparison_and_separate_plan_from_data_changes() -> None:
    skill = SKILL.read_text(encoding="utf-8")
    past = skill[skill.index("16. **Past results"):skill.index("17. **Resume.**")]
    comparison = past[past.index("**Run Comparison.**"):past.index("**Talking about actions.**")]

    assert "`compare_segmentation_runs`" in comparison
    assert "you may offer it once" in comparison
    assert "`plan_changes`" in comparison and "`data_changes`" in comparison
    assert "never a change in the Client's demand" in comparison
    assert "`comparable` is false" in comparison
    assert "Put no Items in chat" in comparison
    assert "`class_changes.csv`" in comparison and "Glossary Sheet" in comparison
    assert "`from_class`" in comparison and "`next_page`" in comparison
    assert "never present one page as the whole list" in comparison
    assert "List Items only when the Analyst asks" in comparison
    assert "Run Comparison" in skill and "Class Change" in skill


def test_advice_is_labelled_and_saved_only_when_the_analyst_asks() -> None:
    skill = SKILL.read_text(encoding="utf-8")

    assert "label them as Advice, apart from the Class Policies" in skill
    assert "Save Advice with `record_advice` only when the Analyst asks you to save it" in skill
    assert "You may add Advice for this organization on a Class Policy with `record_advice`" \
        not in skill


def test_the_skill_is_used_for_questions_about_past_results() -> None:
    description = _description()

    for trigger in ("results of a past run", "what to do with them", "which Items are in a class",
                    "what class an Item is in"):
        assert trigger in description, trigger


def test_numbers_are_given_exactly_and_suggestions_are_labelled_as_advice() -> None:
    skill = SKILL.read_text(encoding="utf-8")

    assert "Give every number exactly as a tool returned it." in skill
    assert 'turn values into a range or an "about"' in skill
    assert "If the Analyst wants a figure no tool returned, say so" in skill
    assert "Anything that suggests what the Analyst should do" in skill
    assert "put it under an Advice label" in skill


def test_lookups_pass_every_filter_the_question_names() -> None:
    skill = SKILL.read_text(encoding="utf-8")

    assert "Pass every filter the question names, such as the Client" in skill
    assert "never derive a count by subtracting or adding others" in skill


def test_new_files_are_measured_proposed_on_and_confirmed_by_the_analyst() -> None:
    skill = SKILL.read_text(encoding="utf-8")
    update = skill[skill.index("18. **New files in an existing Workspace"):]

    assert "Never decide yourself whether new files update a Workspace" in skill
    assert "do not register them" in update
    assert "`measure_data_update`" in update
    assert "ask the Analyst which it is" in update
    assert "Matching columns or dates alone never show it is the same organization" in update
    assert "`confirm_data_update`" in update and "explicit Confirmation" in update
    assert "`field_mapping_to_validate`" in update and "`to_do_again`" in update
    assert "Never ask the Interview again" in update
    assert "`left_out_if_replaced`" in update and "never describe the dates" in update
    assert "carry on at once" in update
    assert "`carried_over`" in update and "`not_carried_over`" in update
    assert "`create: true`" in update and "never inside it" in update
    assert "`data_update`" in skill[skill.index("17. **Resume.**"):skill.index("18. **New")]
    assert "written over a Data Source's own file" in update
    assert "keeps no record of what the file held then" in update
    assert "measure it as a Data Update (step 18)" in skill


def test_the_weekly_checks_measurements_are_shown_as_returned_and_confirmed_by_the_analyst(
) -> None:
    skill = SKILL.read_text(encoding="utf-8")
    resume = skill[skill.index("17. **Resume.**"):skill.index("18. **New")]
    update = skill[skill.index("18. **New files in an existing Workspace"):
                   skill.index("19. **The Weekly Check.**")]
    weekly = skill[skill.index("19. **The Weekly Check.**"):]

    assert "`data_updates_waiting`" in resume
    assert "**Measured by the Weekly Check.**" in update
    assert "do not measure it again" in update
    assert "`new_exports_not_confirmed`" in update and "`more_than_one`" in update
    assert "oldest first" in update
    assert "Never confirm the newest alone" in update
    assert "`set_weekly_check`" in weekly and "`remove_weekly_check`" in weekly
    assert "never the Workspace folder itself" in weekly
    assert "in that same reply" in weekly
    assert "only be scheduled on Windows" in weekly
    assert "setting or removing the Weekly Check" in skill


def test_a_weekly_check_running_another_engine_version_is_reported_and_set_again_only_if_agreed(
) -> None:
    skill = SKILL.read_text(encoding="utf-8")
    resume = skill[skill.index("17. **Resume.**"):skill.index("18. **New")]
    weekly = skill[skill.index("19. **The Weekly Check.**"):]

    assert "`weekly_check.engine_version_differs`" in resume and "as in step 19" in resume
    assert "`weekly_check.engine_version_differs`" in weekly
    assert "`recorded_version` and the `running_version` as returned" in weekly
    assert "set the Weekly Check again, with the same Export Folder, day and time" in weekly
    assert "Once they agree, call `set_weekly_check` in that same reply" in weekly
    assert "Never set it again without their agreement" in weekly
