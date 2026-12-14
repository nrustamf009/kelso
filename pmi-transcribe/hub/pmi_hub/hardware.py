"""Detect the hub's hardware and pick sensible defaults for ASR and the local LLM."""

from __future__ import annotations

import os
import platform
import shutil
import subprocess
from dataclasses import dataclass


@dataclass(frozen=True)
class Hardware:
    kind: str  # "apple_silicon" | "cuda" | "cpu"
    ram_gb: float
    cpu_count: int
    gpu_name: str = ""

    @property
    def asr_engine(self) -> str:
        return "mlx" if self.kind == "apple_silicon" else "faster"

    @property
    def asr_device(self) -> str:
        return "cuda" if self.kind == "cuda" else "cpu"

    @property
    def asr_compute_type(self) -> str:
        return "float16" if self.kind == "cuda" else "int8"

    @property
    def torch_device(self) -> str:
        return {"apple_silicon": "mps", "cuda": "cuda"}.get(self.kind, "cpu")

    def recommended_llm(self) -> str:
        """Ollama model tag that fits next to Whisper in memory. Verify tags with `ollama list`."""
        if self.ram_gb >= 48:
            return "qwen3:30b"  # MoE, fast on Apple Silicon
        if self.ram_gb >= 24:
            return "qwen3:14b"
        if self.ram_gb >= 14:
            return "qwen3:8b"
        return "qwen3:4b"

    def summary(self) -> str:
        speed = {
            "apple_silicon": "fast (Metal / Neural Engine via mlx-whisper)",
            "cuda": "fast (CUDA via faster-whisper)",
            "cpu": "slow (CPU int8): plan to process overnight",
        }[self.kind]
        gpu = f", GPU {self.gpu_name}" if self.gpu_name else ""
        return (
            f"{self.kind}, {self.ram_gb:.0f} GB RAM, {self.cpu_count} CPUs{gpu}. ASR speed: {speed}. "
            f"Suggested Ollama model: {self.recommended_llm()}"
        )


def _ram_gb() -> float:
    try:
        return os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES") / 1024**3
    except (ValueError, OSError, AttributeError):
        return 0.0


def _nvidia_gpu() -> str:
    if not shutil.which("nvidia-smi"):
        return ""
    try:
        out = subprocess.run(
            ["nvidia-smi", "--query-gpu=name", "--format=csv,noheader"],
            capture_output=True, text=True, timeout=10, check=False,
        )
        return out.stdout.strip().splitlines()[0] if out.returncode == 0 and out.stdout.strip() else ""
    except (OSError, subprocess.SubprocessError):
        return ""


def detect() -> Hardware:
    ram = _ram_gb()
    cpus = os.cpu_count() or 1
    if platform.system() == "Darwin" and platform.machine() == "arm64":
        return Hardware("apple_silicon", ram, cpus, "Apple GPU")
    gpu = _nvidia_gpu()
    if gpu:
        return Hardware("cuda", ram, cpus, gpu)
    return Hardware("cpu", ram, cpus)
