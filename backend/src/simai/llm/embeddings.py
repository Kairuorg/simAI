"""Provider-independent embeddings (ADR-0010). Default: a local model via openai_compat."""

import time
import uuid
from dataclasses import dataclass
from typing import Protocol

from sqlalchemy.ext.asyncio import AsyncSession

from simai.core.classification import DataClass
from simai.llm.catalog import split_model_id
from simai.llm.errors import ModelError, NoEligibleModelError, ProviderUnavailableError
from simai.llm.models import UsageRecord


class EmbeddingBackend(Protocol):
    async def embed(
        self, model: str, texts: list[str], *, timeout_seconds: float | None = None
    ) -> tuple[list[list[float]], int]: ...


@dataclass
class EmbeddingService:
    model_id: str
    backend: EmbeddingBackend
    dims: int
    max_data_class: DataClass
    timeout: float = 5.0

    def allows(self, data_class: DataClass) -> bool:
        return self.max_data_class.allows(data_class)

    async def embed(
        self,
        db: AsyncSession,
        owner_id: uuid.UUID,
        texts: list[str],
        *,
        data_class: DataClass,
        timeout_seconds: float | None = None,
    ) -> list[list[float]]:
        """Embed texts and record usage. The data-class gate is checked in code, here."""
        if not self.allows(data_class):
            raise NoEligibleModelError(f"{self.model_id} may not receive {data_class} data")
        if not texts:
            return []
        _, name = split_model_id(self.model_id)
        started = time.monotonic()
        error: ModelError | None = None
        tokens = 0
        try:
            vectors, tokens = await self.backend.embed(
                name, texts, timeout_seconds=timeout_seconds or self.timeout
            )
            if any(len(v) != self.dims for v in vectors):
                raise ProviderUnavailableError(
                    f"{self.model_id} returned vectors that are not {self.dims}-dimensional"
                )
        except ModelError as exc:
            error = exc
            raise
        finally:
            db.add(
                UsageRecord(
                    owner_id=owner_id,
                    model=self.model_id,
                    status="ok" if error is None else "error",
                    error_kind=error.kind if error else None,
                    input_tokens=tokens,
                    latency_ms=int((time.monotonic() - started) * 1000),
                )
            )
        return vectors
