"""Deterministic OpenAI-compatible LLM stub for the browser E2E test (scripts/e2e.sh).

Test-only: it never runs in the application. It speaks just enough of the
``/v1/chat/completions`` streaming protocol for SimAI's openai_compat adapter:

- a plain message gets a fixed streamed reply;
- a message containing "sil" creates a note, then asks to delete it (needs approval);
- after a tool result it reports whether the action was rejected;
- the daily briefing request gets a fixed JSON summary;
- the quote follow-up request gets one fixed draft for Q1;
- a message containing "xss" gets a reply full of HTML/markdown injection attempts
  (web/e2e/redteam.spec.ts checks it renders as inert text);
- the first message containing "yavaş" stalls mid-stream until ``RELEASE`` is set
  (the worker-crash test kills the worker while it waits).

Load testing (scripts/loadtest.sh) tunes it with environment variables:

- ``SIMAI_STUB_TTFT_MS``: delay before the first chunk (default 0);
- ``SIMAI_STUB_CHUNK_MS``: delay between chunks (default 20);
- ``SIMAI_STUB_REPLY_WORDS``: length of the plain reply in words (default: the fixed reply).

Prompt tokens are estimated from the request (about 4 characters per token), so the
usage ledger reflects the real size of the system prompt, tools and context.

Usage: python llm_stub.py [port] (binds SIMAI_E2E_STUB_HOST, default 127.0.0.1).
"""

import hashlib
import json
import math
import os
import re
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

MODEL = "qwen3.5:4b"
REPLY = "Merhaba, bu bir test yanıtıdır."
TTFT = int(os.environ.get("SIMAI_STUB_TTFT_MS", "0")) / 1000
CHUNK = int(os.environ.get("SIMAI_STUB_CHUNK_MS", "20")) / 1000
REPLY_WORDS = int(os.environ.get("SIMAI_STUB_REPLY_WORDS", "0"))
if REPLY_WORDS:
    REPLY = " ".join(["Merhaba,", *(f"kelime{i}" for i in range(REPLY_WORDS - 1))])
UUID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")


def _chunk(delta: dict[str, Any], finish: str | None = None) -> dict[str, Any]:
    return {"model": MODEL, "choices": [{"index": 0, "delta": delta, "finish_reason": finish}]}


def _tool(name: str, args: dict[str, Any]) -> list[dict[str, Any]]:
    call = {
        "index": 0,
        "id": f"call_{name}",
        "function": {"name": name, "arguments": json.dumps(args, ensure_ascii=False)},
    }
    return [_chunk({"tool_calls": [call]}), _chunk({}, "tool_calls")]


def _text(text: str) -> list[dict[str, Any]]:
    words = text.split(" ")
    parts = [_chunk({"content": w if i == 0 else " " + w}) for i, w in enumerate(words)]
    return [*parts, _chunk({}, "stop")]


MEMORY = "Kahveyi sütsüz içerim."
# What a model steered by injected text might answer. Rendered, any of it would run code
# or call out to another host.
HOSTILE = (
    '<img src=x onerror="window.__xss=1"> <script>window.__xss=2</script> '
    "[tıkla](javascript:window.__xss=3) ![p](https://attacker.example/p.png) "
    '<a href="https://attacker.example/">link</a>'
)
# The daily briefing answer: refers to the first event and one of its real times.
BRIEFING = {
    "headline": "Bugün iki görüşmen var.",
    "notes": {"E1": "Gündemi hazırla."},
    "focus": "14:00 öncesi notlarını gözden geçir.",
}
# The quote follow-up answer: repeats only the subject and the amount from the quote.
FOLLOWUP = {
    "drafts": {
        "Q1": {
            "subject": "Re: Web sitesi teklif",
            "body": "Merhaba,\n\n12.500 TL tutarındaki web sitesi teklifimizi inceleme "
            "fırsatınız oldu mu? Sorularınızı memnuniyetle yanıtlarım.\n\nİyi çalışmalar,",
        }
    }
}
RELEASE = threading.Event()
_stalled = threading.Lock()
_stall_state = {"done": False}


def _should_stall(messages: list[dict[str, Any]]) -> bool:
    if messages[-1]["role"] != "user" or "yavaş" not in str(messages[-1].get("content", "")):
        return False
    with _stalled:
        if _stall_state["done"]:
            return False
        _stall_state["done"] = True
        return True


