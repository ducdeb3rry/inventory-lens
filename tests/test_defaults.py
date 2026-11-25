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
    # The format's overlay mechanism, for future industry overlays.
    (tmp_path / "base.yaml").write_text(
        (DEFAULTS_DIR / "base.yaml").read_text(encoding="utf-8"), encoding="utf-8")
    (tmp_path / "cold-chain.yaml").write_text(
        "extends: base\n"
        "version: 1.0.0\n"
        "values:\n"
        "  abc.look_back_weeks:\n"
        "    value: 26\n"
        "    source: convention, no source\n",
        encoding="utf-8",
    )

    loaded = defaults.load("cold-chain", directory=tmp_path)

    assert loaded.version == f"{_base()['version']}+cold-chain.1.0.0"
    assert loaded.value("abc.look_back_weeks") == 26
    assert loaded.value("abc.cut_offs") == _base()["values"]["abc.cut_offs"]["value"]


POLICY_PARTS = {
    "storage_zone", "cycle_count_frequency", "event_triggered_counts", "pick_face",
    "pick_face_replenishment", "slow_and_non_moving_review",
}


def _policy_values(library: dict[str, Any]) -> list[tuple[str, dict[str, Any]]]:
    """Every value in the Policy Library, named by where it is."""
    found = [(f"every_class.{part}", entry) for part, entry in library["every_class"].items()]
    for method, classes in library["classes"].items():
        for class_, parts in classes.items():
            found += [(f"{method}.{class_}.{part}", entry) for part, entry in parts.items()]
    for class_, parts in library["lifecycle_classes"].items():
        found += [(f"{class_}.{part}", entry) for part, entry in parts.items()]
    return found


def test_every_policy_library_value_carries_a_citation_or_says_it_is_convention() -> None:
    library = _base()["policy_library"]

    values = _policy_values(library)
    assert values
    for name, entry in [*values, ("resolution", library["resolution"])]:
        assert name.split(".")[-1] in POLICY_PARTS or name == "resolution", name
        assert "value" in entry or name == "resolution", name
        assert isinstance(entry.get("reasoning"), str) and entry["reasoning"].strip(), name
        source = entry.get("source")
        assert isinstance(source, str) and source.strip(), name
        if CONVENTION not in source:
            assert len(source.split()) >= 3, name


def test_the_policy_library_covers_the_classes_the_research_gives_values_for() -> None:
    # docs/research/3pl-defaults.md, sections 5 to 7 and the Proposed Defaults.
    library = _base()["policy_library"]

    assert {method: sorted(classes) for method, classes in library["classes"].items()} == {
        "ABC": ["A", "B", "C"], "XYZ": ["Z"], "FSN": ["F", "N", "S"],
    }
    assert sorted(library["lifecycle_classes"]) == ["New", "Obsolete"]
    cycle_counts = {
        "A": library["classes"]["ABC"]["A"], "B": library["classes"]["ABC"]["B"],
        "C": library["classes"]["ABC"]["C"], "N": library["classes"]["FSN"]["N"],
    }
    assert {class_: parts["cycle_count_frequency"]["value"]
            for class_, parts in cycle_counts.items()} == {
        "A": "12 counts a year", "B": "4 counts a year", "C": "1 count a year",
        "N": "1 count a year",
    }


def test_an_overlay_changes_only_the_policy_library_values_it_names(tmp_path: Path) -> None:
    (tmp_path / "base.yaml").write_text(
        (DEFAULTS_DIR / "base.yaml").read_text(encoding="utf-8"), encoding="utf-8")
    (tmp_path / "cold-chain.yaml").write_text(
        "extends: base\n"
        "version: 1.0.0\n"
        "values: {}\n"
        "policy_library:\n"
        "  classes:\n"
        "    ABC:\n"
        "      A:\n"
        "        storage_zone:\n"
        "          value: standard\n"
        "          source: convention, no source\n"
        "          reasoning: The golden zone is refrigerated.\n",
        encoding="utf-8",
    )

    loaded = defaults.load("cold-chain", directory=tmp_path)

    base = _base()["policy_library"]["classes"]["ABC"]
    classes = loaded.policy_library["classes"]["ABC"]
    assert classes["A"]["storage_zone"]["value"] == "standard"
    assert classes["A"]["cycle_count_frequency"] == base["A"]["cycle_count_frequency"]
    assert classes["B"] == base["B"]
