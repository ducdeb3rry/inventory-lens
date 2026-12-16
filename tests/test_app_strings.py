"""The app's string table: every key in both languages, with the same values to fill in, and
the terms that stay in English kept in the Vietnamese text."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from inventory_lens.app import strings

PAGE = Path(strings.__file__).with_name("page.html")


def _placeholders(text: str) -> set[str]:
    return set(re.findall(r"\{(\w+)\}", text))


def test_every_key_is_in_both_languages() -> None:
    assert set(strings.TABLES) == set(strings.LANGUAGES) == {"en", "vi"}
    assert set(strings.ENGLISH) == set(strings.VIETNAMESE)


@pytest.mark.parametrize("code", strings.LANGUAGES)
def test_no_text_is_empty(code: str) -> None:
    assert all(text.strip() for text in strings.TABLES[code].values())


def test_both_languages_fill_in_the_same_values() -> None:
    for key, english in strings.ENGLISH.items():
        assert _placeholders(strings.VIETNAMESE[key]) == _placeholders(english), key


def test_the_vietnamese_text_is_translated() -> None:
    same = {key for key, english in strings.ENGLISH.items()
            if strings.VIETNAMESE[key] == english}
    # The same in both: the app's own name, each language's own name, and the labels that
    # are only a term that stays English (Workspace, Look-back Window, Lifecycle Class,
    # Data Source, the Data Landscape Summary).
    assert same == {"app.title", "language.en", "language.vi", "workspace.current",
                    "data.key.look_back_window", "data.items.lifecycle_class",
                    "data.column.data_source", "data.landscape.heading"}


def test_the_terms_kept_in_english_stay_in_english() -> None:
    """Analyst, Workspace, Data Source, Data Landscape, Look-back Window and Lifecycle Class
    stay English wherever the English text uses them; New and Obsolete wherever they name a
    Lifecycle Class."""
    for key, english in strings.ENGLISH.items():
        vietnamese = strings.VIETNAMESE[key]
        for term in strings.KEPT_IN_ENGLISH:
            if term in ("New", "Obsolete"):
                continue
            if term in english:
                assert term in vietnamese, (key, term)
        if "Lifecycle Class" in english:
            for term in ("New", "Obsolete"):
                if re.search(rf"\b{term}\b", english):
                    assert term in vietnamese, (key, term)


def test_every_key_the_page_uses_is_in_the_table() -> None:
    page = PAGE.read_text(encoding="utf-8")
    used = set(re.findall(r'data-t="([\w.]+)"', page))
    used |= set(re.findall(r'(?<![\w.])(?:say|t)\("([\w.]+)"', page))
    used |= set(re.findall(r'key: "([\w.]+)"', page))
    used |= set(re.findall(r'"(workspace\.found_\w+)"', page))
    assert used, "the page names its text by key"
    assert used <= set(strings.ENGLISH), used - set(strings.ENGLISH)


def test_an_unknown_language_falls_back_to_english() -> None:
    assert strings.language("vi") == "vi"
    assert strings.language("fr") == "en"
    assert strings.language(None) == "en"
