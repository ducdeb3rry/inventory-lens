"""The app's calls to the Workspace's LLM vendor, through LiteLLM, straight to the vendor with
the Analyst's own key (ADR-0007): never through a hosted router.

One `LiteLLMModel` makes one streamed call at a time. It sends the engine's tools in the
OpenAI shape LiteLLM converts for each vendor, streams the reply's text as it comes, and
returns the whole reply as LiteLLM built it, with the call's token usage.

Choices, from docs/research/app-providers.md section 6:

- Gemini's tool field: the tools go through LiteLLM's own conversion, which sends them in
  Gemini's `parameters` (its OpenAPI subset). The eight free-form parameters then reach
  Gemini as a bare object and the shapes live in the tool descriptions only, which Gemini
  3.8 Flash handled at the first attempt for all eight in the spike. The alternative, the
  engine's own schemas through `parametersJsonSchema`, is the first fix to try if the full
  evaluation (#94) shows shape errors; it would go in `tools_for`, never in the engine.
- Gemini's thought signatures: the reply is kept exactly as LiteLLM returns it (its message
  dumped whole, signatures in the tool call ids and `provider_specific_fields`), and sent
  back that way, in memory and from the saved chat.
- Retries: LiteLLM's own `num_retries` needs tenacity, which LiteLLM 1.110.2 does not
  install, so the app retries here: on 429, 5xx and broken connections, with a growing wait
  (or the wait the vendor asks for), never on a daily quota that is used up.
- Cost: from the reported usage and the app's dated price table (prices.py), never from
  LiteLLM's own price list, which the app does not download.
"""

from __future__ import annotations

import asyncio
import os
import re
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any, Protocol

from inventory_lens.app.prices import Usage

# LiteLLM downloads its price list from the internet when imported unless told not to (the
# app makes no request to anyone but the chosen vendor), and in its default "DEV" mode loads
# any `.env` file it finds into the environment, which the app never wants.
os.environ.setdefault("LITELLM_LOCAL_MODEL_COST_MAP", "True")
os.environ.setdefault("LITELLM_MODE", "PRODUCTION")

# How long to wait before each retry, in seconds; the vendor may ask for longer.
RETRY_WAITS = (2.0, 5.0, 15.0, 30.0, 60.0)
LONGEST_WAIT = 120.0
# Status codes worth another try: rate limits, timeouts and the vendor being busy or down.
RETRY_STATUSES = frozenset({408, 409, 429, 500, 502, 503, 504, 529})
TIMEOUT = 600.0  # seconds for one call, its stream included
MAX_OUTPUT_TOKENS = 16_000

TextSink = Callable[[str], None]
RetrySink = Callable[[float, str], Awaitable[None] | None]


@dataclass
class Reply:
    """One model reply: the assistant message as LiteLLM returned it, and its usage."""

    message: dict[str, Any]
    usage: Usage


class ProviderError(Exception):
    """A call the vendor refused or could not answer, after any retries. `code` is one of
    `key` (the key was refused), `quota` (a quota is used up), `busy` (still overloaded or
    rate limited after the retries), `connection`, `refused` (the vendor refused the request
    itself, such as one too long) or `failed`. The message never holds the key."""

    def __init__(self, code: str, reason: str) -> None:
        super().__init__(reason)
        self.code = code


class Model(Protocol):
    """What the agent loop needs from a model: one call, streamed."""

    async def complete(self, system: str, messages: list[dict[str, Any]],
                       tools: list[dict[str, Any]], on_text: TextSink,
                       on_retry: RetrySink) -> Reply: ...


def load() -> None:
    """Import LiteLLM, which takes a couple of seconds the first time."""
    import litellm  # noqa: F401
    import litellm.mcp_client.tools  # noqa: F401


def tools_for(mcp_tools: list[Any]) -> list[dict[str, Any]]:
    """The engine's MCP tools in the OpenAI function shape LiteLLM takes for every vendor,
    converted as LiteLLM's MCP client converts them (and as the spike measured)."""
    from litellm.mcp_client.tools import transform_mcp_tool_to_openai_tool

    return [dict(transform_mcp_tool_to_openai_tool(tool)) for tool in mcp_tools]


def usage_of(response: Any) -> Usage:
    """A LiteLLM response's usage: input tokens with the cached ones (read and written)
    counted in them, and output tokens with thinking counted in them, for every vendor."""
    usage = getattr(response, "usage", None)
    if usage is None:
        return Usage()
    prompt_details = getattr(usage, "prompt_tokens_details", None)
    completion_details = getattr(usage, "completion_tokens_details", None)
    return Usage(
        input_tokens=int(getattr(usage, "prompt_tokens", 0) or 0),
        cached_tokens=int(getattr(prompt_details, "cached_tokens", 0) or 0),
        cache_write_tokens=int(getattr(usage, "cache_creation_input_tokens", 0) or 0),
        output_tokens=int(getattr(usage, "completion_tokens", 0) or 0),
        thinking_tokens=int(getattr(completion_details, "reasoning_tokens", 0) or 0),
    )


def scrub(text: str, secret: str) -> str:
    """`text` with `secret` (an API key) taken out wherever it appears."""
    return text.replace(secret, "[key]") if secret else text


