"""What each model call is estimated to cost, from its token usage and the vendor's list prices
(ADR-0007: each session's estimated cost is shown in the app, and never capped).

Where the prices come from: each vendor's public pricing page, read on the date given with
the price (docs/research/app-providers.md, section 5, read them on 2026-12-06):

- Anthropic: https://platform.claude.com/docs/en/about-claude/pricing
- Google: https://aistudio.google.com/docs/pricing (paid tier; the free tier is free of
  charge, but the app cannot tell a free-tier key from a paid one, so it shows the list price)
- OpenAI: https://developers.openai.com/api/docs/pricing

A price applies from its `since` date (UTC) until the next one for the same model: Gemini
3.8 Flash's prices double on 2027-01-01, as Google's page announces. Prices are per million
tokens. Thinking is billed as output: every vendor here counts thinking tokens in the output
tokens its usage reports, and bills them at the output price.

The estimate is the app's own arithmetic, not the vendor's bill: a vendor may round, give
discounts, or bill a free-tier key nothing. When a price changes, add a row with its date;
never edit a row already used, so that old sessions keep the estimate they were shown.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, date, datetime


@dataclass(frozen=True)
class Price:
    model: str  # the app's model id (providers.py)
    since: date
    input: float  # US$ per million input tokens not read from a cache
    cached_input: float  # per million input tokens read from the vendor's cache
    output: float  # per million output tokens, thinking included
    cache_write: float  # per million input tokens written to the cache (Anthropic only)
    source: str  # where and when the price was read


ANTHROPIC = "Anthropic pricing page, read 2026-12-06"
GOOGLE = "Gemini API pricing page (paid tier), read 2026-12-06"
OPENAI = "OpenAI pricing page, read 2026-12-06"

PRICES: tuple[Price, ...] = (
    # 5-minute cache writes; the app only asks for those.
    Price("claude-sonnet-5-5", date(2026, 1, 1), 2.00, 0.10, 10.00, 2.50, ANTHROPIC),
    Price("gemini-3.8-flash", date(2026, 1, 1), 0.75, 0.075, 3.75, 0.0, GOOGLE),
    # "$1.50 starting January 1, 2027" (and $7.50 output, $0.15 cached input).
    Price("gemini-3.8-flash", date(2027, 1, 1), 1.50, 0.15, 7.50, 0.0, GOOGLE),
    Price("gpt-6.2-sol", date(2026, 1, 1), 2.00, 0.10, 10.00, 0.0, OPENAI),
)


@dataclass(frozen=True)
class Usage:
    """One model call's tokens, as the vendor reported them through LiteLLM."""

    input_tokens: int = 0  # every input token, those read from or written to a cache included
    cached_tokens: int = 0  # read from the cache
    cache_write_tokens: int = 0  # written to the cache
    output_tokens: int = 0  # thinking included
    thinking_tokens: int = 0  # the part of output_tokens that was thinking

    def as_dict(self) -> dict[str, int]:
        return {"input_tokens": self.input_tokens, "cached_tokens": self.cached_tokens,
                "cache_write_tokens": self.cache_write_tokens,
                "output_tokens": self.output_tokens, "thinking_tokens": self.thinking_tokens}

    @classmethod
    def from_dict(cls, given: object) -> Usage:
        given = given if isinstance(given, dict) else {}

        def count(key: str) -> int:
            value = given.get(key)
            return value if isinstance(value, int) and not isinstance(value, bool) else 0

        return cls(count("input_tokens"), count("cached_tokens"), count("cache_write_tokens"),
                   count("output_tokens"), count("thinking_tokens"))


def price(model: str, on: date | None = None) -> Price | None:
    """The list price of `model` on the date `on` (today, UTC, by default), or None for a
    model the table does not have."""
    on = on or datetime.now(UTC).date()
    found = [row for row in PRICES if row.model == model and row.since <= on]
    return max(found, key=lambda row: row.since) if found else None


def cost(model: str, usage: Usage, on: date | None = None) -> float | None:
    """The estimated cost of one call, in US$, or None when the model has no price."""
    row = price(model, on)
    if row is None:
        return None
    uncached = max(usage.input_tokens - usage.cached_tokens - usage.cache_write_tokens, 0)
    return (uncached * row.input + usage.cached_tokens * row.cached_input
            + usage.cache_write_tokens * row.cache_write
            + usage.output_tokens * row.output) / 1_000_000
