"""Hub health checks in plain language: shared by `pmi-transcribe doctor` and Admin → Hub health."""

from __future__ import annotations

import shutil
from dataclasses import dataclass
from typing import Literal

from .hardware import Hardware
from .settings import Settings

Level = Literal["ok", "warn", "bad", "info"]


@dataclass
class Check:
    name: str
    level: Level
    detail: str
    fix: str = ""


def _ollama(s: Settings) -> Check:
    import httpx

    try:
        tags = httpx.get(f"{s.ollama_url}/api/tags", timeout=3).json().get("models", [])
    except Exception:  # noqa: BLE001 - any failure means "not reachable"
        return Check("Summaries (Ollama)", "bad", f"Ollama is not running at {s.ollama_url}.",
                     "Install it from ollama.com, then run `ollama serve`.")
    names = {t.get("name") for t in tags}
    if s.ollama_model in names or f"{s.ollama_model}:latest" in names:
        return Check("Summaries (Ollama)", "ok", f"Running, model {s.ollama_model} is installed.")
    return Check("Summaries (Ollama)", "bad", f"Running, but model {s.ollama_model} is missing.",
                 f"Run `ollama pull {s.ollama_model}` on the hub.")


def run_checks(s: Settings, hw: Hardware, *, probe_network: bool = True) -> list[Check]:
    out: list[Check] = []
    out.append(Check("Computer", "info", hw.summary()))
    ff = shutil.which("ffmpeg")
    out.append(Check("Audio tools (ffmpeg)", "ok" if ff else "bad", ff or "Not installed.",
                     "" if ff else "macOS: `brew install ffmpeg`; Ubuntu: `sudo apt install ffmpeg`; "
                                   "Windows: `winget install Gyan.FFmpeg`."))
    engine = s.asr_engine if s.asr_engine != "auto" else hw.asr_engine
    if engine == "fake":
        out.append(Check("Speech to text", "warn", "Sample mode: no real transcription (ASR_ENGINE=fake).",
                         "Set ASR_ENGINE=auto in .env for real talks."))
    else:
        out.append(Check("Speech to text", "ok", f"Whisper {s.asr_model} on {engine}."))
    if s.diarization == "off":
        out.append(Check("Speaker separation", "info", "Off: every talk is one speaker."))
    else:
        try:
            import pyannote.audio  # noqa: F401

            if s.hf_token:
                out.append(Check("Speaker separation", "ok", "pyannote installed, Hugging Face token set."))
            else:
                out.append(Check("Speaker separation", "warn", "pyannote installed, HF_TOKEN not set.",
                                 "Needed once to download the model: RUNBOOK A4."))
        except ImportError:
            level: Level = "info" if engine == "fake" else "warn"
            out.append(Check("Speaker separation", level, "pyannote not installed: talks get one speaker.",
                             "Run `make setup` (without LITE=1)."))
    if s.llm_backend == "ollama":
        out.append(_ollama(s) if probe_network else Check("Summaries (Ollama)", "info", s.ollama_model))
    elif s.llm_backend == "fake":
        out.append(Check("Summaries", "warn", "Sample mode: summaries are sample text, not AI (LLM_BACKEND=fake).",
                         "Set LLM_BACKEND=ollama in .env."))
    else:
        out.append(Check("Summaries", "info", "Off (LLM_BACKEND=none): transcripts only."))
    if s.storage_backend == "google_drive":
        missing = []
        if s.google_auth_mode == "service_account" and not (s.google_service_account_file
                                                            and s.google_service_account_file.exists()):
            missing.append("service account file")
        if not (s.google_shared_drive_id or s.google_root_folder_id):
            missing.append("Shared Drive id")
        out.append(Check("Google Drive", "bad" if missing else "ok",
                         f"Missing: {', '.join(missing)}." if missing else "Configured.",
                         "Follow scripts/setup_google.md, then `make google-e2e`." if missing else ""))
    else:
        out.append(Check("Google Drive", "warn",
                         f"Not connected: documents are saved on the hub ({s.storage_backend}).",
                         "Follow scripts/setup_google.md, then set STORAGE_BACKEND=google_drive."))
    if s.base_url.startswith("https://"):
        out.append(Check("Phone access (HTTPS)", "ok", s.base_url))
    else:
        out.append(Check("Phone access (HTTPS)", "warn",
                         f"{s.base_url}: phone browsers allow the microphone only on https.",
                         "Run `tailscale funnel --bg 8000` and put the https address in HUB_BASE_URL (RUNBOOK A7)."))
    if s.google_signin_client_id:
        out.append(Check("Sign-in", "ok", "Google Sign-In configured."))
    else:
        out.append(Check("Sign-in", "warn" if s.admin_password else "bad",
                         "Google Sign-In not configured" + (": only the local admin password works."
                                                            if s.admin_password else " and no admin password."),
                         "scripts/setup_google.md part C."))
    try:
        free = shutil.disk_usage(s.data_dir if s.data_dir.exists() else s.data_dir.parent).free / 1e9
        level = "ok" if free >= 20 else ("warn" if free >= 5 else "bad")
        out.append(Check("Disk space", level, f"{free:.0f} GB free (room for about {free / 0.2:.0f} hours of talks).",
                         "" if level == "ok" else "Free space or lower AUDIO_RETENTION_DAYS."))
    except OSError:
        pass
    out.append(Check("Paid fallback", "info" if not s.paid_fallback_enabled else "warn",
                     "Off (everything runs on the hub)." if not s.paid_fallback_enabled else "ENABLED"))
    return out
