"""The app's LLM settings (ADR-0007): the provider and model chosen per Workspace and recorded
in it, the Analyst's API keys behind their password, and the one-time notice naming the
Workspace's vendor, shown in the engine's own dialog through the page.

The app's server runs for real on 127.0.0.1, as in test_app_server, and is spoken to as the
page speaks to it."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
import yaml

from inventory_lens.app import keys as key_store
from inventory_lens.app import providers
from test_app_server import Running, app  # noqa: F401 - the running app, as a fixture

PASSWORD = "a long enough password"
GEMINI_KEY = "AIzaSyTEST-GEMINI-KEY-abcdefghijklmnop"
CLAUDE_KEY = "sk-ant-api03-THIS-IS-A-TEST-KEY-0123456789"


def _workspace(app: Running) -> str:
    created = app.call("create", {"workspace": str(app.tmp / "inventory-lens"),
                                  "organization": "Acme 3PL"})
    return str(created["workspace"]["workspace"])


def _state_file(workspace: str) -> dict[str, Any]:
    return dict(yaml.safe_load((Path(workspace) / "workspace.yaml").read_text(encoding="utf-8")))


def _acknowledge(app: Running) -> dict[str, Any]:
    """Ask for the notice and accept the engine's dialog with confirm ticked, as the Analyst
    does in the page."""
    asked = app.call("notice")
    assert "dialog" in asked, asked
    return app.call("dialog", {"id": asked["dialog"]["id"], "action": "accept",
                               "content": {"confirm": True}})


# --- the model list ----------------------------------------------------------------------


def test_claude_and_gemini_are_supported_at_the_mid_tier_and_openai_is_experimental() -> None:
    by_id = {provider.id: provider for provider in providers.PROVIDERS}
    assert set(by_id) == {"anthropic", "gemini", "openai"}
    assert by_id["anthropic"].status == by_id["gemini"].status == "supported"
    assert by_id["openai"].status == "experimental"
    assert by_id["anthropic"].default_model.label == "Claude Sonnet 5.5"
    assert by_id["gemini"].default_model.label == "Gemini 3.8 Flash"
    assert by_id["anthropic"].vendor == "Anthropic"
    assert by_id["gemini"].vendor == "Google"
    assert by_id["openai"].vendor == "OpenAI"
    for provider in providers.PROVIDERS:
        for model in provider.models:
            assert model.litellm_model.startswith(f"{provider.id}/")


def test_the_page_gets_the_model_list(app: Running) -> None:
    state = app.call("state")
    assert state["providers"] == providers.listed()
    assert state["llm"] is None  # no Workspace open


# --- provider and model per Workspace ----------------------------------------------------


def test_the_provider_and_model_are_recorded_in_the_workspace(app: Running) -> None:
    workspace = _workspace(app)
    assert app.call("state")["llm"]["chosen"] is False

    chosen = app.call("llm", {"provider": "gemini", "model": "gemini-3.8-flash"})

    assert chosen["vendor_changed"] is False
    assert chosen["llm"]["provider"] == "gemini"
    assert chosen["llm"]["vendor"] == "Google"
    assert chosen["llm"]["notice_acknowledged"] is False
    recorded = _state_file(workspace)["llm"]
    assert (recorded["provider"], recorded["model"]) == ("gemini", "gemini-3.8-flash")

    app.call("close")
    reopened = app.call("open", {"workspace": workspace})
    assert reopened["llm"]["provider"] == "gemini"


def test_an_unknown_provider_or_model_is_refused_and_nothing_recorded(app: Running) -> None:
    workspace = _workspace(app)
    assert app.call("llm", {"provider": "openrouter", "model": "x"})["error"] == "bad_request"
    assert app.call("llm", {"provider": "gemini", "model": "gpt-6.2-sol"})["error"] == \
        "bad_request"
    assert "llm" not in _state_file(workspace)


def test_no_provider_is_chosen_without_an_open_workspace(app: Running) -> None:
    assert app.call("llm", {"provider": "gemini", "model": "gemini-3.8-flash"})["error"] == \
        "no_workspace"


def test_a_choice_this_app_does_not_offer_is_asked_again(app: Running) -> None:
    workspace = _workspace(app)
    state = _state_file(workspace)
    state["llm"] = {"provider": "gemini", "model": "gemini-1.0-retired"}
    (Path(workspace) / "workspace.yaml").write_text(yaml.safe_dump(state), encoding="utf-8")
    assert app.call("state")["llm"]["chosen"] is False


def test_the_engine_never_reports_or_changes_the_choice(app: Running) -> None:
    """The choice is changed only by the Analyst in the app: no engine tool takes it, and
    open_workspace does not send it to the LLM."""
    from inventory_lens import server as engine

    workspace = _workspace(app)
    app.call("llm", {"provider": "anthropic", "model": "claude-sonnet-5-5"})
    tools = engine.create_server()._tool_manager.list_tools()  # noqa: SLF001
    for tool in tools:
        assert "provider" not in json.dumps(tool.parameters), tool.name
    assert not (Path(workspace) / "llm_log.jsonl").exists()


# --- API keys ----------------------------------------------------------------------------


def test_keys_are_saved_behind_a_password_and_the_page_only_learns_set_or_not(
    app: Running,
) -> None:
    assert app.call("state")["keys"]["file"] is False
    assert app.call("keys-create", {"password": "short", "repeat": "short"})["error"] == \
        "password_short"
    assert app.call("keys-create", {"password": PASSWORD, "repeat": PASSWORD + "!"})[
        "error"] == "password_mismatch"

    created = app.call("keys-create", {"password": PASSWORD, "repeat": PASSWORD})
    assert created["keys"] == {"file": True, "unlocked": True, "minimum": 8,
                               "set": {"anthropic": False, "gemini": False, "openai": False}}
    saved = app.call("keys-set", {"provider": "gemini", "key": GEMINI_KEY})
    app.call("keys-set", {"provider": "anthropic", "key": CLAUDE_KEY})
    assert saved["keys"]["set"]["gemini"] is True

    for answer in (saved, app.call("state")):
        text = json.dumps(answer)
        assert GEMINI_KEY not in text and CLAUDE_KEY not in text and PASSWORD not in text

    file = app.tmp / "settings" / key_store.FILE_NAME
    raw = file.read_text(encoding="utf-8")
    assert GEMINI_KEY not in raw and CLAUDE_KEY not in raw and PASSWORD not in raw
    assert app.state.key_store.get("gemini") == GEMINI_KEY  # what the agent loop will use

    removed = app.call("keys-remove", {"provider": "gemini"})
    assert removed["keys"]["set"]["gemini"] is False


def test_the_keys_are_never_in_a_workspace(app: Running) -> None:
    workspace = _workspace(app)
    app.call("keys-create", {"password": PASSWORD, "repeat": PASSWORD})
    app.call("keys-set", {"provider": "gemini", "key": GEMINI_KEY})
    for path in Path(workspace).rglob("*"):
        if path.is_file():
            assert GEMINI_KEY.encode() not in path.read_bytes(), path


def test_the_password_is_asked_once_per_app_session(app: Running) -> None:
    app.call("keys-create", {"password": PASSWORD, "repeat": PASSWORD})
    app.call("keys-set", {"provider": "anthropic", "key": CLAUDE_KEY})
    app.call("keys-lock")  # as a new launch of the app starts
    locked = app.call("state")["keys"]
    assert locked == {"file": True, "unlocked": False, "set": None, "minimum": 8}
    assert app.call("keys-set", {"provider": "gemini", "key": GEMINI_KEY})["error"] == \
        "keys_locked"
    assert app.call("keys-unlock", {"password": "wrong password"})["error"] == "wrong_password"
    assert app.call("state")["keys"]["unlocked"] is False

    unlocked = app.call("keys-unlock", {"password": PASSWORD})
    assert unlocked["keys"]["set"]["anthropic"] is True
    assert app.call("keys-set", {"provider": "gemini", "key": GEMINI_KEY})["keys"]["set"][
        "gemini"] is True


def test_a_forgotten_password_removes_every_key_only_when_confirmed(app: Running) -> None:
    app.call("keys-create", {"password": PASSWORD, "repeat": PASSWORD})
    app.call("keys-set", {"provider": "anthropic", "key": CLAUDE_KEY})
    app.call("keys-lock")
    assert app.call("keys-forget", {})["error"] == "bad_request"
    assert app.call("state")["keys"]["file"] is True
    assert app.call("keys-forget", {"confirm": True})["keys"]["file"] is False


def test_an_empty_key_or_an_unknown_provider_is_refused(app: Running) -> None:
    app.call("keys-create", {"password": PASSWORD, "repeat": PASSWORD})
    assert app.call("keys-set", {"provider": "gemini", "key": "   "})["error"] == "key_empty"
    assert app.call("keys-set", {"provider": "mistral", "key": "x"})["error"] == "bad_request"


# --- the notice, in the engine's dialog ---------------------------------------------------


def test_the_notice_naming_the_vendor_is_shown_in_the_engines_dialog(app: Running) -> None:
    workspace = _workspace(app)
    assert app.call("notice")["error"] == "no_provider"
    app.call("llm", {"provider": "gemini", "model": "gemini-3.8-flash"})

    asked = app.call("notice")
    dialog = asked["dialog"]
    assert "sent to Google," in dialog["message"]
    assert workspace in dialog["message"]
    assert [field["name"] for field in dialog["fields"]] == ["confirm"]
    assert dialog["fields"][0]["type"] == "boolean"
    assert app.call("state")["dialogs"] == [dialog]  # still there if the page is reloaded
    assert dialog["origin"] == "page"

    answered = app.call("dialog", {"id": dialog["id"], "action": "accept",
                                   "content": {"confirm": True}})

    assert answered["result"]["notice_acknowledged"] is True
    assert answered["llm"]["notice_acknowledged"] is True
    notice = _state_file(workspace)["notice"]
    assert (notice["vendor"], notice["confirmed_via"]) == ("Google", "elicitation")
    assert app.call("state")["dialogs"] == []
    # The app asked from its setup card, and nothing went to an LLM: the LLM log, the record
    # of what an LLM was sent, stays empty.
    assert not (Path(workspace) / "llm_log.jsonl").exists()


def test_the_plugins_engine_still_logs_every_response() -> None:
    """Only a server created with `llm_log=False` (the app's own calls) logs nothing; the
    plugin's, created with no arguments, logs as it always did."""
    from inventory_lens import server as engine

    assert engine.create_server().llm_log is True  # type: ignore[attr-defined]
    assert engine.create_server("Google").llm_log is True  # type: ignore[attr-defined]
    assert engine.create_server("Google", llm_log=False).llm_log is False  # type: ignore[attr-defined]


def test_a_declined_or_closed_notice_records_nothing(app: Running) -> None:
    workspace = _workspace(app)
    app.call("llm", {"provider": "anthropic", "model": "claude-sonnet-5-5"})
    for action in ("decline", "cancel"):
        asked = app.call("notice")
        answered = app.call("dialog", {"id": asked["dialog"]["id"], "action": action})
        assert "error" in answered and "result" not in answered
        assert answered["llm"]["notice_acknowledged"] is False
    asked = app.call("notice")
    unticked = app.call("dialog", {"id": asked["dialog"]["id"], "action": "accept",
                                   "content": {"confirm": False}})
    assert "without ticking confirm" in unticked["error"]
    assert _state_file(workspace)["notice"]["acknowledged"] is False


def test_an_answer_to_a_dialog_that_is_not_open_is_refused(app: Running) -> None:
    _workspace(app)
    assert app.call("dialog", {"id": "made-up", "action": "accept"})["error"] == "no_dialog"
    app.call("llm", {"provider": "gemini", "model": "gemini-3.8-flash"})
    asked = app.call("notice")
    assert app.call("dialog", {"id": "made-up", "action": "accept",
                               "content": {"confirm": True}})["error"] == "no_dialog"
    assert app.call("notice")["dialog"]["id"] == asked["dialog"]["id"]  # the same call
    assert app.call("dialog", {"id": asked["dialog"]["id"], "action": "maybe"})["error"] == \
        "bad_answer"
    app.call("dialog", {"id": asked["dialog"]["id"], "action": "cancel"})


def test_changing_the_workspaces_vendor_asks_for_the_notice_again(app: Running) -> None:
    workspace = _workspace(app)
    app.call("llm", {"provider": "anthropic", "model": "claude-sonnet-5-5"})
    _acknowledge(app)

    changed = app.call("llm", {"provider": "gemini", "model": "gemini-3.8-flash"})
    assert changed["vendor_changed"] is True
    assert changed["llm"]["notice_acknowledged"] is False

    asked = app.call("notice")
    assert "sent to Google," in asked["dialog"]["message"]
    app.call("dialog", {"id": asked["dialog"]["id"], "action": "accept",
                        "content": {"confirm": True}})
    assert _state_file(workspace)["notice"]["vendor"] == "Google"


def test_a_model_change_with_the_same_vendor_does_not_ask_again(app: Running) -> None:
    _workspace(app)
    app.call("llm", {"provider": "gemini", "model": "gemini-3.8-flash"})
    _acknowledge(app)
    again = app.call("llm", {"provider": "gemini", "model": "gemini-3.8-flash"})
    assert again["vendor_changed"] is False
    assert again["llm"]["notice_acknowledged"] is True
    assert "dialog" not in app.call("notice")


@pytest.mark.parametrize("order", ["key first", "notice first"])
def test_the_chat_is_ready_only_with_a_vendor_its_key_and_its_notice(
    app: Running, order: str
) -> None:
    _workspace(app)
    app.call("llm", {"provider": "gemini", "model": "gemini-3.8-flash"})
    assert app.call("state")["llm"]["ready"] is False
    app.call("keys-create", {"password": PASSWORD, "repeat": PASSWORD})
    if order == "key first":
        app.call("keys-set", {"provider": "gemini", "key": GEMINI_KEY})
        assert app.call("state")["llm"] == {**app.call("state")["llm"], "key_set": True,
                                            "ready": False}
        _acknowledge(app)
    else:
        _acknowledge(app)
        assert app.call("state")["llm"]["ready"] is False
        app.call("keys-set", {"provider": "gemini", "key": GEMINI_KEY})
    assert app.call("state")["llm"]["ready"] is True

    app.call("keys-lock")
    assert app.call("state")["llm"]["key_set"] is None
    assert app.call("state")["llm"]["ready"] is False
