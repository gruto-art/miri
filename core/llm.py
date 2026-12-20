"""Shared LLM client (OpenRouter / OpenAI) and small helpers."""

from __future__ import annotations

import json
import os
import re
import threading
from typing import Any

from openai import OpenAI

from config import settings

_client: OpenAI | None = None
_client_key: str = ""


GOOGLE_BASE = "https://generativelanguage.googleapis.com/v1beta/openai/"
GOOGLE_DEFAULT = os.getenv("MIRI_GOOGLE_MODEL", "gemini-3.8-flash")


def provider() -> str:
    """openrouter when its key is set; the Google key is reserved for transcription and the decision router.
    MIRI_PROVIDER=google|openrouter|openai forces one."""
    forced = os.getenv("MIRI_PROVIDER", "").lower()
    if forced in ("google", "openrouter", "openai"):
        return forced
    if settings.openrouter_api_key:
        return "openrouter"
    return "google" if os.getenv("GEMINI_API_KEY") else "openai"


def google_model(model: str) -> str:
    """Map an OpenRouter-style name onto Google's: google/gemini-3.8-flash → gemini-3.8-flash; non-Gemini → default."""
    m = (model or "").removeprefix("google/")
    return m if m.startswith(("gemini", "gemma")) else GOOGLE_DEFAULT


class _GoogleCompletions:
    def __init__(self, inner: Any) -> None:
        self._inner = inner

    def create(self, **kw: Any) -> Any:
        kw["model"] = google_model(kw.get("model", ""))
        if kw["model"].startswith("gemini-3") and "reasoning_effort" not in kw:
            kw["reasoning_effort"] = "low"  # keeps a tool step ~1-2 s instead of long thinking
        extra = kw.pop("extra_body", None) or {}
        eff = (extra.get("reasoning") or {}).get("effort")
        if eff and kw["model"].startswith("gemini-3"):
            kw["reasoning_effort"] = "low" if eff == "none" else eff  # Google's OpenAI endpoint takes reasoning_effort
        return self._inner.create(**kw)


class _GoogleClient:
    """OpenAI-compatible client pointed at Google, translating model names on the way."""

    def __init__(self, key: str) -> None:
        raw = OpenAI(api_key=key, base_url=GOOGLE_BASE, timeout=90.0, max_retries=2)
        self.chat = type("Chat", (), {})()
        self.chat.completions = _GoogleCompletions(raw.chat.completions)
        self.models = raw.models
        self.raw = raw


class _OpenRouterCompletions:
    """Short thinking (fast tool steps) and no providers that keep or train on prompts."""

    def __init__(self, inner: Any) -> None:
        self._inner = inner

    def create(self, **kw: Any) -> Any:
        extra = dict(kw.pop("extra_body", None) or {})
        extra.setdefault("reasoning", {"effort": os.getenv("MIRI_REASONING", "low")})
        extra.setdefault("provider", {"data_collection": "deny"})
        kw["extra_body"] = extra
        return self._inner.create(**kw)


class _OpenRouterClient:
    def __init__(self, raw: Any) -> None:
        self.chat = type("Chat", (), {})()
        self.chat.completions = _OpenRouterCompletions(raw.chat.completions)
        self.models = raw.models


def client() -> Any:
    global _client, _client_key
    if provider() == "google":
        key = os.getenv("GEMINI_API_KEY", "")
        if _client is None or _client_key != "google:" + key:
            _client, _client_key = _GoogleClient(key), "google:" + key
        return _client
    if not settings.api_key:
        raise RuntimeError("חסר מפתח API (GEMINI_API_KEY, OPENROUTER_API_KEY או OPENAI_API_KEY). הגדר אותו ב-~/.env.")
    if _client is None or _client_key != settings.api_key:
        kwargs: dict[str, Any] = {"api_key": settings.api_key, "timeout": 90.0, "max_retries": 2}
        if settings.api_base_url:
            kwargs["base_url"] = settings.api_base_url
            kwargs["default_headers"] = {"HTTP-Referer": f"http://127.0.0.1:{settings.port}", "X-Title": "Miri"}
        raw = OpenAI(**kwargs)
        _client = _OpenRouterClient(raw) if settings.api_base_url else raw
        _client_key = settings.api_key
    return _client


def warm() -> None:
    """Open the connection to the model server while he's still talking (a cold TLS connect costs ~0.35 s)."""
    def _go() -> None:
        try:
            c = client()
            raw = getattr(c, "raw", c)
            http = getattr(raw, "_client", None)
            if http is not None and settings.api_base_url:
                http.get(settings.api_base_url.rstrip("/") + "/key", headers={"Authorization": f"Bearer {settings.api_key}"}, timeout=5)
        except Exception:
            pass

    threading.Thread(target=_go, daemon=True, name="llm-warm").start()


def extract_json(raw: str) -> dict[str, Any]:
    text = (raw or "").strip()
    fence = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", text, re.DOTALL)
    if fence:
        text = fence.group(1)
    else:
        start, end = text.find("{"), text.rfind("}")
        if start != -1 and end > start:
            text = text[start : end + 1]
    return json.loads(text)


def json_call(model: str, system: str, user: Any, schema: dict[str, Any], name: str, max_tokens: int = 400) -> dict[str, Any]:
    """Structured-output call with a plain-JSON fallback for models without json_schema support."""
    messages = [{"role": "system", "content": system}, {"role": "user", "content": user}]
    c = client()
    try:
        resp = c.chat.completions.create(
            model=model,
            messages=messages,
            response_format={"type": "json_schema", "json_schema": {"name": name, "strict": False, "schema": schema}},
            temperature=0.0,
            max_tokens=max_tokens,
        )
    except Exception:
        resp = c.chat.completions.create(model=model, messages=messages, temperature=0.0, max_tokens=max_tokens)
    return extract_json(resp.choices[0].message.content or "{}")
