"""The desktop app starts from the wheel the release would publish, the way the Analyst starts
it: `uvx --from "inventory-lens[app]==<version>" inventory-lens-app`, here with the pin
pointed at the built wheel. Started headless (no window), it serves its page on 127.0.0.1,
answers the page's calls, refuses a call without the token and stops when asked."""

from __future__ import annotations

import importlib.metadata
import json
import os
import shutil
import subprocess
import time
import urllib.error
import urllib.request
import zipfile
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import pytest
from mcp import Client, StdioServerParameters

pytestmark = pytest.mark.packaging

ROOT = Path(__file__).resolve().parents[1]
# Installing the app's extra the first time can take a while on a fresh runner.
START_TIMEOUT = 600
# Straight to 127.0.0.1, never through a proxy the environment names.
DIRECT = urllib.request.build_opener(urllib.request.ProxyHandler({}))


@pytest.fixture(scope="module")
def wheel(tmp_path_factory: pytest.TempPathFactory) -> Path:
    out = tmp_path_factory.mktemp("dist")
    subprocess.run(["uv", "build", "--wheel", "--out-dir", str(out), str(ROOT)],
                   check=True, capture_output=True)
    (built,) = out.glob("inventory_lens-*.whl")
    return built


def _post(url: str, origin: str, token: str | None) -> tuple[int, str]:
    headers = {"Origin": origin, "Content-Type": "application/json"}
    if token is not None:
        headers["X-Inventory-Lens-Token"] = token
    request = urllib.request.Request(url, data=b"{}", headers=headers, method="POST")
    try:
        with DIRECT.open(request, timeout=30) as response:
            return response.status, response.read().decode()
    except urllib.error.HTTPError as error:
        return error.code, error.read().decode()


def test_the_wheel_carries_the_one_skill_md_both_hosts_use(wheel: Path) -> None:
    with zipfile.ZipFile(wheel) as archive:
        packaged = archive.read("inventory_lens/app/discovery/SKILL.md")
    assert packaged == (ROOT / "skills" / "discovery" / "SKILL.md").read_bytes()


@pytest.mark.anyio
async def test_the_chats_engine_starts_from_the_wheel_for_the_workspaces_vendor(
        wheel: Path, tmp_path: Path) -> None:
    """The chat starts the engine with the app's own Python, for the Workspace's vendor: here
    from the app's installed wheel, as on the Analyst's computer."""
    server = StdioServerParameters(
        command="uvx", args=["--from", f"inventory-lens[app] @ {wheel.as_uri()}", "python",
                             "-m", "inventory_lens.app.engine_process", "--vendor", "Google"],
        env=dict(os.environ))
    async with Client(server) as client:
        listed = await client.list_tools()
        opened = await client.call_tool("open_workspace", {
            "workspace": str(tmp_path / "inventory-lens"), "create": True,
            "organization": "Platform check"})
    assert len(listed.tools) == 39
    assert not opened.is_error, opened
    assert "sent to Google," in json.dumps(opened.structured_content)


def test_the_wheels_app_starts_headless_and_answers(wheel: Path, tmp_path: Path) -> None:
    assert shutil.which("uvx"), "uvx is how the Analyst starts the app"
    launch = tmp_path / "launch.txt"
    # The app's settings go to this test's own folders, never the runner's.
    env = {**os.environ, "XDG_CONFIG_HOME": str(tmp_path / "config"),
           "APPDATA": str(tmp_path / "appdata")}
    process = subprocess.Popen(
        ["uvx", "--from", f"inventory-lens[app] @ {wheel.as_uri()}", "inventory-lens-app",
         "--headless", "--launch-file", str(launch), "--folder", str(tmp_path)],
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, env=env)
    try:
        deadline = time.monotonic() + START_TIMEOUT
        while not launch.exists():
            assert process.poll() is None, process.communicate()
            assert time.monotonic() < deadline, "the app did not start in time"
            time.sleep(0.2)
        url = launch.read_text(encoding="utf-8")
        address = urlsplit(url)
        token = parse_qs(address.query)["token"][0]
        origin = f"http://{address.netloc}"
        assert address.hostname == "127.0.0.1"

        with DIRECT.open(url, timeout=30) as response:
            assert response.status == 200
            assert "<title>Inventory Lens</title>" in response.read().decode()

        status, body = _post(f"{origin}/api/state", origin, token)
        assert status == 200, body
        state = json.loads(body)
        assert state["version"] == importlib.metadata.version("inventory-lens")
        assert state["workspace"] is None
        assert Path(state["folder"]) == tmp_path.resolve()

        assert _post(f"{origin}/api/state", origin, None) == (403, "Forbidden")
        assert _post(f"{origin}/api/state", "https://example.com", token) == (403, "Forbidden")

        assert _post(f"{origin}/api/quit", origin, token)[0] == 200
        assert process.wait(timeout=60) == 0
    finally:
        if process.poll() is None:
            process.kill()
    out, err = process.communicate()
    assert f"serving on {origin}/" in out
    assert token not in out and token not in err
