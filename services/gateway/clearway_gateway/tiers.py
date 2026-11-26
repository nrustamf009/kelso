"""Data tiers and the rule that decides which model provider may see which tier.

Tier 0  public            any provider
Tier 1  internal          local, or a cloud provider the admin has approved
Tier 2  personal/safety   local providers only
Tier 3  restricted        local providers only
"""

from __future__ import annotations

import os
from enum import IntEnum

LOCAL_PROVIDERS = frozenset({"ollama", "llamafile", "llamacpp", "lmstudio", "extractive"})


class Tier(IntEnum):
    PUBLIC = 0
    INTERNAL = 1
    PERSONAL = 2
    RESTRICTED = 3


class TierViolation(PermissionError):
    """Raised when data of a tier would be sent to a provider that may not see it."""


def provider_of(model: str) -> str:
    """'anthropic:claude-x' -> 'anthropic'; 'extractive' -> 'extractive'."""
    return model.split(":", 1)[0].strip().lower()


def approved_cloud_providers() -> frozenset[str]:
    raw = os.getenv("CLEARWAY_TIER1_CLOUD", "")
    return frozenset(p.strip().lower() for p in raw.split(",") if p.strip())


def check_allowed(tier: Tier | int, model: str) -> None:
    tier = Tier(int(tier))
    provider = provider_of(model)
    if provider in LOCAL_PROVIDERS:
        return
    if tier == Tier.PUBLIC:
        return
    if tier == Tier.INTERNAL and provider in approved_cloud_providers():
        return
    raise TierViolation(
        f"Tier {int(tier)} ({tier.name.lower()}) data may not be sent to provider '{provider}'. "
        f"Allowed: local providers{', or approved cloud for tier 1' if tier == Tier.INTERNAL else ''}."
    )
