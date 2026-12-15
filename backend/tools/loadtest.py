"""Load and latency measurements against a running SimAI (Phase 7.4).

Run through ``scripts/loadtest.sh``, which starts a throwaway Compose project
(``simai-load``) with the stub model: no paid API, no real accounts. Synthetic data only.

Scenarios:

- ``api``: concurrent clients reading the usual pages (1, 10, 50 clients);
- ``chat``: concurrent chat runs (1, 5, 20); per run: POST latency, queue lag (until the
  worker starts it), time to first token and time to completion, from the run's SSE;
- ``approval``: a run that needs approval: time to the approval card, approve, finish;
- ``fanout``: one notification reaching 1, 5 and 20 open companion streams;
- ``bulk``: many runs at a fixed concurrency (throughput; the script measures the
  database before and after).

Usage: python tools/loadtest.py --base-url URL --setup-code CODE [--quick] [--out FILE]
"""

import argparse
import asyncio
import json
import statistics
import sys
import time
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import httpx

EMAIL = "load@example.com"
PASSWORD = "load test correct horse battery"  # noqa: S105 - synthetic throwaway account
READ_PATHS = (
    "/api/auth/me",
    "/api/conversations",
    "/api/notifications",
    "/api/activity/usage",
    "/api/companion/snapshot",
)


def pct(values: list[float], p: float) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    k = max(0, min(len(ordered) - 1, round(p / 100 * (len(ordered) - 1))))
    return round(ordered[k], 1)


def summary(values: list[float]) -> dict[str, Any]:
    return {
        "n": len(values),
        "p50_ms": pct(values, 50),
        "p95_ms": pct(values, 95),
        "max_ms": round(max(values), 1) if values else None,
        "mean_ms": round(statistics.fmean(values), 1) if values else None,
    }


def ms(since: float) -> float:
    return (time.perf_counter() - since) * 1000


@dataclass
class RunTiming:
    post_ms: float = 0.0
    queue_ms: float | None = None
    ttft_ms: float | None = None
    total_ms: float | None = None
    status: str = "unknown"
    events: list[str] = field(default_factory=list)


class Client:
    def __init__(self, base_url: str, connections: int = 100) -> None:
        self.http = httpx.AsyncClient(
            base_url=base_url,
            headers={"Origin": base_url},
            timeout=httpx.Timeout(120.0, connect=10.0),
            limits=httpx.Limits(max_connections=connections, max_keepalive_connections=connections),
        )

    @property
    def csrf(self) -> dict[str, str]:
        return {"X-CSRF-Token": self.http.cookies.get("simai_csrf") or ""}

    async def sign_in(self, setup_code: str) -> None:
        if (await self.http.get("/api/setup/status")).json()["setup_required"]:
            r = await self.http.post(
                "/api/setup",
                json={"setup_code": setup_code, "email": EMAIL, "password": PASSWORD},
            )
            r.raise_for_status()
        else:
            r = await self.http.post("/api/auth/login", json={"email": EMAIL, "password": PASSWORD})
            r.raise_for_status()

    async def post(self, path: str, body: Any = None) -> httpx.Response:
        if body is None:
            return await self.http.post(path, headers=self.csrf)
        return await self.http.post(path, json=body, headers=self.csrf)

    async def send(self, text: str) -> tuple[str, float]:
        conv = (await self.post("/api/conversations", {})).json()["id"]
        started = time.perf_counter()
        r = await self.post(f"/api/conversations/{conv}/messages", {"content": text})
        r.raise_for_status()
        return r.json()["run"]["id"], ms(started)

    async def follow(
        self, run_id: str, started: float, timing: RunTiming, stop_at: set[str]
    ) -> RunTiming:
        """Read the run's SSE until a status in ``stop_at``."""
        event = ""
        async with self.http.stream("GET", f"/api/runs/{run_id}/events") as resp:
            async for line in resp.aiter_lines():
                if line.startswith("event: "):
                    event = line[7:]
                    timing.events.append(event)
                elif line.startswith("data: "):
                    data = json.loads(line[6:])
                    if event == "run.status":
                        st = data.get("status", "")
                        if st == "executing" and timing.queue_ms is None:
                            timing.queue_ms = ms(started)
                        if st in stop_at:
                            timing.status = st
                            timing.total_ms = ms(started)
                            return timing
                    elif event == "text.delta" and timing.ttft_ms is None:
                        timing.ttft_ms = ms(started)
        return timing

    async def chat_run(self, text: str = "Merhaba") -> RunTiming:
        started = time.perf_counter()
        run_id, post_ms = await self.send(text)
        timing = RunTiming(post_ms=post_ms)
        return await self.follow(run_id, started, timing, {"completed", "failed", "cancelled"})

    async def close(self) -> None:
        await self.http.aclose()


