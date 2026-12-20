"""Miri settings server — a local, token-protected settings page. Miri herself is used by voice (miri_app.py)."""

from __future__ import annotations

import asyncio
import importlib
import logging
import secrets
import subprocess
import threading
from typing import Any, Callable

import uvicorn
from starlette.applications import Starlette
from starlette.middleware import Middleware
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import HTMLResponse, JSONResponse, Response
from starlette.routing import Route

from config import BASE_DIR, settings
from core import settings_store
from core.agent import MiriAgent

# Per-launch secret: only the page this server serves knows it, so other web pages you visit
# cannot drive Miri through localhost (CSRF / DNS rebinding).
API_TOKEN = secrets.token_urlsafe(24)
ALLOWED_HOSTS = {f"127.0.0.1:{settings.port}", f"localhost:{settings.port}"}

agent: MiriAgent | None = None
on_settings_changed: Callable[[list[str]], None] | None = None
log = logging.getLogger("miri.server")

# Settings the page shows that the agent snapshot may not carry yet (George-style features).
EXTRA_KEYS = ("harness", "harness_models", "harness_efforts", "full_access", "desktop_enabled", "stt_mode",
              "talk_key", "updates_enabled", "update_repo", "onboarded", "ui_language", "live_stt")
HARNESS_KEYS = ["harness", "harness_models", "harness_efforts"]
_last_recording: dict[str, Any] = {}


def _mod(name: str):
    """Optional feature modules (core.harness, core.recorder…) are imported lazily: if one is missing or broken,
    only its section disappears — the rest of the page keeps working."""
    try:
        return importlib.import_module(f"core.{name}")
    except Exception as e:  # noqa: BLE001
        log.warning("core.%s unavailable: %s", name, e)
        return None


def _snapshot_settings() -> dict[str, Any]:
    snap = dict(agent.get_snapshot().get("settings", {})) if agent else {}
    for k in EXTRA_KEYS:
        snap.setdefault(k, getattr(settings, k, None))
    snap.setdefault("has_api_key", bool(settings.api_key))
    return snap


def _notify(changed: list[str]) -> None:
    if changed and on_settings_changed:
        try:
            on_settings_changed(changed)
        except Exception as e:  # noqa: BLE001
            log.warning("settings callback failed: %s", e)


def _err(e: Exception | str) -> JSONResponse:
    return JSONResponse({"ok": False, "available": True, "error": str(e) or "משהו השתבש"})


_UNAVAILABLE = {"ok": False, "available": False, "error": "האפשרות הזו עדיין לא מותקנת"}


def _origin_ok(origin: str | None) -> bool:
    return not origin or origin.removeprefix("http://") in ALLOWED_HOSTS


class GuardMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request, call_next):
        if request.headers.get("host", "") not in ALLOWED_HOSTS or not _origin_ok(request.headers.get("origin")):
            return Response("forbidden", status_code=403)
        if request.url.path.startswith("/api/") and request.headers.get("x-miri-token") != API_TOKEN:
            return Response("missing token", status_code=403)
        return await call_next(request)


async def _json(request: Request) -> dict[str, Any]:
    try:
        return await request.json()
    except Exception:
        return {}


def _voices() -> list[dict[str, str]]:
    out = subprocess.run(["say", "-v", "?"], capture_output=True, text=True).stdout
    voices = []
    for line in out.splitlines():
        parts = line.split("#")[0].split()
        if len(parts) >= 2 and parts[-1][:2] in ("he", "en"):
            voices.append({"name": " ".join(parts[:-1]), "lang": parts[-1]})
    return voices


def _page(name: str) -> HTMLResponse:
    path = BASE_DIR / "web" / name
    if not path.is_file():
        return HTMLResponse("<!DOCTYPE html><html lang='he' dir='rtl'><meta charset='utf-8'><body style='font-family:sans-serif;"
                            "padding:40px'>הדף הזה עדיין לא מוכן. <a href='/'>חזרה להגדרות</a></body></html>", status_code=404)
    html = path.read_text(encoding="utf-8")
    return HTMLResponse(html.replace("__MIRI_TOKEN__", API_TOKEN), headers={"Cache-Control": "no-store"})


async def index(_request: Request) -> HTMLResponse:
    return _page("index.html")


async def onboarding_page(_request: Request) -> HTMLResponse:
    return _page("onboarding.html")


async def get_settings(_request: Request) -> JSONResponse:
    snap = agent.get_snapshot() if agent else {"settings": {}}
    return JSONResponse({
        "settings": _snapshot_settings(),
        "state": snap.get("state", "idle"),
        "categories": settings_store.CATEGORIES,
        "voices": await asyncio.to_thread(_voices),
    })