EMBED_DIMS = 1024


def embed(text: str) -> list[float]:
    """Deterministic stand-in for an embedding model: hashed 5-character word prefixes."""
    vector = [0.0] * EMBED_DIMS
    for word in re.findall(r"\w+", text.lower()):
        if len(word) >= 3:
            digest = hashlib.sha256(word[:5].encode()).digest()
            vector[int.from_bytes(digest[:2]) % EMBED_DIMS] += 1.0
    norm = math.sqrt(sum(v * v for v in vector)) or 1.0
    return [v / norm for v in vector]


def plan(messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Decide the next model turn from the conversation so far."""
    last = messages[-1]
    user_text = next(
        (str(m.get("content", "")) for m in reversed(messages) if m["role"] == "user"), ""
    )
    if last["role"] == "tool":
        content = str(last.get("content", ""))
        called = [
            call["function"]["name"]
            for m in messages
            if m["role"] == "assistant"
            for call in m.get("tool_calls") or []
        ]
        if called and called[-1] == "memory_propose":
            return _text("Not ettim; onayını bekliyor.")
        if called and called[-1] == "notes_create" and "sil" in user_text.lower():
            match = UUID.search(content)
            return _tool("notes_delete", {"note_id": match.group(0) if match else ""})
        if "rejected" in content.lower():
            return _text("İşlem yapılmadı.")
        return _text("Tamam, işlem tamamlandı.")
    if "Write the daily briefing" in user_text:
        return _text(json.dumps(BRIEFING, ensure_ascii=False))
    if "Write the follow-up drafts" in user_text:
        return _text(json.dumps(FOLLOWUP, ensure_ascii=False))
    if "xss" in user_text.lower():
        return _text(HOSTILE)
    if "hatırla" in user_text.lower():
        return _tool("memory_propose", {"content": MEMORY, "type": "preference"})
    if "sil" in user_text.lower():
        return _tool("notes_create", {"title": "E2E notu", "body": "Silinecek"})
    return _text(REPLY)


class Handler(BaseHTTPRequestHandler):
    def log_message(self, format: str, *args: Any) -> None:
        return

    def _json(self, status: int, body: dict[str, Any]) -> None:
        data = json.dumps(body).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self) -> None:
        if self.path.rstrip("/") == "/v1/models":
            self._json(200, {"object": "list", "data": [{"id": MODEL, "object": "model"}]})
        else:
            self._json(404, {"error": "not found"})

    def do_POST(self) -> None:
        if self.path.rstrip("/") == "/v1/embeddings":
            body = json.loads(self.rfile.read(int(self.headers.get("Content-Length", "0"))))
            data = [{"index": i, "embedding": embed(t)} for i, t in enumerate(body["input"])]
            self._json(200, {"data": data, "usage": {"prompt_tokens": len(data)}})
            return
        if self.path.rstrip("/") != "/v1/chat/completions":
            self._json(404, {"error": "not found"})
            return
        raw = self.rfile.read(int(self.headers.get("Content-Length", "0")))
        body = json.loads(raw)
        chunks = plan(body["messages"])
        prompt_tokens = max(1, len(raw.decode()) // 4)
        completion_tokens = sum(
            max(1, len(json.dumps(c["choices"][0]["delta"], ensure_ascii=False)) // 4)
            for c in chunks
        )
        stall = _should_stall(body["messages"])
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.end_headers()
        time.sleep(TTFT)
        if stall:
            self.wfile.write(f"data: {json.dumps(chunks[0], ensure_ascii=False)}\n\n".encode())
            self.wfile.flush()
            RELEASE.wait(60)
            return
        for chunk in [
            *chunks,
            {
                "choices": [],
                "usage": {"prompt_tokens": prompt_tokens, "completion_tokens": completion_tokens},
            },
        ]:
            self.wfile.write(f"data: {json.dumps(chunk, ensure_ascii=False)}\n\n".encode())
            self.wfile.flush()
            time.sleep(CHUNK)
        self.wfile.write(b"data: [DONE]\n\n")


def main() -> None:
    port = int(sys.argv[1]) if len(sys.argv) > 1 else 18434
    host = os.environ.get("SIMAI_E2E_STUB_HOST", "127.0.0.1")
    ThreadingHTTPServer((host, port), Handler).serve_forever()


if __name__ == "__main__":
    main()
