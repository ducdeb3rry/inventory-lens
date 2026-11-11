"""SQL fragments shared by the modules that query Data Sources through DuckDB."""

from __future__ import annotations

from decimal import Decimal


def quoted(identifier: str) -> str:
    """`identifier` as a DuckDB identifier, whatever characters the header holds."""
    return '"' + identifier.replace('"', '""') + '"'


def items(view: str, client: str, item_code: str) -> str:
    """A query giving one row per Item in `view`, with its Client, its item code and how
    many rows it has. An Item is identified by its Client together with its item code,
    compared as text; a row missing either names no Item."""
    client, item_code = quoted(client), quoted(item_code)
    return (
        f"SELECT CAST({client} AS VARCHAR) AS client, CAST({item_code} AS VARCHAR) AS item_code, "
        f"count(*) AS rows FROM {view} "
        f"WHERE {client} IS NOT NULL AND {item_code} IS NOT NULL GROUP BY ALL"
    )


def literal(text: str) -> str:
    """`text` as a DuckDB string literal."""
    return "'" + text.replace("'", "''") + "'"


def number(value: Decimal) -> str:
    """`value` as an exact DuckDB decimal literal."""
    return f"CAST('{format(value, 'f')}' AS DECIMAL(38, 6))"
