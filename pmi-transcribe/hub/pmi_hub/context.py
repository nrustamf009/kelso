"""Runtime context: settings, event config, DB, storage and lazily created engines (shared by CLI and server)."""

from __future__ import annotations

import threading
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from sqlalchemy.engine import Engine

from .config import EventConfig, load_event
from .db.engine import get_engine
from .hardware import Hardware, detect
from .llm.client import LlmClient, NoLlm, OllamaClient
from .pipeline.asr.base import AsrEngine
from .settings import Settings, get_settings
from .storage.base import StorageBackend


@dataclass
class Context:
    settings: Settings
    event: EventConfig
    db: Engine
    hw: Hardware
    _storage: StorageBackend | None = None
    _asr: AsrEngine | None = None
    _llm: LlmClient | None = None
    fake_diarization: bool = False
    _lock: threading.Lock = field(default_factory=threading.Lock)

    def workspace(self, session_id: int) -> Path:
        p = self.settings.data_dir / "sessions" / str(session_id)
        p.mkdir(parents=True, exist_ok=True)
        return p

    def storage(self) -> StorageBackend:
        with self._lock:
            if self._storage is None:
                from .storage.factory import create_storage

                self._storage = create_storage(self.settings)
            return self._storage

    def asr(self) -> AsrEngine:
        with self._lock:
            if self._asr is None:
                from .pipeline.asr.engines import create_engine

                s = self.settings
                self._asr = create_engine(s.asr_engine, s.asr_model, s.asr_compute_type, self.hw)
            return self._asr

    def llm(self) -> LlmClient:
        with self._lock:
            if self._llm is None:
                s = self.settings
                if s.llm_backend == "ollama":
                    self._llm = OllamaClient(s.ollama_url, s.ollama_model, s.ollama_num_ctx, s.llm_timeout_s)
                elif s.llm_backend == "fake":
                    from .llm.client import FakeLlm
                    from .llm.demo import extractive_demo

                    self._llm = FakeLlm(extractive_demo)
                else:
                    self._llm = NoLlm()
            return self._llm

    def set_llm(self, client: LlmClient) -> None:
        self._llm = client

    def reload_event(self) -> None:
        self.event = load_event(self.settings.config_dir)


_ctx: Context | None = None
_ctx_lock = threading.Lock()


def build_context(settings: Settings | None = None, **overrides: Any) -> Context:
    settings = settings or get_settings()
    settings.ensure_dirs()
    ctx = Context(settings=settings, event=load_event(settings.config_dir), db=get_engine(settings.db_path),
                  hw=detect(), fake_diarization=settings.asr_engine == "fake")
    for k, v in overrides.items():
        setattr(ctx, k, v)
    return ctx


def get_context() -> Context:
    global _ctx
    with _ctx_lock:
        if _ctx is None:
            _ctx = build_context()
        return _ctx


def set_context(ctx: Context | None) -> None:
    global _ctx
    with _ctx_lock:
        _ctx = ctx
