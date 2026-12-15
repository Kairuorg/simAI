# Phase 7 — cost report

Date: 2026-12-15. Prices: `backend/src/simai/llm/catalog.toml` (USD per million tokens,
estimates used for budgets; the provider's invoice is authoritative).

| Model | Input | Output | Cache read | Cache write |
|---|---|---|---|---|
| Claude Opus 5.5 (default) | 4.00 | 20.00 | 0.20 | 5.00 |
| Claude Sonnet 5.5 | 2.00 | 10.00 | 0.10 | 2.50 |
| Claude Haiku 5.5 | 0.50 | 2.50 | 0.05 | 0.625 |
| Local (Ollama: qwen3.5, bge-m3 embeddings) | 0 | 0 | 0 | 0 |

## Measured with real Claude (owner-approved sample, 0.080 USD)

On the throwaway `simai-manual` stack: three synthetic chat messages per model in one
conversation ("a short motivational sentence", "what time is it, and three to-dos for
tomorrow", "summarise my notes"), which used the `time_now`, `goals_list`,
`calendar_list_events` and `notes_list` tools. Token counts and costs only were read.

| | Opus 5.5 | Sonnet 5.5 |
|---|---|---|
| Model calls (3 messages) | 6 | 6 (+5 in a first batch of the same 3 messages) |
| Prompt per call (system, tools, history), from cache | 3,282–3,925 tokens | same |
| First call of the conversation (cache write 3,282 tokens) | 0.0180 USD | 0.0092 USD |
| Later calls (cache read) | 0.0037–0.0147 USD | 0.0010–0.0060 USD |
| Output per message | 78–830 tokens | 89–654 tokens |
| **Average per chat message** | **0.016 USD** | **0.005 USD** |
| Average latency per call | 2.6 s | 2.8 s |

Two things follow:

- **Prompt caching does most of the work.** The fixed part of the prompt (about 3,300
  tokens of system prompt and tool definitions) is written to the cache once and then
  read at a tenth of the price. The provider's cache lives 5 minutes, so a message after
  a pause pays the write again: a single question after a quiet hour costs about
  0.018 USD with Opus and 0.009 USD with Sonnet.
- **Messages that use tools cost two or three model calls** (decide, read the tool
  results, answer); output tokens dominate those.

The report's token columns include `cache_read_tokens` and `cache_write_tokens`
(added after this sample showed `input_tokens` alone is misleading: 2–4 tokens per call
with caching).

## Monthly estimates

Assumptions: chat messages are spread over the day (half of them pay a cache write);
one daily briefing (one call, about 3,000 input and 400 output tokens; estimated, not
measured with Claude in this sample); automations and follow-ups as stated; embeddings
are local (free). 30 days.

| Profile | Use per day | Opus 5.5 | Sonnet 5.5 | Haiku 5.5 (estimate) |
|---|---|---|---|---|
| Light | 10 messages + briefing | ~6 USD | ~2.5 USD | ~0.8 USD |
| Normal | 30 messages + briefing + 3 automation runs | ~17 USD | ~7 USD | ~2 USD |
| Heavy | 100 messages + briefing + 10 automation runs | ~57 USD* | ~24 USD | ~7 USD |

\* The default daily limit (`SIMAI_DAILY_COST_LIMIT_USD=2.00`) stops Opus at about 110
messages a day; heavy Opus use needs a higher limit (about 2 USD a day is 60 USD a
month).

How the numbers come about (Normal, Opus): 30 messages × 0.018 USD (mix of 0.016 and
0.020 with cache writes) ≈ 0.54 USD, briefing ≈ 0.02 USD, 3 automation runs ≈ 0.05 USD,
≈ 0.58 USD a day. Sonnet uses its measured 0.007 USD per message with cache writes
(half Opus's prices, and shorter answers in this sample); Haiku is Opus divided by the
price ratio of 8, not measured, and its answer quality was not evaluated.

## Where to see it

- Activity page: today, this month, the last 30 days as bars, by kind (chat,
  automations, briefing, follow-ups, memory) and a month-end projection; CSV download.
- API: `GET /api/activity/usage/report?from=YYYY-MM-DD&to=YYYY-MM-DD&group=day|model|kind`
  (`&format=csv`). Days are the owner's local days; at most 400 days (the ledger's
  retention).
