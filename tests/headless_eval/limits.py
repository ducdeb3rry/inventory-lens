"""Telling a transient rate-limit or overload error, worth waiting out, from a usage limit
(the 5-hour cap), which no wait inside one run clears."""

from __future__ import annotations

import re

USAGE_LIMIT = "usage limit"
TRANSIENT = "transient"

_USAGE = re.compile(r"usage limit|limit reached|hour limit|weekly limit|resets? (at )?\d",
                    re.IGNORECASE)
_TRANSIENT = re.compile(
    r"\b(429|500|502|503|504|529)\b|rate.?limit|overloaded|unavailable|temporarily|"
    r"try again|timed out|could not be reached|connection (reset|error)",
    re.IGNORECASE)


def classify(text: str) -> str | None:
    """USAGE_LIMIT, TRANSIENT or None for any other message. A usage limit wins when a
    message could be read as both."""
    if _USAGE.search(text):
        return USAGE_LIMIT
    if _TRANSIENT.search(text):
        return TRANSIENT
    return None


def backoff(attempt: int, maximum: float) -> float:
    """Seconds to wait before retry number `attempt + 1`: 15, 30, 60 ... up to `maximum`."""
    return float(min(15 * 2 ** attempt, maximum))
