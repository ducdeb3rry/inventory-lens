"""The Workspace: the only module that reads or writes Workspace files."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import yaml

from inventory_lens.errors import EngineError

FORMAT_VERSION = 1

NOTICE = (
    "Inventory Lens runs its calculations locally, but every tool result it returns is "
    "sent to the LLM that your host (Claude Code) uses. That includes Data Source file "
    "names, column names, inferred types, row counts, date ranges and missing-value rates, "
    "and in later steps item codes, Client names, descriptions and class results. Raw "
    "files are never uploaded as a whole. Every tool result is also appended to "
    "llm_log.jsonl in this Workspace, so you can review exactly what was sent to the LLM. "
    "Acknowledge this notice before any Data Source is profiled."
)


class WorkspaceError(EngineError):
    """A request the Workspace cannot satisfy, phrased for the Analyst."""


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


class Workspace:
    def __init__(self, root: Path) -> None:
        self.root = root

    @classmethod
    def open(cls, path: str) -> tuple[Workspace, bool]:
        """Open the Workspace at `path`, creating its layout if it does not exist yet."""
        workspace = cls(Path(path).expanduser().resolve())
        created = not workspace._state_file.exists()
        if created:
            workspace.root.mkdir(parents=True, exist_ok=True)
            workspace._write_yaml(
                workspace._state_file,
                {"format_version": FORMAT_VERSION, "notice": {"acknowledged": False}},
            )
            workspace._write_yaml(workspace._data_sources_file, {"data_sources": []})
        return workspace, created

    @classmethod
    def find(cls, path: str) -> Workspace | None:
        """The Workspace at `path` if it has been opened, else None."""
        workspace = cls(Path(path).expanduser().resolve())
        return workspace if workspace._state_file.exists() else None

    @classmethod
    def existing(cls, path: str) -> Workspace:
        """The Workspace at `path`, which must already have been opened."""
        workspace = cls(Path(path).expanduser().resolve())
        if not workspace._state_file.exists():
            raise WorkspaceError(
                f"No Workspace at {workspace.root}. Call open_workspace first."
            )
        return workspace

    def acknowledge_notice(self) -> None:
        state = self._read_yaml(self._state_file)
        if not state["notice"]["acknowledged"]:
            state["notice"] = {"acknowledged": True, "acknowledged_at": _now()}
            self._write_yaml(self._state_file, state)

    def record_data_source(self, record: dict[str, Any]) -> None:
        """Add a Data Source, or refresh it if the same file is registered again."""
        sources = self.data_sources()
        for index, existing in enumerate(sources):
            if existing["name"] == record["name"]:
                if existing["path"] != record["path"]:
                    raise WorkspaceError(
                        f"A Data Source named {record['name']!r} is already registered "
                        f"for {existing['path']}. Register this file under another name."
                    )
                sources[index] = record
                break
        else:
            sources.append(record)
        self._write_yaml(self._data_sources_file, {"data_sources": sources})

    def data_sources(self) -> list[dict[str, Any]]:
        return list(self._read_yaml(self._data_sources_file)["data_sources"])

    def data_source(self, name: str) -> dict[str, Any]:
        for source in self.data_sources():
            if source["name"] == name:
                return source
        registered = ", ".join(source["name"] for source in self.data_sources()) or "none"
        raise WorkspaceError(
            f"No Data Source named {name!r} is registered. Registered: {registered}."
        )

    def require_notice_acknowledged(self) -> None:
        if not self.notice_acknowledged:
            raise WorkspaceError(
                "The Analyst has not acknowledged the notice about what is sent to the LLM. "
                "Show them the notice from open_workspace and call acknowledge_notice once "
                "they agree, before profiling any Data Source."
            )

    def record_profile(self, profile: dict[str, Any]) -> None:
        self._write_yaml(self.root / "profiles" / f"{profile['data_source']}.yaml", profile)

    def log_response(
        self, tool: str, arguments: dict[str, Any], response: dict[str, Any] | str, is_error: bool
    ) -> None:
        """Append one tool response to the log of data sent to the LLM."""
        entry = {
            "at": _now(),
            "tool": tool,
            "arguments": arguments,
            "is_error": is_error,
            "response": response,
        }
        with (self.root / "llm_log.jsonl").open("a", encoding="utf-8") as log:
            log.write(json.dumps(entry, ensure_ascii=False, default=str) + "\n")

    @property
    def notice_acknowledged(self) -> bool:
        return bool(self._read_yaml(self._state_file)["notice"]["acknowledged"])

    @property
    def _state_file(self) -> Path:
        return self.root / "workspace.yaml"

    @property
    def _data_sources_file(self) -> Path:
        return self.root / "data_sources.yaml"

    @staticmethod
    def _read_yaml(path: Path) -> dict[str, Any]:
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
        assert isinstance(data, dict)
        return data

    @staticmethod
    def _write_yaml(path: Path, data: dict[str, Any]) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(
            yaml.safe_dump(data, sort_keys=False, allow_unicode=True), encoding="utf-8"
        )
