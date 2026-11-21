#!/usr/bin/env python3
"""Check that a release carries one version everywhere, and print it.

The version lives in pyproject.toml, in the inventory-lens entry of uv.lock, in the
plugin manifest, and in the exact `inventory-lens==<version>` pin the plugin launches the
engine with. With --tag, the tag (`v<version>`) must match it too. Exits 1 on any mismatch.
"""

from __future__ import annotations

import argparse
import json
import sys
import tomllib
from pathlib import Path


def versions(root: Path) -> dict[str, str]:
    found: dict[str, str] = {}
    found["pyproject.toml"] = tomllib.loads((root / "pyproject.toml").read_text())["project"][
        "version"
    ]
    lock = tomllib.loads((root / "uv.lock").read_text())
    found["uv.lock"] = next(p["version"] for p in lock["package"] if p["name"] == "inventory-lens")
    manifest = json.loads((root / ".claude-plugin" / "plugin.json").read_text())
    found[".claude-plugin/plugin.json"] = manifest["version"]
    args = manifest["mcpServers"]["inventory-lens"]["args"]
    pins = [a.split("==", 1)[1] for a in args if a.startswith("inventory-lens==")]
    found["plugin.json launch pin"] = pins[0] if len(pins) == 1 else "<no single pin>"
    return found


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=Path(__file__).resolve().parents[1])
    parser.add_argument("--tag", help="the release tag to check, such as v0.1.0")
    options = parser.parse_args()

    found = versions(options.root)
    expected = found["pyproject.toml"]
    problems = [f"{where} says {v}, pyproject.toml says {expected}"
                for where, v in found.items() if v != expected]
    if options.tag is not None and options.tag != f"v{expected}":
        problems.append(f"tag {options.tag} is not v{expected}, the version in pyproject.toml")
    if problems:
        print("Release version mismatch:\n  " + "\n  ".join(problems), file=sys.stderr)
        return 1
    print(expected)
    return 0


if __name__ == "__main__":
    sys.exit(main())
