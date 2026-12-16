"""The SQL fragments shared by the modules that query Data Sources through DuckDB."""

from __future__ import annotations

from collections.abc import Iterator
from decimal import Decimal

import duckdb
import pytest

from inventory_lens.sql import items, literal, number, quoted


@pytest.fixture
def con() -> Iterator[duckdb.DuckDBPyConnection]:
    """An in-memory DuckDB, so the fragments run against its real parser."""
    with duckdb.connect() as connection:
        yield connection


def test_quoted_wraps_a_plain_identifier_in_double_quotes() -> None:
    assert quoted("quantity") == '"quantity"'


def test_quoted_doubles_every_double_quote_in_the_identifier() -> None:
    assert quoted('Client "Name"') == '"Client ""Name"""'


def test_quoted_keeps_spaces_punctuation_and_unicode() -> None:
    assert quoted("Unit Cost ($).été") == '"Unit Cost ($).été"'


def test_quoted_quotes_an_empty_identifier() -> None:
    # DuckDB rejects a zero-length identifier when a query runs; the fragment itself is
    # still the canonical quoted form.
    assert quoted("") == '""'


def test_quoted_keeps_an_identifier_that_looks_like_sql_inert(
    con: duckdb.DuckDBPyConnection,
) -> None:
    name = 'x" FROM data; DROP TABLE data; --'
    con.execute("CREATE TABLE data (value INTEGER)")
    con.execute("INSERT INTO data VALUES (1)")
    con.execute(f"CREATE TABLE awkward ({quoted(name)} INTEGER)")
    con.execute(f"INSERT INTO awkward VALUES (42)")

    assert con.execute(f"SELECT {quoted(name)} FROM awkward").fetchall() == [(42,)]
    assert con.execute("SELECT value FROM data").fetchall() == [(1,)]


def test_literal_wraps_plain_text_in_single_quotes() -> None:
    assert literal("ACME") == "'ACME'"


def test_literal_doubles_every_single_quote_in_the_text() -> None:
    assert literal("it's") == "'it''s'"
    assert literal("'; DROP TABLE data; --") == "'''; DROP TABLE data; --'"


def test_literal_of_an_empty_string_is_the_empty_literal() -> None:
    assert literal("") == "''"


@pytest.mark.parametrize(
    "text",
    [
        "plain",
        "",
        "it's",
        'double " quote',
        "back\\slash",
        "line\nbreak",
        "tab\there",
        "unicode été ✓",
        "'; DROP TABLE data; --",
    ],
)
def test_literal_round_trips_text_through_duckdb(
    con: duckdb.DuckDBPyConnection, text: str
) -> None:
    assert con.execute(f"SELECT {literal(text)}").fetchone() == (text,)


def test_number_formats_a_decimal_as_an_exact_decimal_literal() -> None:
    assert number(Decimal("12.5")) == "CAST('12.5' AS DECIMAL(38, 6))"


def test_number_keeps_trailing_zeros_as_given() -> None:
    assert number(Decimal("1.2300")) == "CAST('1.2300' AS DECIMAL(38, 6))"


def test_number_writes_negative_values_with_a_minus_sign() -> None:
    assert number(Decimal("-2.50")) == "CAST('-2.50' AS DECIMAL(38, 6))"


def test_number_writes_a_positive_exponent_in_plain_notation() -> None:
    assert number(Decimal("1E+2")) == "CAST('100' AS DECIMAL(38, 6))"


def test_number_writes_a_negative_exponent_in_plain_notation() -> None:
    assert number(Decimal("1E-7")) == "CAST('0.0000001' AS DECIMAL(38, 6))"
    assert number(Decimal("-2.5E-3")) == "CAST('-0.0025' AS DECIMAL(38, 6))"


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        (Decimal("12.5"), Decimal("12.500000")),
        (Decimal("-2.5"), Decimal("-2.500000")),
        (Decimal("1E+2"), Decimal("100.000000")),
        (Decimal("1E-6"), Decimal("0.000001")),
        (Decimal("1E-7"), Decimal("0.000000")),
        (Decimal("0"), Decimal("0.000000")),
        (Decimal("-0"), Decimal("0.000000")),
        (Decimal("99999999999999999999999999999999.123456"),
         Decimal("99999999999999999999999999999999.123456")),
    ],
)
def test_number_round_trips_through_duckdb(
    con: duckdb.DuckDBPyConnection, value: Decimal, expected: Decimal
) -> None:
    assert con.execute(f"SELECT {number(value)}").fetchone() == (expected,)


