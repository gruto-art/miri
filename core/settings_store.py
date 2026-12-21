"""Persist user-changeable settings in ~/.miri/settings.json (environment variables still win at first run)."""

from __future__ import annotations

import json
from typing import Any

from config import DATA_DIR, settings

SETTINGS_FILE = DATA_DIR / "settings.json"

PERSISTED = (
    "autonomy", "router_model", "llm_model", "pro_model", "available_models",
    "tts_voice", "tts_rate", "wake_word_enabled", "whisper_model", "default_browser",
    "category_policy", "auto_listen_replies", "eyes_enabled",
    "skydive", "action_speed", "custom_instructions", "live_stt",
    "harness", "harness_models", "harness_efforts", "full_access", "desktop_enabled", "replay_guard", "replay_calibrated", "stt_mode",
    "talk_key", "updates_enabled", "update_repo", "onboarded", "ui_language", "live_model",
)
HARNESSES = ("claude", "codex", "grok", "agy", "gemini", "opencode")

# Command categories the user can tune from the settings page.
CATEGORIES: dict[str, str] = {
    "apps": "אפליקציות וחלונות",
    "browser": "דפדפן ואינטרנט",
    "files": "קבצים",
    "terminal": "טרמינל",
    "productivity": "פתקים, יומן, תזכורות, מוזיקה",
    "messages": "שליחת הודעות",
    "gui": "לחיצות והקלדה במסך",
    "system": "הגדרות מערכת",
    "memory": "זיכרון ושגרות",
}
# default = follow the autonomy level · ask = always ask · auto = never ask (except high risk) · never = disabled
POLICY_VALUES = ("default", "ask", "auto", "never")


def load() -> None:
    if not SETTINGS_FILE.is_file():
        return
    try:
        data = json.loads(SETTINGS_FILE.read_text(encoding="utf-8"))
    except Exception:
        return
    for key in PERSISTED:
        if key in data:
            setattr(settings, key, data[key])


def save() -> None:
    data = {k: getattr(settings, k) for k in PERSISTED}
    tmp = SETTINGS_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(SETTINGS_FILE)


def update(changes: dict[str, Any]) -> list[str]:
    """Apply validated changes from the settings page. Returns the keys that changed."""
    changed: list[str] = []
    str_keys = ("router_model", "llm_model", "pro_model", "tts_voice", "whisper_model", "default_browser")
    for k in str_keys:
        v = changes.get(k)
        if isinstance(v, str) and v.strip() and v.strip() != getattr(settings, k):
            setattr(settings, k, v.strip())
            changed.append(k)
            if k.endswith("_model") and k != "whisper_model" and v.strip() not in settings.available_models:
                settings.available_models.append(v.strip())
    for k in ("wake_word_enabled", "auto_listen_replies", "eyes_enabled", "skydive", "live_stt",
              "full_access", "desktop_enabled", "replay_guard", "replay_calibrated", "updates_enabled", "onboarded"):
        if isinstance(changes.get(k), bool) and changes[k] != getattr(settings, k):
            setattr(settings, k, changes[k])
            changed.append(k)
    if changes.get("autonomy") in ("cautious", "balanced", "autonomous") and changes["autonomy"] != settings.autonomy:
        settings.autonomy = changes["autonomy"]
        changed.append("autonomy")
    if changes.get("action_speed") in ("deliberate", "balanced", "fast") and changes["action_speed"] != settings.action_speed:
        settings.action_speed = changes["action_speed"]
        changed.append("action_speed")
    if changes.get("harness") in HARNESSES and changes["harness"] != settings.harness:
        settings.harness = changes["harness"]
        changed.append("harness")
    for k in ("harness_models", "harness_efforts"):
        v = changes.get(k)
        if isinstance(v, dict):
            cur = dict(getattr(settings, k))
            for h, val in v.items():
                if h in HARNESSES and isinstance(val, str) and len(val) < 80:
                    cur[h] = val.strip()
            if cur != getattr(settings, k):
                setattr(settings, k, cur)
                changed.append(k)
    if changes.get("stt_mode") in ("local", "gemini", "off") and changes["stt_mode"] != settings.stt_mode:
        settings.stt_mode = changes["stt_mode"]
        settings.live_stt = settings.stt_mode == "gemini"
        changed += ["stt_mode", "live_stt"]
    if changes.get("ui_language") in ("he", "en", "auto") and changes["ui_language"] != settings.ui_language:
        settings.ui_language = changes["ui_language"]
        changed.append("ui_language")
    for k in ("talk_key", "update_repo"):
        v = changes.get(k)
        if isinstance(v, str) and len(v) < 120 and v.strip() != getattr(settings, k):
            setattr(settings, k, v.strip())
            changed.append(k)
    ci = changes.get("custom_instructions")
    if isinstance(ci, str) and ci.strip()[:2000] != settings.custom_instructions:
        settings.custom_instructions = ci.strip()[:2000]
        changed.append("custom_instructions")
    if isinstance(changes.get("tts_rate"), (int, float)) and not isinstance(changes.get("tts_rate"), bool):
        settings.tts_rate = max(120, min(320, int(changes["tts_rate"])))
        changed.append("tts_rate")
    cp = changes.get("category_policy")
    if isinstance(cp, dict):
        valid = {c: v for c, v in cp.items() if c in CATEGORIES and v in POLICY_VALUES}
        settings.category_policy.update(valid)
        if valid:
            changed.append("category_policy")
    if changed:
        save()
    return changed