async def post_settings(request: Request) -> JSONResponse:
    changed = settings_store.update(await _json(request))
    if changed:
        await asyncio.to_thread(_notify, changed)
    return JSONResponse({"ok": True, "changed": changed, "settings": _snapshot_settings()})


async def post_test_voice(_request: Request) -> JSONResponse:
    if agent:
        agent.voice.speak(f"היי, אני {settings.assistant_name}. ככה אני נשמעת.")
    return JSONResponse({"ok": True})


async def get_memory(_request: Request) -> JSONResponse:
    return JSONResponse(agent.memory.snapshot() if agent else {})


async def post_memory(request: Request) -> JSONResponse:
    body = await _json(request)
    mem = agent.memory
    action = body.get("action")
    if action == "forget":
        res = mem.forget(str(body.get("id", "")))
    elif action == "remember":
        res = mem.remember(str(body.get("text", "")))
    elif action == "save_routine":
        res = mem.save_routine(str(body.get("name", "")), str(body.get("instructions", "")),
                               [t.strip() for t in str(body.get("triggers", "")).split(",") if t.strip()])
    elif action == "delete_routine":
        res = mem.delete_routine(str(body.get("name", "")))
    elif action == "undo":
        res = await asyncio.to_thread(mem.undo_last)
    else:
        res = {"ok": False, "error": "פעולה לא מוכרת"}
    return JSONResponse({**res, "memory": mem.snapshot()})


async def get_journal(_request: Request) -> JSONResponse:
    return JSONResponse({"entries": agent.memory.read_journal(150) if agent else []})


# ---------------------------------------------------------------- agents (harnesses)

async def get_harnesses(_request: Request) -> JSONResponse:
    h = _mod("harness")
    if h is None:
        return JSONResponse(_UNAVAILABLE)
    try:
        items = await asyncio.to_thread(h.list_harnesses)
        cur = await asyncio.to_thread(h.current)
        return JSONResponse({"ok": True, "available": True, "harnesses": items, "current": cur})
    except Exception as e:  # noqa: BLE001
        return _err(e)


async def post_harness(request: Request) -> JSONResponse:
    h = _mod("harness")
    if h is None:
        return JSONResponse(_UNAVAILABLE)
    body = await _json(request)
    hid = str(body.get("harness") or "").strip()
    if not hid:
        return _err("לא נבחר סוכן")
    try:
        cur = await asyncio.to_thread(h.set_harness, hid, str(body.get("model") or ""), str(body.get("effort") or ""))
    except Exception as e:  # noqa: BLE001
        return _err(e)
    await asyncio.to_thread(_notify, HARNESS_KEYS)
    return JSONResponse({"ok": True, "available": True, "current": cur, "settings": _snapshot_settings()})


# ---------------------------------------------------------------- first-run setup

async def get_onboarding(_request: Request) -> JSONResponse:
    o = _mod("onboarding")
    if o is None:
        return JSONResponse(_UNAVAILABLE)
    try:
        return JSONResponse({"ok": True, "available": True, **(await asyncio.to_thread(o.status))})
    except Exception as e:  # noqa: BLE001
        return _err(e)


async def post_onboarding_request(request: Request) -> JSONResponse:
    o = _mod("onboarding")
    if o is None:
        return JSONResponse(_UNAVAILABLE)
    item = str((await _json(request)).get("id") or "").strip()
    if not item:
        return _err("חסר מזהה")
    try:
        res = await asyncio.to_thread(o.request, item)
        return JSONResponse({"available": True, **(res if isinstance(res, dict) else {"ok": bool(res)})})
    except Exception as e:  # noqa: BLE001
        return _err(e)


async def post_onboarding_complete(_request: Request) -> JSONResponse:
    o = _mod("onboarding")
    if o is None or not hasattr(o, "complete"):
        return JSONResponse(_UNAVAILABLE)
    try:
        res = await asyncio.to_thread(o.complete)
    except Exception as e:  # noqa: BLE001
        return _err(e)
    await asyncio.to_thread(_notify, ["onboarded"])
    return JSONResponse({"available": True, **(res if isinstance(res, dict) else {"ok": True}), "settings": _snapshot_settings()})


# ---------------------------------------------------------------- learning by watching (recorder)

def _recorder():
    r = _mod("recorder")
    return (r, r.get()) if r is not None else (None, None)


async def get_recorder(_request: Request) -> JSONResponse:
    mod, rec = _recorder()
    if rec is None:
        return JSONResponse(_UNAVAILABLE)
    return JSONResponse({"ok": True, "available": True, "recording": bool(getattr(rec, "recording", False)),
                         "steps": _last_recording.get("steps"), "has_recording": bool(_last_recording.get("ok"))})


