"""The Workspace: the only module that reads or writes Workspace files."""

from __future__ import annotations

import csv
import functools
import gzip
import io
import json
import os
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any, Concatenate, ParamSpec, TypeVar

import yaml

from inventory_lens import classes_workbook, excel, notice, output_text, workspace_files
from inventory_lens.errors import EngineError

FORMAT_VERSION = 1
STATE_FILE = "workspace.yaml"
# How far below a folder Workspaces are looked for: the folder itself and three levels.
SEARCH_DEPTH = 3


class WorkspaceError(EngineError):
    """A request the Workspace cannot satisfy, phrased for the Analyst."""


class NestedWorkspaceError(WorkspaceError):
    """Creating a Workspace refused because it would be inside or around `existing`."""

    def __init__(self, message: str, existing: Path) -> None:
        super().__init__(message)
        self.existing = existing


def now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


_Parameters = ParamSpec("_Parameters")
_Result = TypeVar("_Result")


def _exclusive(
    method: Callable[Concatenate[Workspace, _Parameters], _Result],
) -> Callable[Concatenate[Workspace, _Parameters], _Result]:
    """Run a step that reads a Workspace file and writes it back under the Workspace's
    write lock, so that no other program's write to it is lost (see workspace_files)."""

    @functools.wraps(method)
    def locked(self: Workspace, /, *arguments: _Parameters.args,
               **keywords: _Parameters.kwargs) -> _Result:
        with self.locked():
            return method(self, *arguments, **keywords)

    return locked


