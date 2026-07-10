"""
LLM configuration, read entirely from environment variables.

Nothing here ever hardcodes a key. Set these in your deploy environment
(Railway/Render/Fly/systemd/.env — whatever you use), not in source:

    VERA_LLM_ENABLED=true            # default: false (safe out of the box)
    VERA_LLM_PROVIDER=groq           # openai | anthropic | gemini | deepseek | groq | openrouter | ollama
    VERA_LLM_API_KEY=...
    VERA_LLM_MODEL=...               # optional, provider has a sane default
    VERA_LLM_TIMEOUT_SECONDS=8       # hard cap — must stay well under the judge's 30s /tick timeout
    OLLAMA_URL=http://localhost:11434

If VERA_LLM_ENABLED is false/unset, or the key is missing, or any LLM call
fails/times out/produces an invalid response, the bot silently falls back to
the fully-deterministic template engine (engine/templates.py). The LLM is a
wording upgrade layered on top of a decision engine that works without it —
never a dependency the bot can go down on.
"""
from __future__ import annotations

import os
from dataclasses import dataclass


def _bool_env(name: str, default: bool) -> bool:
    val = os.environ.get(name)
    if val is None:
        return default
    return val.strip().lower() in ("1", "true", "yes", "on")


@dataclass(frozen=True)
class LLMConfig:
    enabled: bool
    provider: str
    api_key: str
    model: str
    timeout_seconds: float
    ollama_url: str

    @property
    def usable(self) -> bool:
        if not self.enabled:
            return False
        if self.provider == "ollama":
            return True
        return bool(self.api_key)


def load_llm_config() -> LLMConfig:
    return LLMConfig(
        enabled=_bool_env("VERA_LLM_ENABLED", False),
        provider=os.environ.get("VERA_LLM_PROVIDER", "groq").strip().lower(),
        api_key=os.environ.get("VERA_LLM_API_KEY", "").strip(),
        model=os.environ.get("VERA_LLM_MODEL", "").strip(),
        timeout_seconds=float(os.environ.get("VERA_LLM_TIMEOUT_SECONDS", "8")),
        ollama_url=os.environ.get("OLLAMA_URL", "http://localhost:11434").strip(),
    )
