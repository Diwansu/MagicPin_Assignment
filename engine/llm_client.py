"""
Thin LLM provider clients — same shape/endpoints as judge_simulator.py's
providers, so behavior under the actual judge harness is predictable.
Stdlib-only (urllib), no extra dependency for the base case.

Every complete() call takes an explicit timeout and raises on failure —
callers (engine/nlg.py) are responsible for catching and falling back to
the deterministic template. This module never decides what happens on
failure; it just fails loudly and fast.
"""
from __future__ import annotations

import json
from abc import ABC, abstractmethod
from urllib import request as urlrequest

from .config import LLMConfig


class LLMProvider(ABC):
    @abstractmethod
    def complete(self, prompt: str, system: str, timeout: float, temperature: float = 0.0) -> str:
        ...

    @abstractmethod
    def name(self) -> str:
        ...


def _post_json(url: str, payload: dict, headers: dict, timeout: float) -> dict:
    headers = dict(headers)
    if "User-Agent" not in headers:
        headers["User-Agent"] = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
    req = urlrequest.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers=headers,
        method="POST",
    )
    with urlrequest.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


class OpenAIProvider(LLMProvider):
    def __init__(self, api_key: str, model: str = ""):
        self.api_key = api_key
        self.model = model or "gpt-4o-mini"

    def name(self) -> str:
        return f"OpenAI ({self.model})"

    def complete(self, prompt: str, system: str, timeout: float, temperature: float = 0.0) -> str:
        messages = [{"role": "system", "content": system}, {"role": "user", "content": prompt}]
        data = _post_json(
            "https://api.openai.com/v1/chat/completions",
            {"model": self.model, "messages": messages, "temperature": temperature, "max_tokens": 500},
            {"Authorization": f"Bearer {self.api_key}", "Content-Type": "application/json"},
            timeout,
        )
        return data["choices"][0]["message"]["content"]


class AnthropicProvider(LLMProvider):
    def __init__(self, api_key: str, model: str = ""):
        self.api_key = api_key
        self.model = model or "claude-3-5-haiku-20241022"

    def name(self) -> str:
        return f"Anthropic ({self.model})"

    def complete(self, prompt: str, system: str, timeout: float, temperature: float = 0.0) -> str:
        data = _post_json(
            "https://api.anthropic.com/v1/messages",
            {
                "model": self.model,
                "max_tokens": 500,
                "temperature": temperature,
                "system": system,
                "messages": [{"role": "user", "content": prompt}],
            },
            {"x-api-key": self.api_key, "Content-Type": "application/json", "anthropic-version": "2023-06-01"},
            timeout,
        )
        return data["content"][0]["text"]


class GeminiProvider(LLMProvider):
    def __init__(self, api_key: str, model: str = ""):
        self.api_key = api_key
        self.model = model or "gemini-1.5-flash"

    def name(self) -> str:
        return f"Gemini ({self.model})"

    def complete(self, prompt: str, system: str, timeout: float, temperature: float = 0.0) -> str:
        full_prompt = f"{system}\n\n{prompt}"
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{self.model}:generateContent?key={self.api_key}"
        data = _post_json(
            url,
            {"contents": [{"parts": [{"text": full_prompt}]}],
             "generationConfig": {"temperature": temperature, "maxOutputTokens": 500}},
            {"Content-Type": "application/json"},
            timeout,
        )
        return data["candidates"][0]["content"]["parts"][0]["text"]


class DeepSeekProvider(LLMProvider):
    def __init__(self, api_key: str, model: str = ""):
        self.api_key = api_key
        self.model = model or "deepseek-chat"

    def name(self) -> str:
        return f"DeepSeek ({self.model})"

    def complete(self, prompt: str, system: str, timeout: float, temperature: float = 0.0) -> str:
        messages = [{"role": "system", "content": system}, {"role": "user", "content": prompt}]
        data = _post_json(
            "https://api.deepseek.com/v1/chat/completions",
            {"model": self.model, "messages": messages, "temperature": temperature, "max_tokens": 500},
            {"Authorization": f"Bearer {self.api_key}", "Content-Type": "application/json"},
            timeout,
        )
        return data["choices"][0]["message"]["content"]


class GroqProvider(LLMProvider):
    def __init__(self, api_key: str, model: str = ""):
        self.api_key = api_key
        # Groq's model lineup changes often — check https://console.groq.com/docs/models
        # before relying on this default; override with VERA_LLM_MODEL.
        self.model = model or "llama-3.3-70b-versatile"

    def name(self) -> str:
        return f"Groq ({self.model})"

    def complete(self, prompt: str, system: str, timeout: float, temperature: float = 0.0) -> str:
        messages = [{"role": "system", "content": system}, {"role": "user", "content": prompt}]
        data = _post_json(
            "https://api.groq.com/openai/v1/chat/completions",
            {"model": self.model, "messages": messages, "temperature": temperature, "max_tokens": 500},
            {"Authorization": f"Bearer {self.api_key}", "Content-Type": "application/json"},
            timeout,
        )
        return data["choices"][0]["message"]["content"]


class OpenRouterProvider(LLMProvider):
    def __init__(self, api_key: str, model: str = ""):
        self.api_key = api_key
        self.model = model or "anthropic/claude-3-haiku"

    def name(self) -> str:
        return f"OpenRouter ({self.model})"

    def complete(self, prompt: str, system: str, timeout: float, temperature: float = 0.0) -> str:
        messages = [{"role": "system", "content": system}, {"role": "user", "content": prompt}]
        data = _post_json(
            "https://openrouter.ai/api/v1/chat/completions",
            {"model": self.model, "messages": messages, "temperature": temperature, "max_tokens": 500},
            {"Authorization": f"Bearer {self.api_key}", "Content-Type": "application/json",
             "HTTP-Referer": "https://magicpin.com"},
            timeout,
        )
        return data["choices"][0]["message"]["content"]


class OllamaProvider(LLMProvider):
    def __init__(self, model: str = "", api_url: str = "http://localhost:11434"):
        self.model = model or "llama3"
        self.api_url = api_url

    def name(self) -> str:
        return f"Ollama ({self.model})"

    def complete(self, prompt: str, system: str, timeout: float, temperature: float = 0.0) -> str:
        full_prompt = f"{system}\n\n{prompt}"
        data = _post_json(
            f"{self.api_url}/api/generate",
            {"model": self.model, "prompt": full_prompt, "stream": False,
             "options": {"temperature": temperature}},
            {"Content-Type": "application/json"},
            timeout,
        )
        return data["response"]


def build_provider(cfg: LLMConfig) -> LLMProvider:
    if cfg.provider == "openai":
        return OpenAIProvider(cfg.api_key, cfg.model)
    if cfg.provider == "anthropic":
        return AnthropicProvider(cfg.api_key, cfg.model)
    if cfg.provider == "gemini":
        return GeminiProvider(cfg.api_key, cfg.model)
    if cfg.provider == "deepseek":
        return DeepSeekProvider(cfg.api_key, cfg.model)
    if cfg.provider == "groq":
        return GroqProvider(cfg.api_key, cfg.model)
    if cfg.provider == "openrouter":
        return OpenRouterProvider(cfg.api_key, cfg.model)
    if cfg.provider == "ollama":
        return OllamaProvider(cfg.model, cfg.ollama_url)
    raise ValueError(f"Unknown VERA_LLM_PROVIDER: {cfg.provider!r}")
