"""A release is one version everywhere: the tag, pyproject.toml, uv.lock and the plugin."""

import json
import subprocess
import sys
import tomllib
from pathlib import Path
from typing import Any

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
CHECK = ROOT / "scripts" / "check_release_version.py"


def _check(*args: str, root: Path = ROOT) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(CHECK), "--root", str(root), *args],
        capture_output=True, text=True, check=False,
    )


def _copy_release_files(destination: Path) -> None:
    (destination / ".claude-plugin").mkdir(parents=True)
    for name in ("pyproject.toml", "uv.lock", ".claude-plugin/plugin.json"):
        (destination / name).write_text((ROOT / name).read_text())


def test_pyproject_the_lock_file_and_the_plugin_all_carry_one_version() -> None:
    result = _check()
    assert result.returncode == 0, result.stderr
    version = tomllib.loads((ROOT / "pyproject.toml").read_text())["project"]["version"]
    assert result.stdout.strip() == version


def test_the_plugin_launches_exactly_the_published_version_of_the_engine() -> None:
    manifest = json.loads((ROOT / ".claude-plugin" / "plugin.json").read_text())
    version = tomllib.loads((ROOT / "pyproject.toml").read_text())["project"]["version"]
    config = manifest["mcpServers"]["inventory-lens"]
    assert config["command"] == "uvx"
    assert config["args"] == ["--from", f"inventory-lens=={version}", "inventory-lens-mcp"]


def test_a_tag_that_equals_the_version_passes_and_any_other_tag_fails() -> None:
    version = tomllib.loads((ROOT / "pyproject.toml").read_text())["project"]["version"]
    assert _check("--tag", f"v{version}").returncode == 0
    for wrong in (version, "v0.0.0", f"v{version}.1", f"v{version}rc1"):
        result = _check("--tag", wrong)
        assert result.returncode != 0, wrong
        assert "tag" in result.stderr


def test_a_version_that_differs_in_any_place_fails(tmp_path: Path) -> None:
    _copy_release_files(tmp_path)
    plugin = tmp_path / ".claude-plugin" / "plugin.json"
    original = plugin.read_text()
    version = json.loads(original)["version"]

    plugin.write_text(original.replace(f'"version": "{version}"', '"version": "9.9.9"'))
    assert _check(root=tmp_path).returncode != 0

    plugin.write_text(original.replace(f"inventory-lens=={version}", "inventory-lens==9.9.9"))
    assert _check(root=tmp_path).returncode != 0

    plugin.write_text(original)
    lock = tmp_path / "uv.lock"
    lock.write_text(lock.read_text().replace(f'version = "{version}"', 'version = "9.9.9"', 1))
    assert _check(root=tmp_path).returncode != 0


def _workflow() -> dict[Any, Any]:
    loaded = yaml.safe_load((ROOT / ".github" / "workflows" / "release.yml").read_text())
    assert isinstance(loaded, dict)
    return loaded


def test_the_release_workflow_runs_only_on_version_tags() -> None:
    triggers = _workflow()[True]  # YAML reads the key `on` as True
    assert set(triggers) == {"push"}
    assert triggers["push"] == {"tags": ["v*"]}


def test_the_release_workflow_publishes_through_trusted_publishing() -> None:
    jobs = _workflow()["jobs"]
    publish = jobs["publish"]
    assert publish["environment"]["name"] == "pypi"
    assert publish["permissions"]["id-token"] == "write"
    assert "build" in publish["needs"]
    assert "password" not in str(publish)  # no stored token
    assert any(
        str(step.get("uses", "")).startswith("pypa/gh-action-pypi-publish@v")
        for step in publish["steps"]
    )
    assert "publish" in jobs["github-release"]["needs"]
    # The jobs that run the gate and build never get the right to publish.
    assert "id-token" not in jobs["build"].get("permissions", {})


def test_every_action_in_the_workflows_is_pinned_to_a_version() -> None:
    for workflow in (ROOT / ".github" / "workflows").glob("*.yml"):
        for line in workflow.read_text().splitlines():
            if line.strip().startswith(("- uses:", "uses:")):
                reference = line.split("uses:", 1)[1].strip()
                if reference.startswith("./"):  # a workflow in this repository, same commit
                    continue
                assert "@v" in reference, f"{workflow.name}: {reference}"
                assert not reference.split("@", 1)[1].startswith(("main", "master")), reference


@pytest.mark.skipif(sys.platform == "win32", reason="the wizard is bash for the maintainer; "
                    "Windows has only the WSL stub as `bash`. Its syntax is checked on Linux")
def test_the_release_wizard_is_valid_bash() -> None:
    wizard = ROOT / "scripts" / "release-wizard.sh"
    assert subprocess.run(["bash", "-n", str(wizard)], check=False).returncode == 0
    assert wizard.stat().st_mode & 0o111, "release-wizard.sh must be executable"


def test_the_build_job_checks_the_metadata_before_anything_is_published() -> None:
    commands = [str(step.get("run", "")) for step in _workflow()["jobs"]["build"]["steps"]]
    build = next(i for i, c in enumerate(commands) if c == "uv build")
    assert any("twine check --strict dist/*" in c for c in commands[build + 1:])
