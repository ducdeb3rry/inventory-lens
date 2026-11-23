"""The fixed text of the workbooks: every language covers the same keys, and every column
and class the engine can write has text to explain it."""

import re

from inventory_lens import methods, output_text
from inventory_lens.methods import ABC_BASES, REGISTRY


def test_every_language_has_the_same_keys_and_placeholders() -> None:
    english = output_text.TEXTS["english"]
    for language, texts in output_text.TEXTS.items():
        assert set(texts) == set(english), language
        for key, value in texts.items():
            assert re.findall(r"{(\w+)}", value) == re.findall(r"{(\w+)}", english[key]), key
            assert value and (value.strip() == value or key == "combined.separator"), key


def test_every_column_class_and_basis_the_engine_writes_has_text() -> None:
    columns = {"client", "item_code", "site", "lifecycle_class"}
    for method in REGISTRY.values():
        columns |= {method.class_column, *method.columns}
        columns |= {c for variant in (method.variants[1].values() if method.variants else ())
                    for c in (*variant.columns, variant.class_column)}
    expected = {f"column.{name}" for name in columns}
    expected |= {f"column.{name}.meaning" for name in columns}
    for name, method in REGISTRY.items():
        for class_ in method.classes:
            expected |= {f"class.{name}.{class_}", f"class.{name}.{class_}.meaning"}
    for basis in ABC_BASES:
        expected |= {f"basis.{basis}", f"basis.{basis}.meaning"}
    for language, texts in output_text.TEXTS.items():
        assert expected <= set(texts), (language, sorted(expected - set(texts)))
    assert methods.ABC_CLASSES == ("A", "B", "C")
