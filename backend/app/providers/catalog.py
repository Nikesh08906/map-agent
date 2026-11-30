"""Model metadata and per-role fallback routes, built from configuration."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from decimal import Decimal

from app.core.states import AgentRole, ProviderName
from app.providers.types import Usage

MILLION = Decimal(1_000_000)


@dataclass(frozen=True, slots=True)
class ModelSpec:
    provider: ProviderName
    model: str
    input_cost_per_mtok: Decimal | None = None
    output_cost_per_mtok: Decimal | None = None
    context_window: int | None = None
    supports_json_schema: bool = False

    @property
    def key(self) -> str:
        return f"{self.provider}:{self.model}"

    def cost(self, usage: Usage) -> Decimal | None:
        """USD cost, or None when the model's prices aren't configured."""
        if self.input_cost_per_mtok is None or self.output_cost_per_mtok is None:
            return None
        return (
            Decimal(usage.prompt_tokens) * self.input_cost_per_mtok
            + Decimal(usage.completion_tokens) * self.output_cost_per_mtok
        ) / MILLION


def parse_model_ref(ref: str) -> tuple[ProviderName, str]:
    """``"GROQ:llama-3.3-70b"`` → (GROQ, model). Only the first colon separates, because
    some model ids (OpenRouter's ``...:free``) contain colons themselves."""
    provider, sep, model = ref.strip().partition(":")
    if not sep or not model:
        raise ValueError(f"model reference must look like PROVIDER:model, got {ref!r}")
    try:
        return ProviderName(provider.upper()), model
    except ValueError:
        known = ", ".join(p.value for p in ProviderName)
        raise ValueError(f"unknown provider {provider!r} in {ref!r} (known: {known})") from None


def _decimal(value: object) -> Decimal | None:
    return None if value is None else Decimal(str(value))


class ModelCatalog:
    def __init__(
        self,
        routes: Mapping[str, Sequence[str]],
        models: Mapping[str, Mapping[str, float | int | bool]] | None = None,
    ) -> None:
        models = models or {}
        self._specs: dict[str, ModelSpec] = {}
        for ref, meta in models.items():
            self._spec_for(ref, meta)
        if "default" not in routes:
            raise ValueError("llm_routes needs a 'default' entry")
        self._routes: dict[str, tuple[ModelSpec, ...]] = {}
        for role, refs in routes.items():
            if role != "default":
                try:
                    AgentRole(role.upper())
                except ValueError:
                    raise ValueError(f"unknown agent role {role!r} in llm_routes") from None
            if not refs:
                raise ValueError(f"route {role!r} is empty")
            self._routes[role.lower()] = tuple(self._spec_for(r, models.get(r, {})) for r in refs)

    def _spec_for(self, ref: str, meta: Mapping[str, float | int | bool]) -> ModelSpec:
        provider, model = parse_model_ref(ref)
        key = f"{provider}:{model}"
        if key not in self._specs:
            allowed = {
                "input_cost_per_mtok",
                "output_cost_per_mtok",
                "context_window",
                "supports_json_schema",
            }
            unknown = set(meta) - allowed
            if unknown:
                raise ValueError(f"unknown llm_models fields for {ref}: {sorted(unknown)}")
            window = meta.get("context_window")
            self._specs[key] = ModelSpec(
                provider=provider,
                model=model,
                input_cost_per_mtok=_decimal(meta.get("input_cost_per_mtok")),
                output_cost_per_mtok=_decimal(meta.get("output_cost_per_mtok")),
                context_window=int(window) if window is not None else None,
                supports_json_schema=bool(meta.get("supports_json_schema", False)),
            )
        return self._specs[key]

    def route(self, role: AgentRole | str) -> tuple[ModelSpec, ...]:
        name = str(role).lower()
        return self._routes.get(name, self._routes["default"])

    def specs(self) -> list[ModelSpec]:
        return list(self._specs.values())