class Workspace:
    def __init__(self, root: Path, lock_timeout: float | None = None) -> None:
        """The Workspace in the folder `root`. A writer waits up to `lock_timeout` seconds
        for the write lock, by default `workspace_files.LOCK_TIMEOUT`."""
        self.root = root
        self.lock_timeout = lock_timeout

    @contextmanager
    def locked(self) -> Iterator[None]:
        """Hold the Workspace's write lock, shared with every other program that writes
        it, for a step that reads a file and writes it back, or changes several files that
        belong together. A thread that holds it may take it again. Refused with nothing
        changed when another program holds it for longer than the timeout."""
        with workspace_files.locked(self.root, self.lock_timeout):
            yield

    @classmethod
    def _at(cls, path: str) -> Workspace:
        return cls(Path(path).expanduser().resolve())

    @property
    def _is_open(self) -> bool:
        return self._state_file.exists()

    @classmethod
    def open(cls, path: str) -> Workspace:
        """The existing Workspace at `path`. Opening never creates one."""
        workspace = cls.find(path)
        if workspace is None:
            raise WorkspaceError(f"No Workspace at {cls._at(path).root}.")
        return workspace

    @classmethod
    def create(cls, path: str, organization: str | None = None) -> Workspace:
        """Create a new Workspace at `path`, for `organization` when the Analyst named it.

        Refused when nested with an existing Workspace either way: inside one, or around
        one (in a folder that holds one within the search depth, such as the project
        folder when `inventory-lens/` holds one), so that one organization's work is never
        split or hidden. Workspaces side by side, one per organization, are fine."""
        workspace = cls._at(path)
        root = workspace.root
        around = [ancestor for ancestor in root.parents if (ancestor / STATE_FILE).is_file()]
        if around:
            raise NestedWorkspaceError(
                f"{root} is inside the existing Workspace {around[0]}, and a Workspace is "
                f"never created inside another. Open {around[0]} instead, or ask the Analyst "
                "for another folder outside it.", around[0],
            )
        inside = find_all(root) if root.is_dir() else []
        if inside:
            raise NestedWorkspaceError(
                f"{root} already holds the Workspace {_listed(inside)} in it, and a Workspace "
                "is never created around another. Open the existing one instead, or ask the "
                "Analyst for another folder, such as one next to it.", inside[0].root,
            )
        root.mkdir(parents=True, exist_ok=True)
        state: dict[str, Any] = {"format_version": FORMAT_VERSION}
        if organization:
            state["organization"] = organization
        state["notice"] = {"acknowledged": False}
        with workspace.locked():
            workspace._write_yaml(workspace._data_sources_file, {"data_sources": []})
            workspace._write_yaml(workspace._state_file, state)
        return workspace

    @classmethod
    def find(cls, path: str) -> Workspace | None:
        """The Workspace at `path` if it has been opened, else None."""
        workspace = cls._at(path)
        return workspace if workspace._is_open else None

    @classmethod
    def existing(cls, path: str) -> Workspace:
        """The Workspace at `path`, which must already have been opened."""
        workspace = cls.find(path)
        if workspace is None:
            raise WorkspaceError(
                f"No Workspace at {cls._at(path).root}. Call open_workspace first."
            )
        return workspace

    def neighbours(self) -> list[Workspace]:
        """The other Workspaces next to this one, in the same parent folder."""
        return [found for found in find_all(self.root.parent, depth=1)
                if found.root not in (self.root, self.root.parent)]

    @property
    def organization(self) -> str | None:
        """The organization the Analyst named when the Workspace was created, if any."""
        organization = self._read_yaml(self._state_file).get("organization")
        return str(organization) if organization else None

    @property
    def last_activity(self) -> str | None:
        """When the engine last answered a tool call on this Workspace: the time of the
        last entry in its LLM log."""
        last = _last_line(self.root / "llm_log.jsonl")
        if last is None:
            return None
        try:
            return str(json.loads(last)["at"])
        except (ValueError, KeyError, TypeError):
            return None

    @_exclusive
    def acknowledge_notice(self, confirmed_via: str, vendor: str | None = None) -> None:
        """Record the Analyst's agreement to the notice, and how they gave it. With a
        `vendor`, the notice named it, and the agreement is recorded for that vendor,
        replacing one for another vendor or for none; without, nothing changes once the
        notice is acknowledged at all."""
        state = self._read_yaml(self._state_file)
        if self._notice_holds(state["notice"], vendor):
            return
        state["notice"] = {"acknowledged": True, "acknowledged_at": now(),
                           "confirmed_via": confirmed_via}
        if vendor is not None:
            state["notice"]["vendor"] = vendor
        self._write_yaml(self._state_file, state)

    @_exclusive
    def record_data_sources(self, records: list[dict[str, Any]]) -> None:
        """Add the Data Sources one file holds, or refresh them if the file is registered
        again. Sheets a workbook no longer has are dropped. Nothing is recorded if any
        name is already taken by another file."""
        sources = self.data_sources()
        for record in records:
            for existing in sources:
                if existing["name"] == record["name"] and existing["path"] != record["path"]:
                    raise WorkspaceError(
                        f"A Data Source named {record['name']!r} is already registered "
                        f"for {existing['path']}. Register this file under another name. If "
                        "it is a newer export to replace that Data Source, measure it with "
                        "measure_data_update instead: a Data Update needs the Analyst's "
                        "Confirmation."
                    )
        paths = {record["path"] for record in records}
        sheets = {record.get("sheet") for record in records}
        kept = [
            source
            for source in sources
            if not ("sheet" in source and source["path"] in paths and source["sheet"] not in sheets)
        ]
        incoming = {record["name"]: record for record in records}
        merged = [incoming.pop(source["name"], source) for source in kept]
        merged += incoming.values()
        self._write_yaml(self._data_sources_file, {"data_sources": merged})

    def data_sources(self) -> list[dict[str, Any]]:
        return list(self._read_yaml(self._data_sources_file)["data_sources"])

    @_exclusive
    def record_data_update_measurement(
        self, name: str, measured: dict[str, Any], measured_by: str = "measure_data_update",
    ) -> None:
        """Keep the latest measurement of a new file against Data Source `name` until the
        Analyst confirms it as a Data Update, with what measured it (`measure_data_update`
        or the Weekly Check). Nothing else changes."""
        proposals = self.data_update_measurements()
        proposals[name] = {**measured, "measured_by": measured_by, "measured_at": now()}
        self._write_yaml(self._update_proposal_file, proposals)

    def data_update_measurement(self, name: str) -> dict[str, Any] | None:
        measured = self.data_update_measurements().get(name)
        return dict(measured) if measured is not None else None

    def data_update_measurements(self) -> dict[str, dict[str, Any]]:
        """Every new file measured and waiting for the Analyst's Confirmation, by the Data
        Source it was measured against."""
        if not self._update_proposal_file.exists():
            return {}
        return dict(self._read_yaml(self._update_proposal_file))

    @property
    def weekly_check(self) -> dict[str, Any] | None:
        """The Export Folder and the schedule of the Weekly Check the Analyst confirmed, or
        None when none is set."""
        setting = self._read_yaml(self._state_file).get("weekly_check")
        return dict(setting) if setting else None

    @_exclusive
    def set_weekly_check(self, setting: dict[str, Any]) -> None:
        """Record the Weekly Check the Analyst confirmed, replacing any earlier one."""
        state = self._read_yaml(self._state_file)
        state["weekly_check"] = setting
        self._write_yaml(self._state_file, state)

    @_exclusive
    def remove_weekly_check(self) -> None:
        state = self._read_yaml(self._state_file)
        if state.pop("weekly_check", None) is not None:
            self._write_yaml(self._state_file, state)

    @_exclusive
    def record_weekly_check_run(self, entry: dict[str, Any]) -> None:
        """Add what one Weekly Check did to the record of every Weekly Check."""
        self._write_yaml(self._weekly_check_file,
                         {"checks": [*self.weekly_check_runs(), entry]})

    def weekly_check_runs(self) -> list[dict[str, Any]]:
        """What each Weekly Check did, oldest first."""
        if not self._weekly_check_file.exists():
            return []
        return list(self._read_yaml(self._weekly_check_file).get("checks") or [])

    @_exclusive
    def confirm_data_update(
        self, record: dict[str, Any], replaced: dict[str, Any], measured: dict[str, Any],
        confirmed_via: str,
    ) -> dict[str, Any]:
        """Replace the Data Source named in `record` with the file `record` describes,
        keeping its name; record the Data Update and withdraw what the Analyst confirmed
        about the data it replaces. The plan in force before the update is kept until a
        plan is drafted from the new data, so that the Analyst's choices can be carried
        over."""
        name = record["name"]
        sources = [record if source["name"] == name else source
                   for source in self.data_sources()]
        self._write_yaml(self._data_sources_file, {"data_sources": sources})
        return self._record_data_update({
            "data_source": name,
            "how": "replaced",
            "confirmed_at": now(),
            "confirmed_via": confirmed_via,
            "replaced": {"path": replaced["path"], "fingerprint": replaced["fingerprint"]},
            "by": _file(record),
            "measured": {key: measured[key] for key in ("columns", "parts")},
        }, measured_for=name)

    @_exclusive
    def append_data_source(
        self, record: dict[str, Any], measured_for: str, appended_to: list[str],
        parts: list[str], measured: dict[str, Any], overlapping_days: str | None,
        confirmed_via: str,
    ) -> dict[str, Any]:
        """Register the file `record` describes as a new Data Source, appended to the
        Data Sources `appended_to` of `parts`, after them: a Data Update of another kind.
        `overlapping_days` is the Analyst's choice for the days it shares with them. As
        for replacing, what the Analyst confirmed about the data is withdrawn."""
        self._write_yaml(self._data_sources_file,
                         {"data_sources": [*self.data_sources(), record]})
        return self._record_data_update({
            "data_source": record["name"],
            "how": "appended",
            "confirmed_at": now(),
            "confirmed_via": confirmed_via,
            "appended_to": list(appended_to),
            "parts": list(parts),
            "by": _file(record),
            "overlapping_days": overlapping_days,
            "measured": {key: measured[key] for key in ("columns", "if_appended")},
        }, measured_for=measured_for)

    @_exclusive
    def _record_data_update(self, entry: dict[str, Any], measured_for: str) -> dict[str, Any]:
        """Add `entry` to the Data Updates confirmed, mark a Data Update in progress, keep
        the plan before it, and drop the measurement it was confirmed on and what the
        Analyst confirmed about the data."""
        name = entry["data_source"]
        history = self.data_updates()
        self._write_yaml(self._updates_file, {"data_updates": [*history, entry]})
        state = self._read_yaml(self._state_file)
        pending = state.get("data_update") or {"started_at": entry["confirmed_at"],
                                               "data_sources": []}
        if self.has_plan and not self._plan_before_update.exists():
            self._plan_before_update.parent.mkdir(parents=True, exist_ok=True)
            self._plan_before_update.write_bytes(self._plan_file.read_bytes())
        if name not in pending["data_sources"]:
            pending["data_sources"].append(name)
        state["data_update"] = pending
        self._write_yaml(self._state_file, state)
        # The file is now part of the data: no measurement of it waits any more, also one
        # the Weekly Check made against another Data Source.
        proposals = {
            name: measured for name, measured in self.data_update_measurements().items()
            if name != measured_for and _file(measured["record"]) != entry["by"]
        }
        self._write_yaml(self._update_proposal_file, proposals)
        self.discard_field_mapping_proposal()
        self.reopen_discovery()
        return entry

    def data_updates(self) -> list[dict[str, Any]]:
        """Every Data Update confirmed in this Workspace, oldest first."""
        if not self._updates_file.exists():
            return []
        return list(self._read_yaml(self._updates_file).get("data_updates", []))

    @property
    def pending_data_update(self) -> dict[str, Any] | None:
        """The Data Updates confirmed since the Segmentation Plan was last confirmed: when
        they started and which Data Sources they replaced. None once a plan drafted from
        the new data is confirmed."""
        pending = self._read_yaml(self._state_file).get("data_update")
        return dict(pending) if pending else None

    def plan_before_data_update(self) -> dict[str, Any] | None:
        """The Segmentation Plan as it was before the pending Data Update, while no plan has
        been drafted from the new data."""
        if not self._plan_before_update.exists():
            return None
        plan = yaml.safe_load(self._plan_before_update.read_text(encoding="utf-8"))
        return plan if isinstance(plan, dict) else None

    def discard_plan_before_data_update(self) -> None:
        self._plan_before_update.unlink(missing_ok=True)

    def record_snapshot(
        self, name: str, record: dict[str, Any],
        tables: dict[str, tuple[list[str], list[tuple[str, ...]]]],
    ) -> None:
        """Keep the snapshot of Data Source `name`, replacing any earlier one: its record in
        snapshot.yaml and each of its tables (Item and Location lists) as gzipped CSV, in
        snapshots/<name>/."""
        folder = self._snapshot_folder(name)
        folder.mkdir(parents=True, exist_ok=True)
        for old in folder.glob("*.csv.gz"):
            if old.name not in tables:
                old.unlink()
        for file_name, (header, rows) in tables.items():
            # mtime=0 keeps the file the same whenever the same rows are written.
            with (folder / file_name).open("wb") as raw, gzip.GzipFile(
                fileobj=raw, mode="wb", mtime=0
            ) as zipped, io.TextIOWrapper(zipped, encoding="utf-8", newline="") as text:
                writer = csv.writer(text, lineterminator="\n")
                writer.writerow(header)
                writer.writerows(rows)
        self._write_yaml(folder / "snapshot.yaml", record)

    def snapshot(
        self, name: str
    ) -> tuple[dict[str, Any], dict[str, tuple[list[str], list[tuple[str, ...]]]]] | None:
        """The snapshot kept of Data Source `name`, or None if there is none, as for a
        Field Mapping confirmed before snapshots were kept."""
        folder = self._snapshot_folder(name)
        if not (folder / "snapshot.yaml").is_file():
            return None
        tables = {}
        for path in sorted(folder.glob("*.csv.gz")):
            with gzip.open(path, "rt", encoding="utf-8", newline="") as stream:
                header, *rows = csv.reader(stream)
            tables[path.name] = (header, [tuple(row) for row in rows])
        return self._read_yaml(folder / "snapshot.yaml"), tables

    def _snapshot_folder(self, name: str) -> Path:
        return self.root / "snapshots" / name

    def recorded_profile(self, name: str) -> dict[str, Any] | None:
        path = self.root / "profiles" / f"{name}.yaml"
        return self._read_yaml(path) if path.is_file() else None

    def data_source(self, name: str) -> dict[str, Any]:
        for source in self.data_sources():
            if source["name"] == name:
                return source
        registered = ", ".join(source["name"] for source in self.data_sources()) or "none"
        raise WorkspaceError(
            f"No Data Source named {name!r} is registered. Registered: {registered}."
        )

    def require_notice_acknowledged(self) -> None:
        if self.notice_acknowledged:
            return
        vendor = notice.host_vendor()
        if vendor is None:
            raise WorkspaceError(
                "The Analyst has not acknowledged the notice about what is sent to the LLM. "
                "Show them the notice from open_workspace and call acknowledge_notice once "
                "they agree, before profiling any Data Source."
            )
        raise WorkspaceError(
            f"The Analyst has not acknowledged the notice that names {vendor}, this "
            "Workspace's LLM vendor. Show them the notice from open_workspace and call "
            "acknowledge_notice once they agree, before profiling any Data Source."
        )

    def record_profile(self, profile: dict[str, Any]) -> None:
        self._write_yaml(self.root / "profiles" / f"{profile['data_source']}.yaml", profile)

    def record_field_mapping_proposal(self, proposal: dict[str, Any]) -> None:
        """Keep the most recently validated Field Mapping until the Analyst confirms it.
        It is not part of the Data Landscape."""
        self._write_yaml(self._proposal_file, {**proposal, "validated_at": now()})

    def discard_field_mapping_proposal(self) -> None:
        self._proposal_file.unlink(missing_ok=True)

    def field_mapping_proposal(self) -> dict[str, Any]:
        if not self._proposal_file.exists():
            raise WorkspaceError(
                "No Field Mapping is waiting for Confirmation. Propose one and check it with "
                "validate_field_mapping, show the Analyst the evidence, and confirm once they "
                "agree."
            )
        return self._read_yaml(self._proposal_file)

    @_exclusive
    def confirm_field_mapping(self, proposal: dict[str, Any], confirmed_via: str) -> dict[str, Any]:
        """Store the validated `proposal` as the Data Landscape's Field Mapping, with how
        the Analyst confirmed it."""
        self.reopen_discovery()
        landscape = self.data_landscape()
        landscape["field_mapping"] = {
            "confirmed_at": now(),
            "confirmed_via": confirmed_via,
            "mapping": proposal["field_mapping"],
            "data_sources": proposal["data_sources"],
            "evidence": proposal["evidence"],
        }
        self._write_yaml(self._landscape_file, landscape)
        self.discard_field_mapping_proposal()
        return dict(landscape["field_mapping"])

    def record_landscape_summary(self, summary: dict[str, Any]) -> None:
        """Keep the Data Landscape Summary last shown to the Analyst until they confirm it."""
        self._write_yaml(self._summary_file, {**summary, "summarized_at": now()})

    def landscape_summary(self) -> dict[str, Any]:
        if not self._summary_file.exists():
            raise WorkspaceError(
                "No Data Landscape Summary is waiting for Confirmation. Call "
                "summarize_data_landscape, show the Analyst the summary, and confirm once "
                "they agree."
            )
        return self._read_yaml(self._summary_file)

    @_exclusive
    def confirm_data_landscape(self, summary: dict[str, Any], confirmed_via: str) -> dict[str, Any]:
        """Store `summary` as the Data Landscape the Analyst confirmed, with how they
        confirmed it."""
        landscape = self.data_landscape()
        confirmation = {key: value for key, value in summary.items() if key != "summarized_at"}
        landscape["confirmation"] = {"confirmed_at": now(), "confirmed_via": confirmed_via,
                                     **confirmation}
        self._write_yaml(self._landscape_file, landscape)
        self._summary_file.unlink(missing_ok=True)
        return dict(landscape["confirmation"])

    def landscape_confirmation(self) -> dict[str, Any] | None:
        """The Data Landscape Summary the Analyst confirmed, with the Field Mapping digest
        and Data Source fingerprints it was measured from, or None."""
        confirmation = self.data_landscape().get("confirmation")
        return dict(confirmation) if confirmation is not None else None

    @_exclusive
    def reopen_discovery(self) -> None:
        """Drop the Data Landscape's Confirmation, any summary waiting for it, and
        Discovery's completion: what the Analyst confirmed no longer holds."""
        self._summary_file.unlink(missing_ok=True)
        landscape = self.data_landscape()
        if landscape.pop("confirmation", None) is not None:
            self._write_yaml(self._landscape_file, landscape)
        state = self._read_yaml(self._state_file)
        if state.pop("discovery", None) is not None:
            self._write_yaml(self._state_file, state)

    def record_feasibility(self, result: dict[str, Any]) -> None:
        self._write_yaml(self.root / "feasibility.yaml", {**result, "checked_at": now()})

    def record_plan(self, plan: dict[str, Any]) -> dict[str, Any]:
        """Store `plan` as the Workspace's Segmentation Plan and return it as stored."""
        self._write_yaml(self._plan_file, plan)
        return self._read_yaml(self._plan_file)

    @property
    def has_plan(self) -> bool:
        return self._plan_file.exists()

    def plan(self) -> dict[str, Any]:
        if not self.has_plan:
            raise WorkspaceError(
                "There is no Segmentation Plan yet. Draft one with draft_segmentation_plan."
            )
        # The Analyst may edit the plan by hand, so it may not even be YAML.
        try:
            plan = yaml.safe_load(self._plan_file.read_text(encoding="utf-8"))
        except yaml.YAMLError as error:
            raise WorkspaceError(
                f"{self._plan_file.name} is not valid YAML: {error} Fix the file, or draft a "
                "new Segmentation Plan with draft_segmentation_plan."
            ) from error
        if not isinstance(plan, dict):
            raise WorkspaceError(
                f"{self._plan_file.name} must hold a Segmentation Plan: a mapping with its "
                "`choices` and `methods`. Fix the file, or draft a new one."
            )
        return plan

    @_exclusive
    def confirm_plan(self, digest: str, confirmed_via: str) -> dict[str, Any]:
        """Mark the plan confirmed, remembering the `digest` of what the Analyst confirmed
        so that an edit to the file afterwards can be told apart, and how they confirmed
        it. A Confirmation recorded before 0.4.0 has only the digest."""
        plan = self.plan()
        plan["status"] = "confirmed"
        plan["confirmed_at"] = now()
        state = self._read_yaml(self._state_file)
        state["segmentation_plan"] = {"confirmed_digest": digest,
                                      "confirmed_at": plan["confirmed_at"],
                                      "confirmed_via": confirmed_via}
        # A plan confirmed on the current data completes any Data Update in progress.
        state.pop("data_update", None)
        self._write_yaml(self._state_file, state)
        self.discard_plan_before_data_update()
        return self.record_plan(plan)

    @property
    def confirmed_plan_digest(self) -> str | None:
        confirmed = self._read_yaml(self._state_file).get("segmentation_plan", {})
        return confirmed.get("confirmed_digest") if isinstance(confirmed, dict) else None

    def record_run(
        self,
        plan: dict[str, Any],
        header: list[str],
        rows: list[list[Any]],
        class_summary: dict[str, Any],
        overrides: dict[str, str],
        class_policies: dict[str, Any] | None = None,
        output_language: str = output_text.DEFAULT,
        requested_via: str | None = None,
    ) -> str:
        """Keep a Segmentation Run in a new folder under runs/, numbered 0001, 0002, ...:
        the classes as CSV and as Excel in `output_language`, the Class Summary, a frozen copy
        of the plan, the Analyst's `overrides` of Infeasible verdicts it ran with, and how
        the Analyst requested it."""
        runs = self.root / "runs"
        runs.mkdir(parents=True, exist_ok=True)
        numbers = [int(path.name) for path in runs.iterdir() if path.name.isdigit()]
        run_id = f"{max(numbers, default=0) + 1:04d}"
        folder = self.run_folder(run_id)
        folder.mkdir()
        with (folder / "classes.csv").open("w", newline="", encoding="utf-8") as stream:
            writer = csv.writer(stream, lineterminator="\n")
            writer.writerow(header)
            writer.writerows([[_cell(value) for value in row] for row in rows])
        self._write_yaml(folder / "class_summary.yaml", class_summary)
        self._write_yaml(folder / "plan.yaml", plan)
        self._write_classes_workbook(folder, output_language)
        if class_policies is not None:
            self._write_yaml(folder / "class_policies.yaml", class_policies)
        self._write_yaml(folder / "run.yaml", {
            "run": run_id,
            "ran_at": now(),
            "defaults_version": plan["defaults_version"],
            "data_sources": plan["data_sources"],
            "overrides": overrides,
            "output_language": output_language,
            **({"requested_via": requested_via} if requested_via is not None else {}),
            **({"policy_library_version": class_policies["policy_library_version"]}
               if class_policies is not None else {}),
        })
        return run_id

    def _write_classes_workbook(self, folder: Path, language: str) -> None:
        """Write classes.xlsx in `language` from the classes.csv and the frozen plan kept in
        `folder`, so that it is the same whenever it is written."""
        with (folder / "classes.csv").open(newline="", encoding="utf-8") as stream:
            header, *rows = csv.reader(stream)
        excel.write_sheets(
            folder / "classes.xlsx",
            classes_workbook.sheets(language, header, rows, self._read_yaml(folder / "plan.yaml")),
        )

    @_exclusive
    def render_classes_workbook(self, run_id: str, language: str) -> Path:
        """Write classes.xlsx of kept Segmentation Run `run_id` again in `language`, from the
        run's saved results; classes.csv and everything else of the run is left as it is."""
        folder = self._kept_run(run_id)
        self._write_classes_workbook(folder, language)
        record = self._read_yaml(folder / "run.yaml")
        record["output_language"] = language
        self._write_yaml(folder / "run.yaml", record)
        return folder / "classes.xlsx"

    def write_class_changes(
        self, run_id: str, header: list[str], rows: list[list[str]], sheets: list[excel.Sheet]
    ) -> tuple[Path, Path]:
        """Write a Run Comparison's Item list to class_changes.csv and class_changes.xlsx in
        the folder of kept Segmentation Run `run_id`, the later of the two runs compared,
        replacing any earlier comparison's files."""
        folder = self._kept_run(run_id)
        with (folder / "class_changes.csv").open("w", newline="", encoding="utf-8") as stream:
            writer = csv.writer(stream, lineterminator="\n")
            writer.writerow(header)
            writer.writerows(rows)
        excel.write_sheets(folder / "class_changes.xlsx", sheets)
        return folder / "class_changes.csv", folder / "class_changes.xlsx"

    @property
    def output_language(self) -> str | None:
        """The Output Language of classes.xlsx the Analyst chose for this Workspace, if
        they have been asked."""
        language = self._read_yaml(self._state_file).get("output_language")
        return str(language) if language else None

    @_exclusive
    def set_output_language(self, language: str) -> str | None:
        """Record the Output Language; returns the one it replaces."""
        state = self._read_yaml(self._state_file)
        previous = state.get("output_language")
        state["output_language"] = output_text.require(language)
        self._write_yaml(self._state_file, state)
        return str(previous) if previous else None

    def require_output_language(self) -> str:
        language = self.output_language
        if language is None:
            raise WorkspaceError(
                "The Analyst has not chosen the Output Language of classes.xlsx, English or "
                "Vietnamese. Ask them once, then record the answer with set_output_language "
                "and run again."
            )
        return language

    def _kept_run(self, run_id: str) -> Path:
        folder = self.run_folder(run_id)
        if not run_id.isdigit() or not (folder / "run.yaml").is_file():
            kept = ", ".join(run["run"] for run in self.runs()) or "none yet"
            raise WorkspaceError(
                f"There is no Segmentation Run {run_id!r} in this Workspace. Runs: {kept}."
            )
        return folder

    def class_policies(self, run_id: str) -> dict[str, Any]:
        """The Class Policies frozen with Segmentation Run `run_id`, as the Policy Library
        gave them when it ran."""
        path = self._kept_run(run_id) / "class_policies.yaml"
        if not path.is_file():
            raise WorkspaceError(
                f"Segmentation Run {run_id} was made before runs kept Class Policies, so it "
                "has none. Run the Segmentation Plan again for Class Policies."
            )
        return self._read_yaml(path)

    def advice(self, run_id: str) -> dict[str, Any]:
        """The LLM's Advice on Segmentation Run `run_id`'s Class Policies, kept apart from
        them, by segmentation and class."""
        path = self._kept_run(run_id) / "advice.yaml"
        return dict(self._read_yaml(path).get("advice", {})) if path.is_file() else {}

    def record_advice(self, run_id: str, advice: dict[str, Any]) -> None:
        self._write_yaml(self._kept_run(run_id) / "advice.yaml", {"advice": advice})

    def write_class_policies(self, run_id: str, markdown: str) -> Path:
        path = self._kept_run(run_id) / "class_policies.md"
        path.write_text(markdown, encoding="utf-8")
        return path

    def run_folder(self, run_id: str) -> Path:
        return self.root / "runs" / run_id

    def runs(self) -> list[dict[str, Any]]:
        """Every Segmentation Run kept under runs/, oldest first: its record from run.yaml
        with the frozen copy of the plan it used as `plan`. A folder without run.yaml,
        which is written last, holds no complete run and is left out."""
        runs = self.root / "runs"
        if not runs.is_dir():
            return []
        kept = []
        for folder in sorted(runs.iterdir()):
            if folder.name.isdigit() and (folder / "run.yaml").is_file():
                record = self._read_yaml(folder / "run.yaml")
                kept.append({**record, "plan": self._read_yaml(folder / "plan.yaml")})
        return kept

    def latest_run(self) -> str:
        """The number of the latest Segmentation Run kept, refused when there is none."""
        kept = self.runs()
        if not kept:
            raise WorkspaceError(
                "There is no Segmentation Run yet in this Workspace, so there are no results "
                "to read back. A run is made with run_segmentation, only when the Analyst "
                "asks for one."
            )
        return str(kept[-1]["run"])

    def run(self, run_id: str) -> dict[str, Any]:
        """Kept Segmentation Run `run_id`'s record from run.yaml, with the frozen copy of the
        plan it used as `plan`."""
        folder = self._kept_run(run_id)
        return {**self._read_yaml(folder / "run.yaml"),
                "plan": self._read_yaml(folder / "plan.yaml")}

    def class_summary(self, run_id: str) -> dict[str, Any]:
        return self._read_yaml(self._kept_run(run_id) / "class_summary.yaml")

    def has_class_policies(self, run_id: str) -> bool:
        return (self._kept_run(run_id) / "class_policies.yaml").is_file()

    def classes(self, run_id: str) -> tuple[list[str], list[list[str]]]:
        """Kept Segmentation Run `run_id`'s classes file: its header and rows, as text."""
        with (self._kept_run(run_id) / "classes.csv").open(newline="", encoding="utf-8") as stream:
            header, *rows = list(csv.reader(stream))
        return header, rows

    def data_landscape(self) -> dict[str, Any]:
        return self._read_yaml(self._landscape_file) if self._landscape_file.exists() else {}

    def interview(self) -> dict[str, Any]:
        """The Interview record: answers, Target KPIs, Interview Topic statuses,
        Criticality Rules, VED classes with their sources, and Discrepancies."""
        return self._read_yaml(self._interview_file) if self._interview_file.exists() else {}

    def record_interview(self, record: dict[str, Any]) -> None:
        self._write_yaml(self._interview_file, record)

    @property
    def discovery_complete(self) -> bool:
        return bool(self._read_yaml(self._state_file).get("discovery", {}).get("complete"))

    @_exclusive
    def complete_discovery(self) -> str:
        """Record that Discovery is complete and return when it was first completed."""
        state = self._read_yaml(self._state_file)
        if not state.get("discovery", {}).get("complete"):
            state["discovery"] = {"complete": True, "completed_at": now()}
            self._write_yaml(self._state_file, state)
        return str(state["discovery"]["completed_at"])

    def report_narrative(self) -> dict[str, Any]:
        """The LLM's narrative for the Discovery Report, by report section, kept apart
        from everything the engine computes."""
        if not self._narrative_file.exists():
            return {}
        return dict(self._read_yaml(self._narrative_file).get("narrative", {}))

    def record_report_narrative(self, narrative: dict[str, Any]) -> None:
        self._write_yaml(self._narrative_file, {"narrative": narrative})

    def write_discovery_report(self, markdown: str) -> Path:
        path = self.root / "discovery_report.md"
        path.write_text(markdown, encoding="utf-8")
        return path

    @property
    def _narrative_file(self) -> Path:
        return self.root / "discovery_report_narrative.yaml"

    def log_response(
        self, tool: str, arguments: dict[str, Any], response: dict[str, Any] | str, is_error: bool
    ) -> None:
        """Append one tool response to the log of data sent to the LLM."""
        entry = {
            "at": now(),
            "tool": tool,
            "arguments": arguments,
            "is_error": is_error,
            "response": response,
        }
        with (self.root / "llm_log.jsonl").open("a", encoding="utf-8") as log:
            log.write(json.dumps(entry, ensure_ascii=False, default=str) + "\n")

    @property
    def notice_acknowledged(self) -> bool:
        """Whether the Analyst acknowledged the notice the host serving this call shows:
        for a host that gave a vendor, the notice naming that vendor."""
        return self.notice_acknowledged_for(notice.host_vendor())

    def notice_acknowledged_for(self, vendor: str | None) -> bool:
        """Whether the notice is acknowledged for a host sending tool results to `vendor`:
        when `vendor` is None, acknowledged at all, whichever vendor it named."""
        return self._notice_holds(self._read_yaml(self._state_file)["notice"], vendor)

    @staticmethod
    def _notice_holds(recorded: dict[str, Any], vendor: str | None) -> bool:
        if not recorded["acknowledged"]:
            return False
        return vendor is None or recorded.get("vendor") == vendor

    @property
    def llm_choice(self) -> dict[str, Any] | None:
        """The LLM provider and model the Analyst chose for this Workspace in the app, as
        recorded (`provider`, `model`, `chosen_at`), or None before they chose. The engine
        never changes it: only the app does, when the Analyst chooses."""
        choice = self._read_yaml(self._state_file).get("llm")
        if not isinstance(choice, dict) or not isinstance(choice.get("provider"), str) \
                or not isinstance(choice.get("model"), str):
            return None
        return dict(choice)

    @_exclusive
    def record_llm_choice(self, provider: str, model: str) -> dict[str, Any] | None:
        """Record the provider and model the Analyst chose in the app; returns the choice it
        replaces."""
        state = self._read_yaml(self._state_file)
        previous = state.get("llm")
        state["llm"] = {"provider": provider, "model": model, "chosen_at": now()}
        self._write_yaml(self._state_file, state)
        return dict(previous) if isinstance(previous, dict) else None

    @property
    def _state_file(self) -> Path:
        return self.root / STATE_FILE

    @property
    def _data_sources_file(self) -> Path:
        return self.root / "data_sources.yaml"

    @property
    def _plan_file(self) -> Path:
        return self.root / "segmentation_plan.yaml"

    @property
    def _landscape_file(self) -> Path:
        return self.root / "data_landscape.yaml"

    @property
    def _summary_file(self) -> Path:
        return self.root / "proposals" / "data_landscape.yaml"

    @property
    def _interview_file(self) -> Path:
        return self.root / "interview.yaml"

    @property
    def _proposal_file(self) -> Path:
        return self.root / "proposals" / "field_mapping.yaml"

    @property
    def _update_proposal_file(self) -> Path:
        return self.root / "proposals" / "data_updates.yaml"

    @property
    def _plan_before_update(self) -> Path:
        return self.root / "proposals" / "plan_before_data_update.yaml"

    @property
    def _weekly_check_file(self) -> Path:
        return self.root / "weekly_check.yaml"

    @property
    def _updates_file(self) -> Path:
        return self.root / "data_updates.yaml"

    @staticmethod
    def _read_yaml(path: Path) -> dict[str, Any]:
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
        assert isinstance(data, dict)
        return data

    @staticmethod
    def _write_yaml(path: Path, data: dict[str, Any]) -> None:
        workspace_files.write_atomically(
            path, yaml.safe_dump(data, sort_keys=False, allow_unicode=True))


