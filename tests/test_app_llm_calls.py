"""The app's calls to the vendors through LiteLLM (app/llm.py), against fake Gemini and
Anthropic servers on 127.0.0.1 that answer as the vendors' streaming APIs do. LiteLLM itself
is real, so these check what is really sent and how the reply is really read back:
Gemini's thought signatures kept exactly, Anthropic's prompt-cache marks, usage with
thinking and cache counted, and the app's own retries."""

from __future__ import annotations

import asyncio
import json
import threading
from collections.abc import Iterator
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

import pytest
from mcp.types import Tool

from inventory_lens.app import llm
from inventory_lens.app.prices import Usage

KEY = "AIzaSyTEST-KEY-never-shown-0123456789"
SIGNATURE = "CiQB0e2Kb3J0aG91Z2h0LXNpZ25hdHVyZQ=="
TOOLS = llm.tools_for([Tool(
    name="validate_field_mapping", description="Validate a Field Mapping.",
    input_schema={"type": "object", "required": ["workspace", "mapping"], "properties": {
        "workspace": {"type": "string"},
        "mapping": {"type": "object", "additionalProperties": True}}})])


@dataclass
class Answer:
    status: int = 200
    events: list[bytes] = field(default_factory=list)
    body: bytes = b""
    drop: bool = False  # close the connection without answering


@dataclass
class FakeVendor:
    answers: list[Answer]
    requests: list[tuple[str, dict[str, Any]]] = field(default_factory=list)
    port: int = 0


@pytest.fixture
def vendor() -> Iterator[FakeVendor]:
    fake = FakeVendor([])

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args: Any) -> None:
            pass

        def do_POST(self) -> None:
            body = json.loads(self.rfile.read(int(self.headers["content-length"])))
            fake.requests.append((self.path, body))
            answer = fake.answers.pop(0)
            if answer.drop:
                self.connection.close()
                return
            self.send_response(answer.status)
            if answer.status == 200:
                self.send_header("content-type", "text/event-stream")
                self.end_headers()
                for event in answer.events:
                    self.wfile.write(event)
            else:
                self.send_header("content-type", "application/json")
                self.send_header("content-length", str(len(answer.body)))
                self.end_headers()
                self.wfile.write(answer.body)

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    fake.port = server.server_port
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield fake
    finally:
        server.shutdown()


def gemini(*chunks: dict[str, Any]) -> Answer:
    return Answer(events=[b"data: " + json.dumps(chunk).encode() + b"\r\n\r\n"
                          for chunk in chunks])


def gemini_error(status: int, message: str) -> Answer:
    return Answer(status=status, body=json.dumps(
        {"error": {"code": status, "message": message, "status": "ERROR"}}).encode())


def model(fake: FakeVendor, provider: str = "gemini") -> llm.LiteLLMModel:
    name = {"gemini": "gemini/gemini-3.8-flash",
            "anthropic": "anthropic/claude-sonnet-5-5"}[provider]
    return llm.LiteLLMModel(provider, name, KEY, api_base=f"http://127.0.0.1:{fake.port}",
                            retry_waits=(0.01, 0.01, 0.01))


def complete(chosen: llm.LiteLLMModel, messages: list[dict[str, Any]],
             texts: list[str] | None = None,
             retries: list[tuple[float, str]] | None = None) -> llm.Reply:
    sink = texts if texts is not None else []
    tried = retries if retries is not None else []
    return asyncio.run(chosen.complete(
        "The system prompt.", messages, TOOLS, sink.append,
        lambda wait, code: tried.append((wait, code))))


TOOL_CALL = gemini(
    {"candidates": [{"content": {"role": "model", "parts": [{"text": "Let me check "}]}}]},
    {"candidates": [{"content": {"role": "model", "parts": [{"text": "the mapping."}]}}]},
    {"candidates": [{"content": {"role": "model", "parts": [
        {"functionCall": {"name": "validate_field_mapping",
                          "args": {"workspace": "/w", "mapping": {"movements": {}}}},
         "thoughtSignature": SIGNATURE}]}, "finishReason": "STOP"}],
     "usageMetadata": {"promptTokenCount": 24_000, "candidatesTokenCount": 60,
                       "thoughtsTokenCount": 240, "cachedContentTokenCount": 20_000,
                       "totalTokenCount": 24_300}})
REPLY = gemini(
    {"candidates": [{"content": {"role": "model", "parts": [
        {"text": "It is valid.", "thoughtSignature": SIGNATURE}]}, "finishReason": "STOP"}],
     "usageMetadata": {"promptTokenCount": 24_500, "candidatesTokenCount": 4,
                       "totalTokenCount": 24_504}})


