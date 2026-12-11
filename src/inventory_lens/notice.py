"""The one-time notice an Analyst must acknowledge before any Data Source is profiled.

A host that sends tool results to one vendor it knows, as Inventory Lens's own app does (ADR-0007),
starts the engine with that vendor's name, and the notice then names it. A Workspace records
the vendor its notice was acknowledged for, so a host using another vendor asks for it again.
A host that gives no vendor, such as the Claude Code plugin, gets NOTICE exactly as it always
was, and any acknowledgement counts for it, as it always did.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar

NOTICE = (
    "Inventory Lens runs its calculations locally, but every tool result it returns is "
    "sent to the LLM used by your MCP host (for example, Claude Code). That includes Data "
    "Source file names, column names, inferred types, row counts, date ranges and "
    "missing-value rates, and in later steps item codes, Client names, descriptions and "
    "class results. Raw files are never uploaded as a whole. Every tool result is also "
    "appended to llm_log.jsonl in this Workspace, so you can review exactly what was sent "
    "to the LLM. Acknowledge this notice before any Data Source is profiled."
)

VENDOR_NOTICE = (
    "Inventory Lens runs its calculations locally, but every tool result it returns is "
    "sent to {vendor}, the LLM vendor chosen for this Workspace in the Inventory Lens app. "
    "It goes straight to {vendor}, under the terms of your own account with {vendor}; no "
    "other company receives it. That includes Data Source file names, column names, "
    "inferred types, row counts, date ranges and missing-value rates, and in later steps "
    "item codes, Client names, descriptions and class results. Raw files are never uploaded "
    "as a whole. Every tool result is also appended to llm_log.jsonl in this Workspace, so "
    "you can review exactly what was sent to {vendor}. Acknowledge this notice before any "
    "Data Source is profiled. If this Workspace's vendor is changed, the notice is asked "
    "again, naming the new vendor."
)

# The vendor the host serving the current tool call sends tool results to, or None when it
# gave none. Set by the engine around each tool call and each dialog (server.create_server).
_HOST_VENDOR: ContextVar[str | None] = ContextVar("host_vendor", default=None)


def text(vendor: str | None) -> str:
    """The notice for a host that sends tool results to `vendor`: NOTICE itself when the host
    gave none."""
    return NOTICE if vendor is None else VENDOR_NOTICE.format(vendor=vendor)


def host_vendor() -> str | None:
    """The vendor of the host serving the current call, or None when it gave none."""
    return _HOST_VENDOR.get()


@contextmanager
def serving(vendor: str | None) -> Iterator[None]:
    """Serve a call for a host that sends tool results to `vendor`."""
    token = _HOST_VENDOR.set(vendor)
    try:
        yield
    finally:
        _HOST_VENDOR.reset(token)