def find_all(folder: Path, depth: int = SEARCH_DEPTH) -> list[Workspace]:
    """The Workspaces in `folder` and up to `depth` levels of folders below it, by path.
    Hidden folders and links are not searched, nor the folders inside a Workspace."""
    found: list[Workspace] = []

    def visit(path: Path, level: int) -> None:
        if (path / STATE_FILE).is_file():
            found.append(Workspace(path))
            return
        if level >= depth:
            return
        try:
            children = sorted(os.scandir(path), key=lambda entry: entry.name)
        except OSError:
            return
        for child in children:
            if child.name.startswith(".") or child.is_symlink():
                continue
            if child.is_dir():
                visit(Path(child.path), level + 1)

    visit(folder.expanduser().resolve(), 0)
    return sorted(found, key=lambda workspace: str(workspace.root))


def _listed(workspaces: list[Workspace]) -> str:
    return ", ".join(str(workspace.root) for workspace in workspaces)


def _last_line(path: Path) -> str | None:
    """The last non-empty line of a text file, read from its end: the LLM log can be
    large."""
    if not path.is_file():
        return None
    with path.open("rb") as stream:
        stream.seek(0, os.SEEK_END)
        end = stream.tell()
        chunk, tail = 65536, b""
        while end > 0:
            start = max(0, end - chunk)
            stream.seek(start)
            tail = stream.read(end - start) + tail
            end = start
            lines = tail.rstrip(b"\n").split(b"\n")
            if len(lines) > 1 or end == 0:
                last = lines[-1].strip()
                return last.decode("utf-8") if last else None
    return None


def _file(record: dict[str, Any]) -> dict[str, Any]:
    """The file a Data Source record reads: its path, sheet and fingerprint."""
    return {"path": record["path"], **({"sheet": record["sheet"]} if "sheet" in record else {}),
            "fingerprint": record["fingerprint"]}


def _cell(value: Any) -> Any:
    return format(value, "f") if isinstance(value, Decimal) else value