async def gather_limited(n: int, factory: Callable[[], Awaitable[Any]]) -> list[Any]:
    return await asyncio.gather(*(factory() for _ in range(n)), return_exceptions=True)


async def _reader(
    c: Client, n: int, deadline: float, latencies: list[float], errors: dict[str, int]
) -> None:
    while time.perf_counter() < deadline:
        path = READ_PATHS[n % len(READ_PATHS)]
        n += 1
        t = time.perf_counter()
        try:
            r = await c.http.get(path)
            if r.status_code >= 400:
                errors[str(r.status_code)] = errors.get(str(r.status_code), 0) + 1
            else:
                latencies.append(ms(t))
        except httpx.HTTPError as exc:
            errors[type(exc).__name__] = errors.get(type(exc).__name__, 0) + 1


async def scenario_api(c: Client, levels: list[int], seconds: float) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for clients in levels:
        latencies: list[float] = []
        errors: dict[str, int] = {}
        deadline = time.perf_counter() + seconds

        await asyncio.gather(*(_reader(c, i, deadline, latencies, errors) for i in range(clients)))
        total = len(latencies) + sum(errors.values())
        out[str(clients)] = {
            **summary(latencies),
            "requests": total,
            "rps": round(total / seconds, 1),
            "errors": errors,
            "error_rate": round(sum(errors.values()) / total, 4) if total else 0,
        }
        print(f"api clients={clients}: {out[str(clients)]}", file=sys.stderr)
    return out


async def scenario_chat(c: Client, levels: list[int], rounds: int) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for concurrent in levels:
        timings: list[RunTiming] = []
        failures: list[str] = []
        for _ in range(rounds):
            results = await gather_limited(concurrent, c.chat_run)
            for r in results:
                if isinstance(r, RunTiming):
                    timings.append(r)
                else:
                    failures.append(repr(r)[:200])
        done = [t for t in timings if t.status == "completed"]
        out[str(concurrent)] = {
            "runs": len(timings) + len(failures),
            "completed": len(done),
            "failures": failures[:5],
            "statuses": {
                s: sum(1 for t in timings if t.status == s) for s in {t.status for t in timings}
            },
            "post": summary([t.post_ms for t in timings]),
            "queue_lag": summary([t.queue_ms for t in timings if t.queue_ms is not None]),
            "ttft": summary([t.ttft_ms for t in timings if t.ttft_ms is not None]),
            "total": summary([t.total_ms for t in done if t.total_ms is not None]),
        }
        print(f"chat concurrent={concurrent}: {out[str(concurrent)]}", file=sys.stderr)
    return out


async def scenario_approval(c: Client, repeats: int) -> dict[str, Any]:
    to_card: list[float] = []
    to_done: list[float] = []
    statuses: list[str] = []
    for _ in range(repeats):
        started = time.perf_counter()
        run_id, post_ms = await c.send("Notu oluştur ve sil")
        timing = await c.follow(
            run_id,
            started,
            RunTiming(post_ms=post_ms),
            {"awaiting_approval", "completed", "failed"},
        )
        if timing.status != "awaiting_approval":
            statuses.append(timing.status)
            continue
        to_card.append(timing.total_ms or 0)
        run = (await c.http.get(f"/api/runs/{run_id}")).json()
        approval = run["approvals"][0]["id"]
        t = time.perf_counter()
        r = await c.post(f"/api/approvals/{approval}/approve")
        r.raise_for_status()
        done = await c.follow(run_id, t, RunTiming(), {"completed", "failed"})
        statuses.append(done.status)
        if done.total_ms is not None:
            to_done.append(done.total_ms)
    return {
        "repeats": repeats,
        "statuses": {s: statuses.count(s) for s in set(statuses)},
        "until_approval_card": summary(to_card),
        "approve_to_completed": summary(to_done),
    }


