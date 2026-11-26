"""One door for every model call: tier check -> masking -> any-llm -> audit.

Model string format is any-llm's "provider:model", e.g.
  anthropic:claude-sonnet-4-5     ollama:llama3.1     llamafile:local
Set CLEARWAY_MODEL. "extractive" means no model at all (callers then use
their own extractive path), which is the safe default when nothing is set.
"""

from __future__ import annotations

import os
import time

from .audit import AuditLog
from .guard import mask_pii
from .tiers import Tier, check_allowed, provider_of


def configured_model() -> str:
    return os.getenv("CLEARWAY_MODEL", "extractive").strip() or "extractive"


class Gateway:
    def __init__(self, audit: AuditLog, model: str | None = None):
        self.audit = audit
        self.model = model or configured_model()

    @property
    def uses_model(self) -> bool:
        return provider_of(self.model) != "extractive"

    def complete(
        self,
        *,
        system: str,
        user: str,
        tier: Tier | int,
        actor: str,
        tool: str,
        sources: list[str] | None = None,
        max_tokens: int = 400,
    ) -> str:
        check_allowed(tier, self.model)  # raises TierViolation before anything leaves
        if not self.uses_model:
            raise RuntimeError("No model configured (CLEARWAY_MODEL=extractive). Use the extractive path.")
        if provider_of(self.model) not in {"ollama", "llamafile", "llamacpp", "lmstudio"}:
            user = mask_pii(user).text
        from any_llm import completion  # imported lazily so tests run without providers

        t0 = time.monotonic()
        try:
            resp = completion(
                model=self.model,
                messages=[{"role": "system", "content": system}, {"role": "user", "content": user}],
                max_tokens=max_tokens,
                temperature=0,
            )
            text = resp.choices[0].message.content or ""
            status = "ok"
        except Exception as e:  # recorded, then re-raised
            self.audit.record(tool=tool, status="model_error", actor=actor, tier=int(tier), model=self.model,
                              input_text=user, sources=sources, detail={"error": type(e).__name__})
            raise
        self.audit.record(tool=tool, status=status, actor=actor, tier=int(tier), model=self.model,
                          input_text=user, output_text=text, sources=sources,
                          detail={"latency_ms": int((time.monotonic() - t0) * 1000)})
        return text