def test_items_groups_rows_by_client_and_item_code_and_counts_them(
    con: duckdb.DuckDBPyConnection,
) -> None:
    con.execute('CREATE TABLE raw ("Client" VARCHAR, "Item Code" VARCHAR)')
    con.execute(
        "INSERT INTO raw VALUES "
        "('ACME', 'A1'), ('ACME', 'A1'), ('ACME', 'A1'), ('ACME', 'A2'), ('Other', 'A1')"
    )
    con.execute("CREATE VIEW movements AS SELECT * FROM raw")

    query = items("movements", "Client", "Item Code")

    assert [column[0] for column in con.execute(query).description] == [
        "client", "item_code", "rows"
    ]
    assert sorted(con.execute(query).fetchall()) == [
        ("ACME", "A1", 3),
        ("ACME", "A2", 1),
        ("Other", "A1", 1),
    ]


def test_items_names_no_item_for_a_row_missing_its_client_or_item_code(
    con: duckdb.DuckDBPyConnection,
) -> None:
    con.execute('CREATE TABLE raw ("Client" VARCHAR, "Item Code" VARCHAR)')
    con.execute(
        "INSERT INTO raw VALUES "
        "('ACME', 'A1'), (NULL, 'A1'), ('ACME', NULL), (NULL, NULL)"
    )
    con.execute("CREATE VIEW movements AS SELECT * FROM raw")

    assert con.execute(items("movements", "Client", "Item Code")).fetchall() == [
        ("ACME", "A1", 1)
    ]


def test_items_treats_an_empty_string_as_a_client_and_an_item_code(
    con: duckdb.DuckDBPyConnection,
) -> None:
    con.execute('CREATE TABLE raw ("Client" VARCHAR, "Item Code" VARCHAR)')
    con.execute("INSERT INTO raw VALUES ('', ''), ('', 'A1'), ('ACME', '')")
    con.execute("CREATE VIEW movements AS SELECT * FROM raw")

    assert sorted(con.execute(items("movements", "Client", "Item Code")).fetchall()) == [
        ("", "", 1),
        ("", "A1", 1),
        ("ACME", "", 1),
    ]


def test_items_quotes_identifiers_and_values_with_quotes_and_special_characters(
    con: duckdb.DuckDBPyConnection,
) -> None:
    con.execute(
        '''CREATE TABLE raw (
            "Client ""Name""" VARCHAR,
            "Item's Code" VARCHAR
        )'''
    )
    con.execute(
        """INSERT INTO raw VALUES
            ('ACME', 'A1'), ('ACME', 'A1'), ('O"Brien', 'it''s')"""
    )
    con.execute("CREATE VIEW movements AS SELECT * FROM raw")

    query = items("movements", 'Client "Name"', "Item's Code")

    assert sorted(con.execute(query).fetchall()) == [
        ("ACME", "A1", 2),
        ('O"Brien', "it's", 1),
    ]


def test_items_compares_a_numeric_client_and_item_code_as_text(
    con: duckdb.DuckDBPyConnection,
) -> None:
    con.execute("CREATE TABLE raw (client INTEGER, item_code INTEGER)")
    con.execute("INSERT INTO raw VALUES (10, 1), (10, 1), (11, 2)")
    con.execute("CREATE VIEW numeric AS SELECT * FROM raw")

    assert sorted(con.execute(items("numeric", "client", "item_code")).fetchall()) == [
        ("10", "1", 2),
        ("11", "2", 1),
    ]