async def _stream_until(
    c: Client, marker: str, ready: asyncio.Event, started: list[float]
) -> float:
    async with c.http.stream("GET", "/api/stream") as resp:
        ready.set()
        async for line in resp.aiter_lines():
            if marker in line and started:
                return ms(started[0])
    raise RuntimeError("stream ended")


async def scenario_fanout(c: Client, levels: list[int]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for devices in levels:
        marker = f"load-{uuid.uuid4().hex[:8]}"
        rule = (
            await c.post(
                "/api/automations",
                {
                    "name": marker,
                    "cron": "0 7 * * *",
                    "action": {"kind": "notify", "title": marker, "body": "load test"},
                },
            )
        ).json()
        started: list[float] = []
        events = [asyncio.Event() for _ in range(devices)]
        tasks = [
            asyncio.create_task(asyncio.wait_for(_stream_until(c, marker, e, started), 60))
            for e in events
        ]
        await asyncio.gather(*(e.wait() for e in events))
        await asyncio.sleep(0.5)  # streams subscribed
        started.append(time.perf_counter())
        (await c.post(f"/api/automations/{rule['id']}/run")).raise_for_status()
        results = await asyncio.gather(*tasks, return_exceptions=True)
        got = [r for r in results if isinstance(r, float)]
        await c.http.delete(f"/api/automations/{rule['id']}", headers=c.csrf)
        out[str(devices)] = {**summary(got), "delivered": len(got), "devices": devices}
        print(f"fanout devices={devices}: {out[str(devices)]}", file=sys.stderr)
    return out


async def scenario_bulk(c: Client, runs: int, concurrency: int) -> dict[str, Any]:
    sem = asyncio.Semaphore(concurrency)
    timings: list[RunTiming] = []
    failures = 0

    async def one() -> None:
        nonlocal failures
        async with sem:
            try:
                timings.append(await c.chat_run("Merhaba"))
            except Exception:
                failures += 1

    started = time.perf_counter()
    await asyncio.gather(*(one() for _ in range(runs)))
    seconds = time.perf_counter() - started
    done = [t for t in timings if t.status == "completed"]
    return {
        "runs": runs,
        "concurrency": concurrency,
        "completed": len(done),
        "failures": failures,
        "seconds": round(seconds, 1),
        "runs_per_second": round(len(done) / seconds, 2),
        "total": summary([t.total_ms for t in done if t.total_ms is not None]),
        "queue_lag": summary([t.queue_ms for t in timings if t.queue_ms is not None]),
    }


async def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base-url", required=True)
    parser.add_argument("--setup-code", default="")
    parser.add_argument("--quick", action="store_true", help="smaller levels, for a smoke run")
    parser.add_argument("--only", default="api,chat,approval,fanout,bulk")
    parser.add_argument("--bulk-runs", type=int, default=1000)
    parser.add_argument("--out", default="-")
    args = parser.parse_args()
    only = set(args.only.split(","))

    c = Client(args.base_url)
    await c.sign_in(args.setup_code)
    result: dict[str, Any] = {"base_url": args.base_url, "quick": args.quick}
    try:
        if "api" in only:
            levels = [1, 10] if args.quick else [1, 10, 50]
            result["api"] = await scenario_api(c, levels, 5 if args.quick else 20)
        if "chat" in only:
            levels = [1, 5] if args.quick else [1, 5, 20]
            result["chat"] = await scenario_chat(c, levels, 1 if args.quick else 3)
        if "approval" in only:
            result["approval"] = await scenario_approval(c, 2 if args.quick else 10)
        if "fanout" in only:
            result["fanout"] = await scenario_fanout(c, [1, 5] if args.quick else [1, 5, 20])
        if "bulk" in only:
            runs = min(args.bulk_runs, 50) if args.quick else args.bulk_runs
            result["bulk"] = await scenario_bulk(c, runs, 20)
            print(f"bulk: {result['bulk']}", file=sys.stderr)
    finally:
        await c.close()
    text = json.dumps(result, indent=2, ensure_ascii=False)
    if args.out == "-":
        print(text)
    else:
        Path(args.out).write_text(text + "\n")  # noqa: ASYNC240 - once, at the end


if __name__ == "__main__":
    asyncio.run(main())
