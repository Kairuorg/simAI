"""Hybrid memory retrieval in one SQL query (ADR-0010, ADR-0013).

Full-text and vector candidates are fused with Reciprocal Rank Fusion, then weighted
by confidence and recency. Only approved, unexpired memories whose sensitivity is
allowed for the destination are considered.

The full-text query ORs three term sets built from the query: Turkish stems, English
stems, and 5-character prefixes of the folded words (Postgres' Turkish stemmer misses
many inflections, e.g. "içerim" vs "içiyor"; prefixes recover most of them).
"""

import uuid
from dataclasses import dataclass

from sqlalchemy import ARRAY, String, bindparam, text
from sqlalchemy.ext.asyncio import AsyncSession

from simai.memory.models import to_pgvector

RRF_K = 60
POOL = 50
PREFIX_CHARS = 5

_TERMS = f"""
terms AS (
    SELECT quote_literal(t) AS term
      FROM unnest(tsvector_to_array(to_tsvector('turkish'::regconfig, :q))) AS t
    UNION
    SELECT quote_literal(t)
      FROM unnest(tsvector_to_array(to_tsvector('english'::regconfig, :q))) AS t
    UNION
    SELECT quote_literal(left(t, {PREFIX_CHARS})) || ':*'
      FROM unnest(tsvector_to_array(to_tsvector('simple'::regconfig, :folded))) AS t
     WHERE length(t) >= 3
),
query AS (
    SELECT to_tsquery('simple'::regconfig,
                      NULLIF((SELECT string_agg(term, ' | ') FROM terms), '')) AS tsq
)"""

_BASE = """
base AS (
    SELECT m.id, m.tsv, m.confidence, m.updated_at
      FROM memory_items AS m
     WHERE m.owner_id = :owner
       AND m.status = 'approved'
       AND m.sensitivity = ANY(:sensitivities)
       AND (m.expires_at IS NULL OR m.expires_at > now())
       AND (cardinality(:types) = 0 OR m.type = ANY(:types))
)"""

_FTS = f"""
fts AS (
    SELECT b.id,
           row_number() OVER (ORDER BY ts_rank_cd(b.tsv, query.tsq) DESC, b.updated_at DESC) AS r
      FROM base AS b, query
     WHERE query.tsq IS NOT NULL AND b.tsv @@ query.tsq
     ORDER BY r
     LIMIT {POOL}
)"""

_VEC = f"""
vec AS (
    SELECT b.id,
           row_number() OVER (ORDER BY e.embedding <=> CAST(:qvec AS vector)) AS r,
           1 - (e.embedding <=> CAST(:qvec AS vector)) AS sim
      FROM base AS b
      JOIN memory_embeddings AS e ON e.memory_id = b.id AND e.model_id = :model
     WHERE 1 - (e.embedding <=> CAST(:qvec AS vector)) >= :min_sim
     ORDER BY r
     LIMIT {POOL}
)"""

_NO_VEC = """
vec AS (SELECT NULL::uuid AS id, NULL::bigint AS r, NULL::float8 AS sim WHERE false)"""

_SELECT = f"""
SELECT b.id,
       (coalesce(1.0 / ({RRF_K} + f.r), 0) + coalesce(1.0 / ({RRF_K} + v.r), 0))
         * (0.7 + 0.3 * b.confidence)
         * (0.8 + 0.2 * exp(-extract(epoch FROM now() - b.updated_at) / 86400.0 / 180.0))
         AS score,
       f.r AS fts_rank,
       v.r AS vec_rank,
       v.sim AS similarity
  FROM base AS b
  LEFT JOIN fts AS f ON f.id = b.id
  LEFT JOIN vec AS v ON v.id = b.id
 WHERE f.id IS NOT NULL OR v.id IS NOT NULL
 ORDER BY score DESC, b.updated_at DESC
 LIMIT :k"""


@dataclass(frozen=True, slots=True)
class Hit:
    id: uuid.UUID
    score: float
    fts_rank: int | None
    vec_rank: int | None
    similarity: float | None


def sanitize_query(query: str) -> str:
    # Backslashes would make quote_literal() emit E'' strings that to_tsquery rejects.
    return query.replace("\\", " ")[:500]


async def search(
    db: AsyncSession,
    *,
    owner_id: uuid.UUID,
    query: str,
    folded: str,
    sensitivities: list[str],
    types: list[str],
    k: int,
    query_vector: list[float] | None = None,
    model_id: str | None = None,
    min_similarity: float = 0.0,
) -> list[Hit]:
    use_vector = query_vector is not None and model_id is not None
    sql = (
        "WITH"
        + _TERMS
        + ","
        + _BASE
        + ","
        + _FTS
        + ","
        + (_VEC if use_vector else _NO_VEC)
        + _SELECT
    )
    params: dict[str, object] = {
        "q": sanitize_query(query),
        "folded": sanitize_query(folded),
        "owner": owner_id,
        "sensitivities": sensitivities,
        "types": types,
        "k": k,
    }
    statement = text(sql).bindparams(
        bindparam("sensitivities", type_=ARRAY(String)), bindparam("types", type_=ARRAY(String))
    )
    if use_vector and query_vector is not None:
        params |= {"qvec": to_pgvector(query_vector), "model": model_id, "min_sim": min_similarity}
    rows = await db.execute(statement, params)
    return [
        Hit(
            id=row.id,
            score=float(row.score),
            fts_rank=row.fts_rank,
            vec_rank=row.vec_rank,
            similarity=float(row.similarity) if row.similarity is not None else None,
        )
        for row in rows
    ]
