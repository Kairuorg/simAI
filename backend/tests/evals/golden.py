"""Retrieval quality on the synthetic golden set (tests/evals/memory_golden.json)."""

import json
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path

from sqlalchemy.ext.asyncio import AsyncSession

from simai.auth.models import User
from simai.memory.service import Memory, MemoryType

GOLDEN = json.loads((Path(__file__).with_name("memory_golden.json")).read_text())


@dataclass
class RetrievalReport:
    k: int
    recall: float
    mrr: float
    queries: int
    misses: list[str] = field(default_factory=list[str])
    mean_query_ms: float = 0.0

    def summary(self) -> str:
        return (
            f"recall@{self.k}={self.recall:.3f} mrr={self.mrr:.3f} "
            f"queries={self.queries} mean_query_ms={self.mean_query_ms:.1f} misses={self.misses}"
        )


async def seed(db: AsyncSession, memory: Memory) -> tuple[uuid.UUID, dict[str, uuid.UUID]]:
    user = User(email=f"golden-{uuid.uuid4().hex[:8]}@example.com", password_hash="x")
    db.add(user)
    await db.flush()
    ids: dict[str, uuid.UUID] = {}
    for key, (memory_type, content) in GOLDEN["memories"].items():
        item = await memory.create(
            db, user.id, content=content, memory_type=MemoryType(memory_type)
        )
        ids[key] = item.id
    await db.commit()
    return user.id, ids


async def evaluate(
    db: AsyncSession, memory: Memory, owner_id: uuid.UUID, ids: dict[str, uuid.UUID], *, k: int
) -> RetrievalReport:
    recall_sum = 0.0
    rr_sum = 0.0
    misses: list[str] = []
    elapsed = 0.0
    queries = GOLDEN["queries"]
    for case in queries:
        started = time.perf_counter()
        found = await memory.search(db, owner_id, case["q"], k=k)
        elapsed += time.perf_counter() - started
        got = [f.item.id for f in found]
        expected = [ids[key] for key in case["expected"]]
        hit = sum(1 for e in expected if e in got)
        recall_sum += hit / len(expected)
        ranks = [got.index(e) + 1 for e in expected if e in got]
        rr_sum += 1 / min(ranks) if ranks else 0.0
        if hit < len(expected):
            misses.append(case["q"])
    n = len(queries)
    return RetrievalReport(k, recall_sum / n, rr_sum / n, n, misses, elapsed / n * 1000)
