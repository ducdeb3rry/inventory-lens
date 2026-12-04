"""A dialog the engine asks the host to show the Analyst (an MCP elicitation, form mode), and
the Analyst's answer to it.

The answer goes back to the engine through the host, never into the plugin model's
conversation (ADR-0006). The simulated Analyst gives it from its Persona Sheet.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any

ACCEPT = "accept"
DECLINE = "decline"
CANCEL = "cancel"
ACTIONS = (ACCEPT, DECLINE, CANCEL)


@dataclass(frozen=True)
class Dialog:
    """What the engine asked: its message and the form's fields, as a JSON Schema object
    of flat primitive properties."""

    server: str
    message: str
    schema: dict[str, Any] = field(default_factory=dict)
    mode: str = "form"

    @property
    def properties(self) -> dict[str, dict[str, Any]]:
        properties = self.schema.get("properties") or {}
        return {str(name): dict(spec) for name, spec in properties.items()}

    @property
    def required(self) -> tuple[str, ...]:
        return tuple(str(name) for name in self.schema.get("required") or ())

    def describe_fields(self) -> str:
        """One line per field: its name, type, allowed values and whether it is required."""
        lines = []
        for name, spec in self.properties.items():
            kind = str(spec.get("type", "string"))
            details = [kind]
            if spec.get("enum"):
                details.append("one of " + ", ".join(json.dumps(v) for v in spec["enum"]))
            if name in self.required:
                details.append("required")
            title = spec.get("description") or spec.get("title")
            lines.append(f"- {name} ({'; '.join(details)})" + (f": {title}" if title else ""))
        return "\n".join(lines) or "(no fields)"


@dataclass(frozen=True)
class DialogAnswer:
    action: str  # accept, decline or cancel
    content: dict[str, Any] = field(default_factory=dict)

    def as_response(self) -> dict[str, Any]:
        """The answer as the host returns it to the engine: content only with accept."""
        if self.action == ACCEPT:
            return {"action": self.action, "content": dict(self.content)}
        return {"action": self.action}

    def describe(self) -> str:
        if self.action != ACCEPT or not self.content:
            return self.action
        return f"{self.action}: " + "; ".join(
            f"{name} = {json.dumps(value, ensure_ascii=False)}"
            for name, value in self.content.items())


@dataclass(frozen=True)
class AnsweredDialog:
    dialog: Dialog
    answer: DialogAnswer

    def as_dict(self) -> dict[str, Any]:
        return {"server": self.dialog.server, "message": self.dialog.message,
                "fields": list(self.dialog.properties), **self.answer.as_response()}


def fit_to_schema(content: dict[str, Any], schema: dict[str, Any]) -> dict[str, Any]:
    """The Analyst's field values in the form's own types: only the form's fields, each
    coerced to its declared type where the value plainly says so (`"true"` for a boolean,
    `"3"` for an integer), and the form's default for a field left out."""
    properties = schema.get("properties") or {}
    fitted: dict[str, Any] = {}
    for name, spec in properties.items():
        if name in content:
            fitted[name] = _coerce(content[name], str(spec.get("type", "string")))
        elif "default" in spec:
            fitted[name] = spec["default"]
    return fitted


def _coerce(value: Any, kind: str) -> Any:
    if kind == "boolean" and isinstance(value, str):
        lowered = value.strip().lower()
        if lowered in ("true", "yes"):
            return True
        if lowered in ("false", "no"):
            return False
    if kind in ("integer", "number") and isinstance(value, str):
        try:
            number = float(value.strip())
        except ValueError:
            return value
        return int(number) if kind == "integer" and number.is_integer() else number
    if kind == "integer" and isinstance(value, float) and value.is_integer():
        return int(value)
    if kind == "string" and not isinstance(value, str):
        return json.dumps(value, ensure_ascii=False) if isinstance(value, (dict, list)) \
            else str(value).lower() if isinstance(value, bool) else str(value)
    return value
