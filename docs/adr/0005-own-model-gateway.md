# ADR-0005: Own model gateway; no LiteLLM in process

Status: Accepted (2026-12-14)

## Context
LiteLLM was proposed. In 2026 its PyPI package was compromised: on 2026-03-24,
versions 1.82.7 and 1.82.8 shipped a credential stealer, with 1.82.8 using a `.pth`
file that runs at every Python start. A second malicious release (1.107.0, October
2026) was reported by one source and has not been independently verified here. A
gateway runs in the same process as all provider keys and OAuth tokens, and LiteLLM
has a large dependency surface. We also need our own capability registry anyway,
because SimAI must not pretend a model supports a feature it does not.

## Decision
`simai.llm` defines `ChatModel` and `Embedder` protocols with thin adapters:
1. **Anthropic** (official SDK or httpx)
2. **OpenAI-compatible** (covers OpenAI, Ollama, vLLM, LM Studio, OpenRouter, and an optional external LiteLLM Proxy)
3. **Gemini** in a later phase

Capabilities (streaming, tools, structured output, embeddings, caching, context
window), prices (with source and date), timeouts, retries, fallbacks and health
checks come from a YAML capability registry, which can be overridden in the DB.
Usage records keep estimated cost separate from provider-reported cost.

Users who want LiteLLM can run LiteLLM Proxy as a separate container and register
it as an OpenAI-compatible endpoint. It then never shares a process with SimAI's
secrets.

## Consequences
+ Small, auditable surface; explicit capability handling.
− We maintain the adapters ourselves (streaming and tool-call format differences).
  This is mitigated by contract tests per adapter.
