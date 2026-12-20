"""Google Gemini Decision 1 — Miri's routing brain.

gemini-decision-1 doesn't write text: it reads the request once and returns a probability for every option
of every question, all in one ~200 ms call that costs ~$0.10 per million input tokens (free tier on AI Studio).
That is exactly what a router is, so Miri asks it: chat or act? how complex? does it need the screen? which area?

Endpoint (Gemini Developer API, key from aistudio.google.com):
    POST https://generativelanguage.googleapis.com/v1beta/decisions   header x-goog-api-key
    {"model": "gemini-decision-1", "input": [{"type": "text", "text": ...}],
     "questions": {"name": {"type": "choice"|"noul"|"score", "instructions": ..., "criteria": ...}}}
    → {"answers": {"name": {...}}, "usage": {...}}
"""

from __future__ import annotations

import os
import sys
import time
from typing import Any

import httpx

import config  # noqa: F401  (loads ~/.env)

URL = "https://generativelanguage.googleapis.com/v1beta/decisions"
MODEL = os.getenv("MIRI_DECISION_MODEL", "gemini-decision-1")

_ROUTE_QUESTIONS: dict[str, dict[str, Any]] = {
    "mode": {
        "type": "choice",
        "instructions": "A voice assistant on a Mac got this spoken request (usually Hebrew). Can it be answered from knowledge and "
                        "conversation alone, or does it need the computer?",
        "criteria": {
            "act": "needs the computer: apps, files, browser, live web data (news, weather, prices, exchange rates), the screen, system "
                   "settings, timers, notes, reminders, calendar, messages, contacts, remembering facts about the user, or a saved routine",
            "chat": "answerable from general knowledge or conversation: facts, advice, jokes, translation, math, small talk, the current time/date",
        },
    },
    "complexity": {
        "type": "choice",
        "instructions": "How much work does this request need on the computer?",
        "criteria": {
            "complex": "multi-app orchestration, debugging, long or tricky UI work",
            "simple": "one or two actions",
            "standard": "several steps",
        },
    },
    "needs_screen": {
        "type": "noul",
        "instructions": "Does the request refer to what is visible on the screen right now (this window, this button, here, what's on my screen)?",
    },
    "domain": {
        "type": "choice",
        "instructions": "Which area of the computer is the request mainly about?",
        "criteria": {
            "apps_system": "opening/closing apps, volume, dark mode, wifi, battery, system settings",
            "browser": "websites, web search, tabs, reading the web",
            "chat": "pure conversation, nothing on the computer",
            "files": "files and folders",
            "gui_navigation": "clicking and typing in an app's interface",
            "multi_domain": "several areas at once",
            "productivity": "notes, reminders, calendar, messages, mail, contacts, music",
            "terminal": "shell commands, code, developer tools",
        },
    },
}


def api_key() -> str:
    return os.getenv("GEMINI_API_KEY") or os.getenv("GOOGLE_API_KEY") or ""


def available() -> bool:
    return bool(api_key())


def _probabilities(answer: Any) -> dict[str, float]:
    """Pull {option: probability} out of a choice answer, whatever exact shape the API uses."""
    a = answer
    if isinstance(a, dict):
        for k in ("choice", "probabilities", "scores", "options", "distribution"):
            if k in a and not isinstance(a[k], (str, int, float)):
                return _probabilities(a[k])
        if a and all(isinstance(v, (int, float)) for v in a.values()):
            return {str(k): float(v) for k, v in a.items()}
        for k in ("choice", "option", "label", "selected", "value"):
            if isinstance(a.get(k), str):
                return {a[k]: float(a.get("probability", a.get("confidence", 1.0)) or 1.0)}
    if isinstance(a, list):
        out: dict[str, float] = {}
        for item in a:
            if isinstance(item, dict):
                name = item.get("option") or item.get("label") or item.get("name") or item.get("choice") or item.get("key")
                p = item.get("probability", item.get("score", item.get("p", item.get("confidence"))))
                if name is not None and isinstance(p, (int, float)):
                    out[str(name)] = float(p)
        return out
    if isinstance(a, str):
        return {a: 1.0}
    return {}


