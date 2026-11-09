"""The shipped Defaults file: versioned, and every value cited or marked as convention."""

from pathlib import Path
from typing import Any

import yaml

from inventory_lens import defaults

DEFAULTS_DIR = Path(defaults.__file__).resolve().parent / "defaults"
CONVENTION = "convention, no source"


def _base() -> dict[str, Any]:
    data = yaml.safe_load((DEFAULTS_DIR / "base.yaml").read_text(encoding="utf-8"))
    assert isinstance(data, dict)
    return data


def test_the_defaults_are_versioned() -> None:
    base = _base()

    major, minor, patch = (int(part) for part in str(base["version"]).split("."))
    assert (major, minor, patch) >= (1, 0, 0)


def test_every_default_value_carries_a_citation_or_says_it_is_convention() -> None:
    entries = _base()["values"]

    assert entries
    for key, entry in entries.items():
        assert "value" in entry, key
        source = entry.get("source")
        assert isinstance(source, str) and source.strip(), key
        if CONVENTION not in source:
            # A citation names a document, so it is more than a couple of words.
            assert len(source.split()) >= 3, key


def test_an_overlay_changes_only_the_values_it_names_and_records_itself(tmp_path: Path) -> None:
    # The format's overlay mechanism, for future industry presets.
    (tmp_path / "base.yaml").write_text((DEFAULTS_DIR / "base.yaml").read_text(encoding="utf-8"))
    (tmp_path / "cold-chain.yaml").write_text(
        "extends: base\n"
        "version: 1.0.0\n"
        "values:\n"
        "  abc.look_back_weeks:\n"
        "    value: 26\n"
        "    source: convention, no source\n"
    )

    loaded = defaults.load("cold-chain", directory=tmp_path)

    assert loaded.version == f"{_base()['version']}+cold-chain.1.0.0"
    assert loaded.value("abc.look_back_weeks") == 26
    assert loaded.value("abc.cumulative_limits") == _base()["values"]["abc.cumulative_limits"]["value"]
