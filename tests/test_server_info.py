import tomllib
from pathlib import Path

import pytest

from conftest import Engine

pytestmark = pytest.mark.anyio

ROOT = Path(__file__).resolve().parents[1]


async def test_the_engine_reports_the_version_from_pyproject_on_initialize(engine: Engine) -> None:
    version = tomllib.loads((ROOT / "pyproject.toml").read_text())["project"]["version"]

    assert engine.server_info.name == "inventory-lens"
    assert engine.server_info.version == version
