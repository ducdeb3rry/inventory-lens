"""The README tells the Analyst what the engine actually says and does."""

from pathlib import Path

from inventory_lens.notice import NOTICE

README = (Path(__file__).resolve().parents[1] / "README.md").read_text()


def test_the_readme_quotes_the_one_time_notice_exactly() -> None:
    assert f"> {NOTICE}" in README


def test_the_maintainer_section_points_at_the_release_wizard() -> None:
    assert "scripts/release-wizard.sh" in README
    assert (Path(__file__).resolve().parents[1] / "scripts" / "release-wizard.sh").exists()
