"""The simulated Analyst: a Gemini model answering strictly from the Persona Sheet.

It only ever sees the Persona Sheet, the conversation and the engine's dialogs, never the
Data Sources or the Workspace. A dialog it answers, and its answer, stay in its own
conversation, so it answers the plugin consistently afterwards; the answer itself goes to
the engine, not to the plugin. Calls go to the Google Generative Language API with the key
in the `x-goog-api-key` header.
"""

from __future__ import annotations

import json
import time
import urllib.error
import urllib.request
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

from headless_eval.dialogs import ACCEPT, DECLINE, Dialog, DialogAnswer, fit_to_schema
from headless_eval.limits import backoff

KEY_VARIABLE = "INVENTORY_LENS_EVAL_GEMINI_API_KEY"
API = "https://generativelanguage.googleapis.com/v1beta/models"
END = "[END]"
MAX_BACKOFF_SECONDS = 120  # the longest wait before retrying a rate-limit or overload error

INSTRUCTIONS = """\
You are role-playing the Analyst described in the Persona Sheet below, in a conversation
with an inventory-segmentation consultant (an AI plugin). Stay in character throughout.

Rules:
- Answer only from the Persona Sheet. If it does not say, answer that you do not know;
  never invent facts, numbers, files, codes or preferences.
- Say what the Persona Sheet says even when the consultant's numbers disagree with it.
  If the consultant shows you a conflict and asks you to check, follow the Persona
  Sheet's instructions for what you find when you check.
- Agree to, or confirm, what the consultant shows you only when it matches the Persona
  Sheet; otherwise correct it. Agree to the data notice when asked.
- Answer every question the consultant asks in one message. Keep replies short, as a
  busy practitioner would: a few sentences, no headings, no lists unless needed.
- Never ask for a Segmentation Run, and decline one if offered, unless the Persona Sheet
  says otherwise. Never ask for anything the Persona Sheet does not give you a reason to.
- Write in the language the Persona Sheet says you use.
- When the consultant says the Segmentation Plan is confirmed and asks nothing more, or
  when there is nothing left for you to answer, reply with exactly {end} and nothing else.

Persona Sheet:

{sheet}
"""


DIALOG = """\
(Inventory Lens opened a dialog on your screen, outside the chat, for you to answer. The
consultant does not see your answer. The dialog says:

{message}

Its fields:
{fields}

Answer it as yourself, by the same rules: accept it when what it asks you to confirm
matches your Persona Sheet; when something in it is wrong, accept it with its fields filled
in to correct it if its fields allow that, and otherwise decline it. Decline it if it asks
you to agree to something you have not been shown or do not want.

Reply with only a JSON object: {{"action": "accept" or "decline", "content": {{each field
you fill in: its value, of the field's type}}}}.)"""


class AnalystError(RuntimeError):
    """The simulated Analyst could not answer."""


def api_key(parent: Mapping[str, str]) -> str:
    key = parent.get(KEY_VARIABLE, "").strip()
    if not key:
        raise AnalystError(f"Set {KEY_VARIABLE} to a Gemini API key.")
    return key


@dataclass
class SimulatedAnalyst:
    persona_sheet: str
    opening: str
    model: str
    key: str
    # The conversation as Gemini sees it: the consultant is "user", the Analyst "model".
    contents: list[dict[str, Any]] = field(default_factory=list)

    def answer(self, consultant: str) -> str:
        """The Analyst's reply to the consultant's latest message."""
        return self._ask(consultant.strip() or "(The consultant sent an empty message.)")

    def answer_dialog(self, dialog: Dialog) -> DialogAnswer:
        """The Analyst's answer to one of the engine's dialogs: accept, decline, or accept
        with fields filled in to correct what it shows."""
        reply = self._ask(DIALOG.format(message=dialog.message.strip(),
                                        fields=dialog.describe_fields()), json_reply=True)
        try:
            data = json.loads(reply)
        except ValueError as error:
            raise AnalystError(f"the Analyst's dialog answer is not JSON: {reply[:300]}") from error
        action = str(data.get("action", "")).strip().lower() if isinstance(data, dict) else ""
        if action not in (ACCEPT, DECLINE):
            raise AnalystError(f"the Analyst's dialog answer has no action: {reply[:300]}")
        content = data.get("content") if action == ACCEPT else None
        return DialogAnswer(action, fit_to_schema(content if isinstance(content, dict) else {},
                                                  dialog.schema) if action == ACCEPT else {})

    def _ask(self, text: str, json_reply: bool = False) -> str:
        if not self.contents:
            text = f"(You opened the conversation by saying: {self.opening})\n\n{text}"
        self.contents.append({"role": "user", "parts": [{"text": text}]})
        reply = self._generate(json_reply).strip()
        self.contents.append({"role": "model", "parts": [{"text": reply}]})
        return reply

    def _generate(self, json_reply: bool = False) -> str:
        config: dict[str, Any] = {"temperature": 0.0, "thinkingConfig": {"thinkingLevel": "low"}}
        if json_reply:
            config["responseMimeType"] = "application/json"
        body = {
            "systemInstruction": {"parts": [{
                "text": INSTRUCTIONS.format(end=END, sheet=self.persona_sheet),
            }]},
            "contents": self.contents,
            "generationConfig": config,
        }
        request = urllib.request.Request(
            f"{API}/{self.model}:generateContent", data=json.dumps(body).encode(),
            headers={"Content-Type": "application/json", "x-goog-api-key": self.key},
            method="POST",
        )
        for attempt in range(4):
            try:
                with urllib.request.urlopen(request, timeout=300) as response:
                    data = json.load(response)
                break
            except urllib.error.HTTPError as error:
                detail = error.read().decode(errors="replace")[:500]
                if error.code in (429, 500, 503) and attempt < 3:
                    time.sleep(backoff(attempt, MAX_BACKOFF_SECONDS))
                    continue
                raise AnalystError(f"Gemini returned {error.code}: {detail}") from error
            except (urllib.error.URLError, TimeoutError) as error:
                if attempt < 3:
                    time.sleep(backoff(attempt, MAX_BACKOFF_SECONDS))
                    continue
                raise AnalystError(f"Gemini could not be reached: {error}") from error
        candidates = data.get("candidates") or []
        parts = (candidates[0].get("content") or {}).get("parts") if candidates else None
        if not parts:
            raise AnalystError(f"Gemini returned no answer: {json.dumps(data)[:500]}")
        return "".join(str(part.get("text", "")) for part in parts)
