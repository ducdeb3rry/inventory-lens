"""What a run depends on, as hashes.

The **exact fingerprint** of a run covers everything it depends on: the skills, the engine
source, the plugin manifest and the dependency set, the eval harness and its data generator,
the run's own folder, and the two model ids. The **surface fingerprint** covers only what
the model sees: the skills, the server's instructions, every tool's name, description and
input schema, and the plugin manifest.

The package's own version never counts: a release bump alone invalidates nothing. Hashes
read file contents with line endings normalized and name files relative to the root, so
they are the same on every machine.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import subprocess
import tomllib
from dataclasses import dataclass
from pathlib import Path
from typing import Any

PACKAGE = "inventory-lens"
_IGNORED_PARTS = {"__pycache__", ".pytest_cache", ".mypy_cache"}
_IGNORED_SUFFIXES = {".pyc", ".pyo"}


@dataclass(frozen=True)
class Run:
    """An organization or a scenario: one run of the eval."""

    name: str
    kind: str  # "organizations" or "scenarios"

    def folder(self, root: Path) -> Path:
        return root / "tests" / "headless_eval" / self.kind / self.name


@dataclass(frozen=True)
class Surface:
    """What the model sees from the server: its instructions and each tool."""

    instructions: str
    tools: dict[str, tuple[str, Any]]  # name -> (description, input schema)


def available_runs(root: Path) -> list[Run]:
    """Every organization, then every scenario, in `root`'s checkout."""
    base = root / "tests" / "headless_eval"
    return [Run(path.name, kind) for kind in ("organizations", "scenarios")
            if (base / kind).is_dir()
            for path in sorted((base / kind).iterdir()) if path.is_dir()]


def exact_fingerprint(root: Path, run: Run, plugin_model: str, analyst_model: str) -> str:
    tracked = _tracked(root)
    return _digest({
        "skills": _tree(root / "skills", root, tracked),
        "engine": _tree(root / "src", root, tracked),
        "manifest": _manifest(root),
        "dependencies": _dependencies(root),
        "harness": [_file(path, root) for path in _harness_files(root, tracked)],
        "data generator": _tree(root / "tests" / "synthetic", root, tracked),
        "run": _tree(run.folder(root), root, tracked),
        "models": [plugin_model, analyst_model],
    })


def surface_fingerprint(root: Path, surface: Surface) -> str:
    return _digest({
        "skills": _tree(root / "skills", root, _tracked(root)),
        "manifest": _manifest(root),
        "instructions": _text(surface.instructions),
        "tools": {name: [_text(description), schema]
                  for name, (description, schema) in sorted(surface.tools.items())},
    })


async def _read_surface() -> Surface:
    from mcp import Client

    from inventory_lens.server import create_server

    async with Client(create_server()) as client:
        listed = await client.list_tools()
        tools = listed if isinstance(listed, list) else listed.tools
        return Surface(client.instructions or "", {
            tool.name: (tool.description or "", tool.input_schema) for tool in tools})


def read_surface() -> Surface:
    """The surface of the engine importable now, read in process as Seam 1 does."""
    import anyio

    return anyio.run(_read_surface)


def own_folder_fingerprint(root: Path, run: Run) -> str:
    """The run's own folder alone: what a change to it affects."""
    return _digest(_tree(run.folder(root), root, _tracked(root)))


def _harness_files(root: Path, tracked: set[str] | None) -> list[Path]:
    files = sorted((root / "tests" / "headless_eval").glob("*.py"))
    files.append(root / "tests" / "run_headless_eval.py")
    return [f for f in files if tracked is None or f.relative_to(root).as_posix() in tracked]


def _tracked(root: Path) -> set[str] | None:
    """The files git tracks under `root`, so an untracked or ignored file (a `.DS_Store`, an
    editor backup, build output) never changes a fingerprint. None when `root` is not the
    top of a git checkout, such as a tree extracted from `git archive`, which holds only
    tracked files anyway."""
    def git(*args: str) -> subprocess.CompletedProcess[bytes]:
        return subprocess.run(["git", "-C", str(root), *args], capture_output=True,
                              check=False)

    top = git("rev-parse", "--show-toplevel")
    if top.returncode != 0 or Path(top.stdout.decode().strip()).resolve() != root.resolve():
        return None
    listed = git("ls-files", "-z")
    if listed.returncode != 0:
        return None
    return {name for name in listed.stdout.decode().split("\0") if name}


def _manifest(root: Path) -> Any:
    """plugin.json without its version and the version in the engine pin."""
    path = root / ".claude-plugin" / "plugin.json"
    if not path.is_file():
        return None
    manifest = json.loads(path.read_text(encoding="utf-8"))
    manifest.pop("version", None)
    text = json.dumps(manifest, sort_keys=True)
    return re.sub(rf"{PACKAGE}==[^\"]+", f"{PACKAGE}==<version>", text)


def _dependencies(root: Path) -> Any:
    """pyproject.toml's dependencies and build settings, and the lock file, without the
    package's own version."""
    project: dict[str, Any] = {}
    pyproject = root / "pyproject.toml"
    if pyproject.is_file():
        data = tomllib.loads(pyproject.read_text(encoding="utf-8"))
        meta = data.get("project", {})
        project = {key: meta.get(key) for key in ("dependencies", "requires-python",
                                                  "optional-dependencies", "scripts")}
        project["build-system"] = data.get("build-system")
    lock: Any = None
    lockfile = root / "uv.lock"
    if lockfile.is_file():
        lock = tomllib.loads(lockfile.read_text(encoding="utf-8"))
        for package in lock.get("package", []):
            if package.get("name") == PACKAGE:
                package.pop("version", None)
    return {"project": project, "lock": lock}


def _tree(folder: Path, root: Path, tracked: set[str] | None) -> list[list[str]]:
    if not folder.is_dir():
        return []
    return [_file(path, root) for path in sorted(folder.rglob("*"))
            if path.is_file() and not _ignored(path)
            and (tracked is None or path.relative_to(root).as_posix() in tracked)]


def _ignored(path: Path) -> bool:
    return bool(_IGNORED_PARTS.intersection(path.parts)) or path.suffix in _IGNORED_SUFFIXES


def _file(path: Path, root: Path) -> list[str]:
    content = path.read_bytes().replace(b"\r\n", b"\n") if path.is_file() else b""
    return [path.relative_to(root).as_posix(), hashlib.sha256(content).hexdigest()]


def _text(text: str) -> str:
    return text.replace("\r\n", "\n")


def _digest(parts: Any) -> str:
    return hashlib.sha256(json.dumps(parts, sort_keys=True).encode("utf-8")).hexdigest()


def main(argv: list[str] | None = None) -> int:
    """Print the surface fingerprint of the checkout `--root` (with its src on PYTHONPATH)
    or a run's own-folder fingerprint; `--auto` runs this on the base ref."""
    parser = argparse.ArgumentParser()
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--surface", action="store_true")
    options = parser.parse_args(argv)
    if options.surface:
        print(surface_fingerprint(options.root, read_surface()))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
