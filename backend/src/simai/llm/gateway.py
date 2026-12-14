"""Model gateway: routing, data-class gate, cost cap, retries and fallback (ADR-0005).

For each model in the route, in order:
1. skip it if unknown, its provider is not configured, the request's data class is
   above the provider's ceiling, it lacks a required capability, or the remaining
   cost budget cannot pay for a useful answer;
2. call it, retrying retryable errors with backoff - but only while nothing has been
   streamed to the user (a partially shown answer is never silently replaced);
3. on a non-retryable error that allows it, fall back to the next model.

Every attempt is written to the usage ledger and the audit log.
"""

import asyncio
import logging
import time
import uuid
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass, field
from decimal import Decimal

from sqlalchemy.ext.asyncio import AsyncSession

from simai.audit import service as audit
from simai.core.classification import DataClass
from simai.llm.catalog import Catalog, ModelInfo, UnknownModelError
from simai.llm.errors import BudgetExhaustedError, ModelError, NoEligibleModelError
from simai.llm.models import UsageRecord
from simai.llm.types import (
    ChatProvider,
    ChatRequest,
    ProviderRequest,
    ProviderResult,
    TextSink,
    ToolResultBlock,
    ToolUseBlock,
)

logger = logging.getLogger(__name__)

# Opus-class models think before answering and thinking counts toward max_tokens;
# below this the answer would likely be cut off, so the call is not attempted.
MIN_OUTPUT_TOKENS = 1024
# Rough, deliberately pessimistic token estimate used only for budget checks.
_CHARS_PER_TOKEN = 3


@dataclass(frozen=True, slots=True)
class CallContext:
    owner_id: uuid.UUID
    run_id: uuid.UUID | None = None
    trace_id: str | None = None


@dataclass(frozen=True, slots=True)
class Attempt:
    model_id: str
    outcome: str  # ok | error:<kind> | skipped:<reason>


@dataclass(slots=True)
class GatewayResult:
    result: ProviderResult
    model: ModelInfo
    cost: Decimal
    attempts: list[Attempt] = field(default_factory=list[Attempt])


@dataclass(frozen=True, slots=True)
class Availability:
    available: bool
    reason: str | None = None


def estimate_input_tokens(request: ChatRequest) -> int:
    size = len(request.system)
    size += sum(len(m.model_dump_json()) for m in request.messages)
    size += sum(len(t.model_dump_json()) for t in request.tools)
    return size // _CHARS_PER_TOKEN + 1


def _uses_tools(request: ChatRequest) -> bool:
    return any(
        isinstance(b, ToolUseBlock | ToolResultBlock) for m in request.messages for b in m.content
    )


