"""LLM clients. Default: local Ollama with structured (JSON-schema) output. No tools are ever passed."""

from __future__ import annotations

import json
import logging
import time
from collections.abc import Callable
from typing import Any

import httpx

log = logging.getLogger(__name__)


class LlmError(RuntimeError):
    pass


class LlmClient:
    name = "base"
    model = ""

    def chat_json(self, system: str, user: str, schema: dict[str, Any]) -> str:
        """Return the raw JSON string produced by the model."""
        raise NotImplementedError


class OllamaClient(LlmClient):
    name = "ollama"

    def __init__(self, url: str, model: str, num_ctx: int = 32768, timeout_s: int = 900):
        self.url = url.rstrip("/")
        self.model = model
        self.num_ctx = num_ctx
        self.timeout_s = timeout_s

    def _post(self, body: dict[str, Any]) -> httpx.Response:
        return httpx.post(f"{self.url}/api/chat", json=body, timeout=self.timeout_s)

    def chat_json(self, system: str, user: str, schema: dict[str, Any]) -> str:
        body: dict[str, Any] = {
            "model": self.model,
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
            "format": schema,
            "stream": False,
            "think": False,
            "options": {"num_ctx": self.num_ctx, "temperature": 0.2},
        }
        t0 = time.monotonic()
        try:
            r = self._post(body)
            if r.status_code == 400 and "think" in r.text.lower():
                body.pop("think")  # model without a thinking mode
                r = self._post(body)
        except httpx.HTTPError as e:
            raise LlmError(f"Ollama not reachable at {self.url}: {e}. Is `ollama serve` running?") from e
        if r.status_code == 404:
            raise LlmError(f"Model {self.model!r} not found. Run: ollama pull {self.model}")
        if r.status_code >= 400:
            raise LlmError(f"Ollama error {r.status_code}: {r.text[:300]}")
        log.info("llm call model=%s seconds=%.1f", self.model, time.monotonic() - t0)  # no content in logs
        return r.json().get("message", {}).get("content", "")


class FakeLlm(LlmClient):
    """Tests: a function receives (user_prompt, schema) and returns a dict or a raw string."""

    name = "fake"
    model = "fake"

    def __init__(self, fn: Callable[[str, dict[str, Any]], Any]):
        self.fn = fn
        self.calls: list[str] = []

    def chat_json(self, system: str, user: str, schema: dict[str, Any]) -> str:
        self.calls.append(user)
        out = self.fn(user, schema)
        return out if isinstance(out, str) else json.dumps(out)


class NoLlm(LlmClient):
    name = "none"

    def chat_json(self, system: str, user: str, schema: dict[str, Any]) -> str:
        raise LlmError("LLM disabled (LLM_BACKEND=none)")