def test_gemini_streams_text_and_keeps_thought_signatures_exactly(vendor: FakeVendor) -> None:
    vendor.answers = [TOOL_CALL, REPLY]
    texts: list[str] = []
    chosen = model(vendor)
    first = complete(chosen, [{"role": "user", "content": "Map my files."}], texts)

    assert texts == ["Let me check ", "the mapping."]
    assert first.message["content"] == "Let me check the mapping."
    (tool_call,) = first.message["tool_calls"]
    assert tool_call["provider_specific_fields"] == {"thought_signature": SIGNATURE}
    assert json.loads(tool_call["function"]["arguments"]) == {
        "workspace": "/w", "mapping": {"movements": {}}}
    # Thinking counts as output; cached tokens are part of the input.
    assert first.usage == Usage(24_000, 20_000, 0, 300, 240)

    # The reply goes back through the saved chat (JSON) and out again unchanged: Gemini gets
    # its signature on the same function call.
    saved = json.loads(json.dumps(first.message))
    complete(chosen, [{"role": "user", "content": "Map my files."}, saved,
                      {"role": "tool", "tool_call_id": tool_call["id"],
                       "content": json.dumps({"valid": True})}])
    path, sent = vendor.requests[1]
    assert path.startswith("/models/gemini-3.8-flash:streamGenerateContent")
    model_turn = sent["contents"][1]
    assert model_turn["role"] == "model"
    assert [part.get("thoughtSignature") for part in model_turn["parts"]] == [None, SIGNATURE]
    assert sent["contents"][2]["parts"][0]["function_response"]["response"] == {"valid": True}
    assert sent["system_instruction"]["parts"][0]["text"] == "The system prompt."
    # The tools went in Gemini's `parameters`, as LiteLLM converts them (the spike's choice).
    (declaration,) = sent["tools"][0]["function_declarations"]
    assert declaration["name"] == "validate_field_mapping"
    assert "parameters" in declaration and "parametersJsonSchema" not in declaration


def test_busy_and_dropped_calls_are_retried_and_said_so(vendor: FakeVendor) -> None:
    vendor.answers = [gemini_error(503, "This model is currently experiencing high demand."),
                      Answer(drop=True),
                      gemini_error(429, "Resource exhausted. Please retry in 0.01s."), REPLY]
    retries: list[tuple[float, str]] = []
    reply = complete(model(vendor), [{"role": "user", "content": "Hi"}], retries=retries)
    assert reply.message["content"] == "It is valid."
    # A dropped connection reaches LiteLLM as a server error or a connection error.
    assert [code for _, code in retries][0::2] == ["busy", "busy"]
    assert retries[1][1] in ("busy", "connection")
    assert len(vendor.requests) == 4


def test_retries_stop_after_the_last_wait(vendor: FakeVendor) -> None:
    vendor.answers = [gemini_error(503, "Overloaded.") for _ in range(4)]
    with pytest.raises(llm.ProviderError) as refused:
        complete(model(vendor), [{"role": "user", "content": "Hi"}])
    assert refused.value.code == "busy"
    assert len(vendor.requests) == 4


def test_a_used_up_daily_quota_is_not_retried(vendor: FakeVendor) -> None:
    vendor.answers = [gemini_error(429, (
        "You exceeded your current quota. Quota exceeded for metric: "
        "generativelanguage.googleapis.com/generate_content_free_tier_requests, limit: 20, "
        "model: gemini-3.8-flash. quotaId: GenerateRequestsPerDayPerProjectPerModel-FreeTier"))]
    retries: list[tuple[float, str]] = []
    with pytest.raises(llm.ProviderError) as refused:
        complete(model(vendor), [{"role": "user", "content": "Hi"}], retries=retries)
    assert refused.value.code == "quota"
    assert retries == [] and len(vendor.requests) == 1


def test_a_refused_key_is_reported_without_the_key(vendor: FakeVendor) -> None:
    vendor.answers = [gemini_error(400, f"API key not valid: {KEY}. Please pass a valid key.")]
    with pytest.raises(llm.ProviderError) as refused:
        complete(model(vendor), [{"role": "user", "content": "Hi"}])
    assert KEY not in str(refused.value)
    assert KEY not in repr(model(vendor))


def test_claude_gets_the_prefix_and_the_conversation_marked_for_its_prompt_cache(
        vendor: FakeVendor) -> None:
    def event(kind: str, **data: Any) -> bytes:
        return f"event: {kind}\ndata: {json.dumps({'type': kind, **data})}\n\n".encode()

    vendor.answers = [Answer(events=[
        event("message_start", message={
            "id": "m1", "type": "message", "role": "assistant", "model": "claude-sonnet-5-5",
            "content": [], "stop_reason": None,
            "usage": {"input_tokens": 12, "cache_creation_input_tokens": 3_000,
                      "cache_read_input_tokens": 34_000, "output_tokens": 1}}),
        event("content_block_start", index=0, content_block={"type": "text", "text": ""}),
        event("content_block_delta", index=0, delta={"type": "text_delta", "text": "Hello."}),
        event("content_block_stop", index=0),
        event("message_delta", delta={"stop_reason": "end_turn"}, usage={"output_tokens": 9}),
        event("message_stop")])]
    reply = complete(model(vendor, "anthropic"), [
        {"role": "user", "content": "Map my files."},
        {"role": "assistant", "content": None, "tool_calls": [{
            "id": "toolu_1", "type": "function",
            "function": {"name": "validate_field_mapping", "arguments": "{}"}}]},
        {"role": "tool", "tool_call_id": "toolu_1", "content": "{\"valid\": true}"}])

    assert reply.usage == Usage(37_012, 34_000, 3_000, 9, 0)
    path, sent = vendor.requests[0]
    assert path == "/v1/messages"
    assert sent["system"] == [{"type": "text", "text": "The system prompt.",
                               "cache_control": {"type": "ephemeral"}}]
    assert sent["messages"][-1]["content"][-1]["cache_control"] == {"type": "ephemeral"}
    assert sent["tools"][0]["name"] == "validate_field_mapping"
    assert sent["max_tokens"] == llm.MAX_OUTPUT_TOKENS
