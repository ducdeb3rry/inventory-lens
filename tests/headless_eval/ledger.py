"""The ledger of passing runs, one append-only JSONL file per organization or scenario under
`tests/headless_eval/ledger/`, so parallel pull requests rarely touch the same file.

Each line is one pass: the exact and surface fingerprints it ran on, the commit, the date,
the scores and the usage. Only a run at 100% overall is recorded. A merge conflict inside a
file is harmless: reading keeps the lines of both sides and ignores the conflict markers
(`.gitattributes` also asks git to union-merge these files).
"""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

LEDGER_DIR = Path(__file__).resolve().parent / "ledger"


@dataclass(frozen=True)
class Entry:
    run: str
    fingerprint: str
    surface: str
    commit: str
    date: str
    overall: float
    scores: dict[str, float] = field(default_factory=dict)
    usage: dict[str, Any] = field(default_factory=dict)
    retried: bool = False
    plugin_model: str = ""
    analyst_model: str = ""
    driver: str = ""  # agent-sdk or claude-p; empty in passes recorded before it was kept

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


def append(directory: Path, entry: Entry) -> None:
    directory.mkdir(parents=True, exist_ok=True)
    with (directory / f"{entry.run}.jsonl").open("a", encoding="utf-8", newline="\n") as file:
        file.write(json.dumps(entry.as_dict(), sort_keys=True) + "\n")


def read(directory: Path, run: str) -> list[Entry]:
    path = directory / f"{run}.jsonl"
    if not path.is_file():
        return []
    entries = []
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line.startswith("{"):
            continue  # a conflict marker or a damaged line
        try:
            data = json.loads(line)
            entries.append(Entry(**data))
        except (ValueError, TypeError):
            continue
    return entries


def has_pass(directory: Path, run: str, fingerprint: str) -> bool:
    return any(e.fingerprint == fingerprint and e.overall >= 1.0
               for e in read(directory, run))
