"""The LLM providers and models the app offers, all of them in this one list (ADR-0007).

Each Workspace uses one provider and one of its models, chosen by the Analyst in the app and
recorded in the Workspace. The app calls the vendor directly, never through a hosted router,
with the Analyst's own API key for that provider (keys.py). Claude and Gemini at the mid tier
are supported: they are the ones the full Discovery evaluation covers. OpenAI is offered
labelled experimental until it passes that evaluation (docs/research/app-providers.md).

`litellm_model` is the model's name as LiteLLM takes it, for the agent loop (#91).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Literal

Status = Literal["supported", "experimental"]


@dataclass(frozen=True)
class Model:
    id: str
    label: str
    litellm_model: str


@dataclass(frozen=True)
class Provider:
    id: str
    # The company the notice names: every tool result goes to it (notice.py).
    vendor: str
    label: str
    status: Status
    models: tuple[Model, ...]

    @property
    def default_model(self) -> Model:
        return self.models[0]

    def model(self, model_id: str) -> Model | None:
        return next((model for model in self.models if model.id == model_id), None)


PROVIDERS: tuple[Provider, ...] = (
    Provider(
        id="anthropic", vendor="Anthropic", label="Claude (Anthropic)", status="supported",
        models=(Model("claude-sonnet-5-5", "Claude Sonnet 5.5", "anthropic/claude-sonnet-5-5"),),
    ),
    Provider(
        id="gemini", vendor="Google", label="Gemini (Google)", status="supported",
        models=(Model("gemini-3.8-flash", "Gemini 3.8 Flash", "gemini/gemini-3.8-flash"),),
    ),
    Provider(
        id="openai", vendor="OpenAI", label="OpenAI", status="experimental",
        models=(Model("gpt-6.2-sol", "GPT-6.2 Sol", "openai/gpt-6.2-sol"),),
    ),
)

BY_ID: dict[str, Provider] = {provider.id: provider for provider in PROVIDERS}


def provider(provider_id: object) -> Provider | None:
    return BY_ID.get(provider_id) if isinstance(provider_id, str) else None


def choice(recorded: dict[str, Any] | None) -> tuple[Provider, Model] | None:
    """The provider and model a Workspace records, or None when it records none, or one this
    version of the app does not offer (then the Analyst chooses again)."""
    if recorded is None:
        return None
    found = provider(recorded.get("provider"))
    model = found.model(str(recorded.get("model"))) if found is not None else None
    return (found, model) if found is not None and model is not None else None


def listed() -> list[dict[str, Any]]:
    """The providers and their models, as the page shows them."""
    return [{"id": p.id, "vendor": p.vendor, "label": p.label, "status": p.status,
             "models": [{"id": m.id, "label": m.label} for m in p.models]}
            for p in PROVIDERS]