async def post_recorder_start(_request: Request) -> JSONResponse:
    mod, rec = _recorder()
    if rec is None:
        return JSONResponse(_UNAVAILABLE)
    try:
        res = await asyncio.to_thread(rec.start)
        _last_recording.clear()
        return JSONResponse({"available": True, "recording": bool(getattr(rec, "recording", False)), **(res or {})})
    except Exception as e:  # noqa: BLE001
        return _err(e)


async def post_recorder_stop(_request: Request) -> JSONResponse:
    mod, rec = _recorder()
    if rec is None:
        return JSONResponse(_UNAVAILABLE)
    try:
        res = await asyncio.to_thread(rec.stop) or {}
        _last_recording.clear()
        _last_recording.update(res)
        return JSONResponse({"available": True, "recording": bool(getattr(rec, "recording", False)), **res})
    except Exception as e:  # noqa: BLE001
        return _err(e)


async def post_recorder_learn(request: Request) -> JSONResponse:
    mod, rec = _recorder()
    if rec is None:
        return JSONResponse(_UNAVAILABLE)
    if not _last_recording.get("ok"):
        return _err("אין הקלטה לשמור — התחל ללמד ואז לחץ ״סיימתי״")
    name = str((await _json(request)).get("name") or "").strip()[:80]
    try:
        res = await asyncio.to_thread(mod.learn, agent, dict(_last_recording), name)
    except Exception as e:  # noqa: BLE001
        return _err(e)
    if (res or {}).get("ok"):
        _last_recording.clear()
    out = {"available": True, **(res or {})}
    if agent is not None:
        out["memory"] = agent.memory.snapshot()
    return JSONResponse(out)


# ---------------------------------------------------------------- updates

async def get_update_check(_request: Request) -> JSONResponse:
    u = _mod("updater")
    if u is None:
        return JSONResponse(_UNAVAILABLE)
    try:
        return JSONResponse({"available": True, **(await asyncio.to_thread(u.check))})
    except Exception as e:  # noqa: BLE001
        return _err(e)


async def post_update_download(request: Request) -> JSONResponse:
    u = _mod("updater")
    if u is None:
        return JSONResponse(_UNAVAILABLE)
    url = str((await _json(request)).get("url") or "").strip()
    if not url.startswith("https://"):
        return _err("כתובת הורדה לא תקינה")
    try:
        return JSONResponse({"available": True, **(await asyncio.to_thread(u.download, url))})
    except Exception as e:  # noqa: BLE001
        return _err(e)


app = Starlette(
    routes=[
        Route("/", index),
        Route("/api/settings", get_settings, methods=["GET"]),
        Route("/api/settings", post_settings, methods=["POST"]),
        Route("/api/test-voice", post_test_voice, methods=["POST"]),
        Route("/api/memory", get_memory, methods=["GET"]),
        Route("/api/memory", post_memory, methods=["POST"]),
        Route("/api/journal", get_journal, methods=["GET"]),
        Route("/onboarding", onboarding_page, methods=["GET"]),
        Route("/api/harnesses", get_harnesses, methods=["GET"]),
        Route("/api/harness", post_harness, methods=["POST"]),
        Route("/api/onboarding", get_onboarding, methods=["GET"]),
        Route("/api/onboarding/request", post_onboarding_request, methods=["POST"]),
        Route("/api/onboarding/complete", post_onboarding_complete, methods=["POST"]),
        Route("/api/recorder", get_recorder, methods=["GET"]),
        Route("/api/recorder/start", post_recorder_start, methods=["POST"]),
        Route("/api/recorder/stop", post_recorder_stop, methods=["POST"]),
        Route("/api/recorder/learn", post_recorder_learn, methods=["POST"]),
        Route("/api/update/check", get_update_check, methods=["GET"]),
        Route("/api/update/download", post_update_download, methods=["POST"]),
    ],
    middleware=[Middleware(GuardMiddleware)],
)


def start_in_background(the_agent: MiriAgent, on_change: Callable[[list[str]], None] | None = None) -> None:
    global agent, on_settings_changed
    agent, on_settings_changed = the_agent, on_change
    server = uvicorn.Server(uvicorn.Config(app, host=settings.host, port=settings.port, log_level="warning"))
    server.install_signal_handlers = lambda: None  # running off the main thread
    threading.Thread(target=server.run, daemon=True).start()


def settings_url() -> str:
    return f"http://{settings.host}:{settings.port}/"


def onboarding_url() -> str:
    return f"http://{settings.host}:{settings.port}/onboarding"
