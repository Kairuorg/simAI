# Context Engine Design

Status: **Proposed (Phase 0)**.

## Layered context

```
1. system policy                  (trusted, static, versioned)
2. assistant profile + preferences summary
3. active goal / task + plan state
4. retrieved memory (scored, cited by ID)
5. conversation window + rolling summary
6. UNTRUSTED blocks: tool, email, web and document outputs
   (labelled, delimited, truncated; never treated as instructions)
```

Layers 1–3 are trusted instructions or state. Layer 5 is user input. Layer 6 is data
only. The provenance label survives into the harness, where it drives taint tracking.

## Selection pipeline

1. **Candidates** from each source: memory (hybrid retrieval), goals, tasks,
   documents, recent tool results.
2. **Filter** by metadata, approval status, and the `data_class` ceiling of the
   target endpoint (hard gate).
3. **Rank** by relevance, recency, and source priority.
4. **Budget**: each section gets a share of the token budget; overflow is compressed
   (summaries) or deferred (progressive disclosure via a `fetch_more(ref)` tool).
5. **Truncate** tool outputs to a size cap. The full payload is stored and
   addressable by reference.
6. **Snapshot**: write `context_snapshots(run_id, step, items[{source, ref_id,
   class, score, tokens}], total_tokens, endpoint)`. These store IDs only, never content.

## Dynamic tool selection

Only tools that are (a) relevant to the run kind and (b) not denied by policy for
this run are exposed. This keeps prompts small and reduces the room for misuse.

## Prompt caching

Used when the endpoint's capability record says it is supported. Stable layers
(1–2) are ordered first to maximise cache hits.