def _yes_probability(answer: Any) -> float | None:
    if isinstance(answer, dict):
        for k in ("noul", "yes", "probability", "true"):
            v = answer.get(k)
            if isinstance(v, (int, float)):
                return float(v)
            if isinstance(v, bool):
                return 1.0 if v else 0.0
            if isinstance(v, dict):
                inner = _yes_probability(v)
                if inner is not None:
                    return inner
    if isinstance(answer, (int, float)):
        return float(answer)
    if isinstance(answer, bool):
        return 1.0 if answer else 0.0
    return None


def decide(text: str, questions: dict[str, dict[str, Any]], timeout: float = 6.0) -> dict[str, Any]:
    key = api_key()
    if not key:
        raise RuntimeError("no GEMINI_API_KEY")
    body = {"model": MODEL, "input": [{"type": "text", "text": text}], "questions": questions}
    last: Exception | None = None
    for attempt in range(2):
        try:
            r = httpx.post(URL, json=body, headers={"x-goog-api-key": key}, timeout=timeout)
            if r.status_code in (429, 503) and attempt == 0:
                time.sleep(0.4)
                continue
            r.raise_for_status()
            return r.json()
        except Exception as e:  # network / http
            last = e
    raise RuntimeError(f"decision API failed: {last}")


def route(user_text: str, context: dict[str, Any]) -> dict[str, Any]:
    """Return the RouteDecision fields for one request (raises on any API problem → caller falls back)."""
    text = (f"Frontmost app: {context.get('frontmost_app', '')}\n"
            f"Active browser tab: {context.get('browser_active_tab', {}).get('title', '')}\n"
            f"Spoken request: {user_text}")
    data = decide(text, _ROUTE_QUESTIONS)
    answers = data.get("answers") or {}
    out: dict[str, Any] = {}
    conf: list[float] = []
    for name in ("mode", "complexity", "domain"):
        probs = _probabilities(answers.get(name))
        valid = {k: v for k, v in probs.items() if k in _ROUTE_QUESTIONS[name]["criteria"]}
        if not valid:
            raise RuntimeError(f"decision API: unreadable answer for {name}: {str(answers.get(name))[:200]}")
        best = max(valid, key=valid.get)
        out[name] = best
        if name == "mode":
            conf.append(valid[best] / (sum(valid.values()) or 1.0))
    yes = _yes_probability(answers.get("needs_screen"))
    out["needs_screen"] = bool(yes is not None and yes >= 0.5)
    if out["mode"] == "chat":
        out["domain"] = "chat"
    out["confidence"] = round(max(0.0, min(1.0, conf[0] if conf else 0.8)), 3)
    out["reason_he"] = "החלטת Gemini Decision"
    return out


def selftest() -> None:
    """python3 -m core.decision — check the key and print a few routing decisions (and the raw answer shape)."""
    if not available():
        print("אין GEMINI_API_KEY ב-~/.env — צור מפתח ב-aistudio.google.com")
        return
    raw = decide("Spoken request: מה בירת צרפת", {"mode": _ROUTE_QUESTIONS["mode"]})
    print("raw answer shape:", str(raw)[:600])
    for t in ("מה בירת צרפת", "תשלחי לאמא שאני מאחר", "תלחצי על הכפתור הכחול פה", "תסדרי לי את ההורדות לפי סוג", "מה מזג האוויר מחר"):
        t0 = time.perf_counter()
        try:
            d = route(t, {})
            print(f"{int((time.perf_counter() - t0) * 1000):>5}ms  {t}  →  {d}")
        except Exception as e:
            print("ERR", t, e, file=sys.stderr)


if __name__ == "__main__":
    selftest()