class ModelGateway:
    def __init__(
        self,
        catalog: Catalog,
        providers: dict[str, ChatProvider],
        ceilings: dict[str, DataClass],
        *,
        retries: int = 2,
        backoff: Sequence[float] = (0.5, 2.0),
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    ) -> None:
        self.catalog = catalog
        self._providers = providers
        self._ceilings = ceilings
        self._retries = retries
        self._backoff = tuple(backoff)
        self.sleep = sleep

    def provider(self, name: str) -> ChatProvider | None:
        return self._providers.get(name)

    def availability(self, model_id: str) -> Availability:
        try:
            info = self.catalog.get(model_id)
        except UnknownModelError:
            return Availability(False, "unknown_model")
        if info.provider not in self._providers:
            return Availability(False, "provider_not_configured")
        return Availability(True)

    async def stream(
        self,
        db: AsyncSession,
        request: ChatRequest,
        *,
        route: Sequence[str],
        ctx: CallContext,
        on_text: TextSink,
        cost_cap: Decimal | None = None,
    ) -> GatewayResult:
        attempts: list[Attempt] = []
        last_error: ModelError | None = None
        budget_skips = 0
        for model_id in dict.fromkeys(route):  # de-duplicate, keep order
            skip, info, provider_request = self._prepare(request, model_id, cost_cap)
            if skip is not None or info is None or provider_request is None:
                attempts.append(Attempt(model_id, f"skipped:{skip}"))
                budget_skips += skip == "budget"
                continue
            try:
                return await self._call(db, info, provider_request, ctx, on_text, attempts)
            except ModelError as exc:
                last_error = exc
                if not exc.try_fallback:
                    raise
        if last_error is not None:
            raise last_error
        if budget_skips:
            raise BudgetExhaustedError("The remaining budget is too small for a model call")
        reasons = ", ".join(a.outcome for a in attempts) or "empty route"
        raise NoEligibleModelError(f"No usable model ({reasons})")

    def _prepare(
        self, request: ChatRequest, model_id: str, cost_cap: Decimal | None
    ) -> tuple[str | None, ModelInfo | None, ProviderRequest | None]:
        try:
            info = self.catalog.get(model_id)
        except UnknownModelError:
            return "unknown_model", None, None
        if info.provider not in self._providers:
            return "provider_not_configured", None, None
        ceiling = self._ceilings.get(info.provider, DataClass.PUBLIC)
        if not ceiling.allows(request.data_class):
            return "data_class", None, None
        tools = request.tools
        if tools and not info.tools:
            if _uses_tools(request):
                return "no_tool_support", None, None
            tools = []  # plain chat still works without tools
        max_tokens = min(request.max_tokens or info.default_max_tokens, info.max_output_tokens)
        if cost_cap is not None and not info.is_free:
            remaining = cost_cap - info.input_cost(estimate_input_tokens(request))
            # A run that asked for a small answer needs no more than it asked for.
            floor = min(MIN_OUTPUT_TOKENS, max_tokens)
            max_tokens = min(max_tokens, info.affordable_output_tokens(remaining))
            if max_tokens < floor:
                return "budget", None, None
        return (
            None,
            info,
            ProviderRequest(
                model=info.name,
                system=request.system,
                messages=request.messages,
                tools=tools,
                max_tokens=max_tokens,
                server_fallback=info.server_fallback,
                reasoning_off=request.reasoning == "off" and info.reasoning_control,
            ),
        )

    async def _call(
        self,
        db: AsyncSession,
        info: ModelInfo,
        request: ProviderRequest,
        ctx: CallContext,
        on_text: TextSink,
        attempts: list[Attempt],
    ) -> GatewayResult:
        provider = self._providers[info.provider]
        emitted = False

        async def sink(text: str) -> None:
            nonlocal emitted
            emitted = True
            await on_text(text)

        attempt = 0
        while True:
            started = time.monotonic()
            try:
                result = await provider.stream(request, sink)
            except ModelError as exc:
                latency = int((time.monotonic() - started) * 1000)
                attempts.append(Attempt(info.id, f"error:{exc.kind}"))
                await self._record(db, ctx, info, None, latency, error=exc)
                retry = exc.retryable and not emitted and attempt < self._retries
                logger.warning(
                    "model_call_failed",
                    extra={"model": info.id, "error_kind": exc.kind, "will_retry": retry},
                )
                if emitted:
                    exc.try_fallback = False  # never replace a partially shown answer
                if not retry:
                    raise
                await self.sleep(self._backoff[min(attempt, len(self._backoff) - 1)])
                attempt += 1
                continue
            latency = int((time.monotonic() - started) * 1000)
            cost = info.cost(result.usage)
            attempts.append(Attempt(info.id, "ok"))
            await self._record(db, ctx, info, result, latency, cost=cost)
            return GatewayResult(result=result, model=info, cost=cost, attempts=attempts)

    async def _record(
        self,
        db: AsyncSession,
        ctx: CallContext,
        info: ModelInfo,
        result: ProviderResult | None,
        latency_ms: int,
        *,
        cost: Decimal = Decimal(0),
        error: ModelError | None = None,
    ) -> None:
        usage = result.usage if result else None
        db.add(
            UsageRecord(
                owner_id=ctx.owner_id,
                run_id=ctx.run_id,
                model=info.id,
                served_model=result.served_model if result else None,
                status="ok" if error is None else "error",
                error_kind=error.kind if error else None,
                input_tokens=usage.input_tokens if usage else 0,
                output_tokens=usage.output_tokens if usage else 0,
                cache_read_tokens=usage.cache_read_tokens if usage else 0,
                cache_write_tokens=usage.cache_write_tokens if usage else 0,
                cost_estimated=cost,
                latency_ms=latency_ms,
            )
        )
        await audit.record(
            db,
            action="model.call",
            actor="system",
            owner_id=ctx.owner_id,
            target=info.id,
            run_id=ctx.run_id,
            trace_id=ctx.trace_id,
            details={
                "status": "ok" if error is None else "error",
                "error_kind": error.kind if error else None,
                "stop_reason": result.stop_reason if result else None,
                "input_tokens": usage.input_tokens if usage else 0,
                "output_tokens": usage.output_tokens if usage else 0,
                "cost_estimated": str(cost),
                "latency_ms": latency_ms,
            },
        )
