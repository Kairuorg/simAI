"""Measurements, not CI gates: real bge-m3 quality and retrieval latency at 5k memories.

Run with the dev stack and a local Ollama that has bge-m3:
  SIMAI_TEST_DATABASE_URL=... uv run pytest -m eval -s tests/integration/test_memory_eval.py
"""

import os
import statistics
import time
import uuid

import httpx2
import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from simai.auth.models import User
from simai.core.classification import DataClass
from simai.llm.adapters.openai_compat import OpenAICompatProvider
from simai.llm.embeddings import EmbeddingService
from simai.memory.service import Memory
from tests.evals.golden import evaluate, seed
from tests.fakes import FakeEmbedder

pytestmark = [pytest.mark.integration, pytest.mark.eval]

OLLAMA_URL = os.environ.get("SIMAI_EVAL_OLLAMA_URL", "http://127.0.0.1:11434/v1/")


async def test_golden_set_with_real_bge_m3(db: AsyncSession) -> None:
    client = httpx2.AsyncClient(base_url=OLLAMA_URL, timeout=60.0)
    try:
        backend = OpenAICompatProvider(client, api_key=None)
        service = EmbeddingService("openai_compat:bge-m3", backend, 1024, DataClass.PERSONAL, 60.0)
        hybrid = Memory(service)
        owner, ids = await seed(db, hybrid)
        for k in (1, 3, 5):
            print(f"\nbge-m3 hybrid: {(await evaluate(db, hybrid, owner, ids, k=k)).summary()}")
        print(f"FTS only:      {(await evaluate(db, Memory(None), owner, ids, k=5)).summary()}")
        report = await evaluate(db, hybrid, owner, ids, k=5)
        assert report.recall >= 0.90, report.summary()
    finally:
        await client.aclose()


async def test_retrieval_latency_at_5k_memories(db: AsyncSession) -> None:
    """Exact (sequential) cosine scan + FTS over 5,000 synthetic 1024-dim memories."""
    user = User(email=f"load-{uuid.uuid4().hex[:8]}@example.com", password_hash="x")
    db.add(user)
    await db.flush()
    await db.execute(
        text("""
        INSERT INTO memory_items (id, owner_id, type, content, search_text, origin, status,
               sensitivity, confidence, source, tainted, version, conflicts, created_at, updated_at,
               approved_at)
        SELECT gen_random_uuid(), :owner, 'semantic',
               'Sentetik not ' || g || ': proje ' || (g % 97) || ' toplanti ' || (g % 13)
                 || ' kahve ' || (g % 7),
               'sentetik not ' || g || ': proje ' || (g % 97) || ' toplanti ' || (g % 13)
                 || ' kahve ' || (g % 7),
               'user_stated', 'approved', 'personal', 1.0, '{}'::jsonb, false, 1, '[]'::jsonb,
               now(), now(), now()
          FROM generate_series(1, 5000) AS g
        """),
        {"owner": user.id},
    )
    await db.execute(
        text("""
        INSERT INTO memory_embeddings (memory_id, model_id, dims, embedding, created_at)
        SELECT m.id, 'openai_compat:fake', 1024,
               ARRAY(SELECT random() - 0.5 FROM generate_series(1, 1024)
                      WHERE m.id IS NOT NULL)::float4[]::vector,
               now()
          FROM memory_items AS m WHERE m.owner_id = :owner
        """),
        {"owner": user.id},
    )
    await db.commit()
    await db.execute(text("ANALYZE memory_items"))
    await db.execute(text("ANALYZE memory_embeddings"))

    service = EmbeddingService("openai_compat:fake", FakeEmbedder(1024), 1024, DataClass.PERSONAL)
    for label, memory in (("fts", Memory(None)), ("hybrid", Memory(service))):
        timings: list[float] = []
        for i in range(30):
            started = time.perf_counter()
            found = await memory.search(db, user.id, f"proje {i} toplantı kahve", k=10)
            timings.append((time.perf_counter() - started) * 1000)
            assert found
        timings.sort()
        p50, p95 = statistics.median(timings), timings[int(len(timings) * 0.95) - 1]
        print(f"\n{label} @5k: p50={p50:.1f} ms p95={p95:.1f} ms")
        assert p95 < 500
