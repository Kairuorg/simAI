"""Model capability catalog loaded from catalog.toml (ADR-0005)."""

import tomllib
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path
from typing import Any

from simai.llm.types import Usage

_MILLION = Decimal(1_000_000)
PROVIDERS = frozenset({"anthropic", "openai_compat"})


@dataclass(frozen=True, slots=True)
class ModelInfo:
    id: str
    provider: str
    name: str
    label: str
    context_window: int
    max_output_tokens: int
    default_max_tokens: int
    tools: bool
    local: bool = False
    server_fallback: bool = False
    # The endpoint accepts ``reasoning_effort: "none"`` (Ollama) to skip thinking.
    reasoning_control: bool = False
    input_usd_per_mtok: Decimal = Decimal(0)
    output_usd_per_mtok: Decimal = Decimal(0)
    cache_read_usd_per_mtok: Decimal = Decimal(0)
    cache_write_usd_per_mtok: Decimal = Decimal(0)
    price_source: str = ""
    known: bool = True

    @property
    def is_free(self) -> bool:
        return self.input_usd_per_mtok == 0 and self.output_usd_per_mtok == 0

    def cost(self, usage: Usage) -> Decimal:
        return (
            usage.input_tokens * self.input_usd_per_mtok
            + usage.output_tokens * self.output_usd_per_mtok
            + usage.cache_read_tokens * self.cache_read_usd_per_mtok
            + usage.cache_write_tokens * self.cache_write_usd_per_mtok
        ) / _MILLION

    def input_cost(self, tokens: int) -> Decimal:
        return tokens * self.input_usd_per_mtok / _MILLION

    def affordable_output_tokens(self, budget_usd: Decimal) -> int:
        if self.output_usd_per_mtok == 0:
            return self.max_output_tokens
        if budget_usd <= 0:
            return 0
        return int(budget_usd * _MILLION / self.output_usd_per_mtok)


class UnknownModelError(ValueError):
    pass


def split_model_id(model_id: str) -> tuple[str, str]:
    provider, sep, name = model_id.partition(":")
    if not sep or not name or provider not in PROVIDERS:
        raise UnknownModelError(f"Invalid model id: {model_id!r}")
    return provider, name


class Catalog:
    def __init__(self, models: list[ModelInfo]) -> None:
        self._models = {m.id: m for m in models}

    @classmethod
    def load(cls, path: Path | None = None) -> "Catalog":
        path = path or Path(__file__).with_name("catalog.toml")
        data = tomllib.loads(path.read_text())
        return cls([_parse(entry) for entry in data.get("model", [])])

    def all(self) -> list[ModelInfo]:
        return list(self._models.values())

    def get(self, model_id: str) -> ModelInfo:
        """Return the declared model, or a conservative entry for an undeclared one.

        Undeclared models are only accepted for local OpenAI-compatible endpoints,
        are treated as text-only (no tools) and free.
        """
        if model_id in self._models:
            return self._models[model_id]
        provider, name = split_model_id(model_id)
        if provider != "openai_compat":
            raise UnknownModelError(f"Model {model_id!r} is not in the catalog")
        return ModelInfo(
            id=model_id,
            provider=provider,
            name=name,
            label=name,
            context_window=8_192,
            max_output_tokens=2_048,
            default_max_tokens=1_024,
            tools=False,
            local=True,
            price_source="undeclared model: capabilities assumed minimal",
            known=False,
        )


def _parse(entry: dict[str, Any]) -> ModelInfo:
    provider, name = split_model_id(str(entry["id"]))

    def money(key: str) -> Decimal:
        return Decimal(str(entry.get(key, "0")))

    return ModelInfo(
        id=str(entry["id"]),
        provider=provider,
        name=name,
        label=str(entry["label"]),
        context_window=int(entry["context_window"]),
        max_output_tokens=int(entry["max_output_tokens"]),
        default_max_tokens=int(entry["default_max_tokens"]),
        tools=bool(entry["tools"]),
        local=bool(entry.get("local", False)),
        server_fallback=bool(entry.get("server_fallback", False)),
        reasoning_control=bool(entry.get("reasoning_control", False)),
        price_source=str(entry.get("price_source", "")),
        input_usd_per_mtok=money("input_usd_per_mtok"),
        output_usd_per_mtok=money("output_usd_per_mtok"),
        cache_read_usd_per_mtok=money("cache_read_usd_per_mtok"),
        cache_write_usd_per_mtok=money("cache_write_usd_per_mtok"),
    )