def _wait_asked(text: str) -> float | None:
    """The wait a vendor asks for in its refusal ("Please retry in 37.2s"), if any."""
    found = re.search(r"retry in (\d+(?:\.\d+)?)\s*s", text, re.IGNORECASE)
    if found is None:
        found = re.search(r'"retryDelay":\s*"(\d+(?:\.\d+)?)s"', text)
    return float(found.group(1)) if found else None


def _daily_quota(text: str) -> bool:
    """Whether a 429 says a daily quota is used up, which no retry today can help."""
    return bool(re.search(r"per ?day|PerDay|daily", text, re.IGNORECASE))


def classify(error: BaseException, key: str) -> tuple[str, bool, str]:
    """(code, worth retrying, reason) for an error from a call."""
    from litellm import exceptions as failed

    reason = scrub(str(error) or type(error).__name__, key)
    status = getattr(error, "status_code", None)
    if isinstance(error, (failed.AuthenticationError, failed.PermissionDeniedError)) \
            or status in (401, 403):
        return "key", False, reason
    if isinstance(error, failed.RateLimitError) or status == 429:
        if _daily_quota(reason):
            return "quota", False, reason
        return "busy", True, reason
    if isinstance(error, (failed.APIConnectionError, failed.Timeout, ConnectionError,
                          TimeoutError)):
        return "connection", True, reason
    if status in RETRY_STATUSES or isinstance(
            error, (failed.ServiceUnavailableError, failed.InternalServerError)):
        return "busy", True, reason
    if isinstance(error, (failed.BadRequestError, failed.ContextWindowExceededError,
                          failed.NotFoundError)) or status in (400, 404, 413, 422):
        return "refused", False, reason
    return "failed", False, reason


@dataclass
class LiteLLMModel:
    """A model of the Workspace's provider, called through LiteLLM with the Analyst's key.
    `api_base` is only for tests, which point it at a fake vendor on 127.0.0.1."""

    provider: str  # providers.Provider.id
    litellm_model: str
    api_key: str
    api_base: str | None = None
    retry_waits: tuple[float, ...] = RETRY_WAITS

    def __repr__(self) -> str:  # never show the key, even in a traceback
        return f"LiteLLMModel({self.litellm_model!r})"

    def request_messages(self, system: str, messages: list[dict[str, Any]]
                         ) -> list[dict[str, Any]]:
        """The messages as sent: the system prompt first. For Claude, the tools and the
        system prompt (the prefix that never changes) and the conversation up to the last
        message are marked for Anthropic's prompt cache, so each call reads from the cache
        what the one before it wrote."""
        if self.provider != "anthropic":
            return [{"role": "system", "content": system}, *messages]
        cached = {"type": "ephemeral"}
        sent = [{"role": "system",
                 "content": [{"type": "text", "text": system, "cache_control": cached}]},
                *messages]
        if messages:
            sent[-1] = {**sent[-1], "cache_control": cached}
        return sent

    async def complete(self, system: str, messages: list[dict[str, Any]],
                       tools: list[dict[str, Any]], on_text: TextSink,
                       on_retry: RetrySink) -> Reply:
        waits = list(self.retry_waits)
        while True:
            try:
                return await self._once(self.request_messages(system, messages), tools,
                                        on_text)
            except asyncio.CancelledError:
                raise
            except Exception as error:  # noqa: BLE001 - every failure is classified
                code, again, reason = classify(error, self.api_key)
                if not again or not waits:
                    raise ProviderError(code, reason) from None
                wait = waits.pop(0)
                asked = _wait_asked(reason)
                if asked is not None:
                    wait = min(max(wait, asked + 1.0), LONGEST_WAIT)
                shown = on_retry(wait, code)
                if shown is not None:
                    await shown
                await asyncio.sleep(wait)

    async def _once(self, messages: list[dict[str, Any]], tools: list[dict[str, Any]],
                    on_text: TextSink) -> Reply:
        import litellm

        litellm.suppress_debug_info = True
        extra: dict[str, Any] = {}
        if self.api_base is not None:
            extra["api_base"] = self.api_base
        stream = await litellm.acompletion(
            model=self.litellm_model, api_key=self.api_key, messages=messages,
            tools=tools or None, tool_choice="auto" if tools else None, stream=True,
            stream_options={"include_usage": True}, timeout=TIMEOUT,
            max_tokens=MAX_OUTPUT_TOKENS, **extra)
        chunks: list[Any] = []
        async for chunk in stream:
            chunks.append(chunk)
            choices = getattr(chunk, "choices", None) or []
            delta = getattr(choices[0], "delta", None) if choices else None
            text = getattr(delta, "content", None) if delta is not None else None
            if text:
                on_text(str(text))
        built = litellm.stream_chunk_builder(chunks, messages=messages)
        if built is None or not getattr(built, "choices", None):
            raise ProviderError("failed", "The vendor sent an empty reply.")
        message = built.choices[0].message  # type: ignore[union-attr]
        dumped = dict(message.model_dump(exclude_none=True))
        dumped["role"] = "assistant"
        return Reply(dumped, usage_of(built))
