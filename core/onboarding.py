"""First-run setup: which macOS permissions Miri has, and a way to ask for the missing ones.

status()          -> {items: [{id, title_he, ok, why_he, fix_he}], all_ok}
request(item_id)  -> {ok, opened}   shows the system prompt where macOS allows it, otherwise opens the right
                                    System Settings pane
complete()        -> {ok}           marks setup as done (settings.onboarded = True)

Every check is read-only and nothing here ever raises: a check that can't run reports ok=False with a reason.
Note: macOS grants these permissions to the app that runs Miri (Miri.app, or Terminal/python3 when started
from a terminal), so the user may see that name in System Settings.
"""

from __future__ import annotations

import ctypes
import ctypes.util
import os
import shutil
import subprocess
from pathlib import Path
from typing import Any, Callable

AGENT_CLIS = ("claude", "codex", "grok", "agy", "gemini", "opencode")

_PANE = "x-apple.systempreferences:com.apple.preference.security?"
PANES = {
    "microphone": _PANE + "Privacy_Microphone",
    "accessibility": _PANE + "Privacy_Accessibility",
    "screen": _PANE + "Privacy_ScreenCapture",
    "input": _PANE + "Privacy_ListenEvent",
    "automation": _PANE + "Privacy_Automation",
}

# ---------------------------------------------------------------- framework access (all lazy, all guarded)

_cache: dict[str, Any] = {}


def _lib(name: str, path: str):
    if name not in _cache:
        try:
            _cache[name] = ctypes.cdll.LoadLibrary(path)
        except Exception:
            _cache[name] = None
    return _cache[name]


def _app_services():
    return _lib("as", "/System/Library/Frameworks/ApplicationServices.framework/ApplicationServices")


def _iokit():
    return _lib("iokit", "/System/Library/Frameworks/IOKit.framework/IOKit")


def _av_capture_device():
    """AVCaptureDevice through pyobjc-core alone (pyobjc-framework-AVFoundation is not required)."""
    if "avcd" in _cache:
        return _cache["avcd"]
    cls = None
    try:
        import objc

        objc.loadBundle("AVFoundation", {}, bundle_path="/System/Library/Frameworks/AVFoundation.framework")
        cls = objc.lookUpClass("AVCaptureDevice")
        try:
            objc.registerMetaDataForSelector(
                b"AVCaptureDevice", b"requestAccessForMediaType:completionHandler:",
                {"arguments": {3: {"callable": {"retval": {"type": b"v"},
                                                "arguments": {0: {"type": b"^v"}, 1: {"type": b"Z"}}}}}},
            )
        except Exception:
            pass
    except Exception:
        cls = None
    _cache["avcd"] = cls
    return cls


AV_MEDIA_AUDIO = "soun"  # AVMediaTypeAudio


# ---------------------------------------------------------------- checks

def _mic() -> tuple[bool, str]:
    cls = _av_capture_device()
    if cls is None:
        return False, "לא הצלחתי לבדוק"
    try:
        st = int(cls.authorizationStatusForMediaType_(AV_MEDIA_AUDIO))  # 0 not asked · 1 restricted · 2 denied · 3 ok
    except Exception:
        return False, "לא הצלחתי לבדוק"
    return st == 3, {0: "עוד לא נשאלה", 1: "חסום במדיניות המחשב", 2: "נדחה"}.get(st, "")


def _accessibility() -> tuple[bool, str]:
    lib = _app_services()
    if lib is None:
        return False, "לא הצלחתי לבדוק"
    try:
        lib.AXIsProcessTrusted.restype = ctypes.c_bool
        return bool(lib.AXIsProcessTrusted()), ""
    except Exception:
        return False, "לא הצלחתי לבדוק"


def _screen() -> tuple[bool, str]:
    lib = _app_services()
    if lib is None:
        return False, "לא הצלחתי לבדוק"
    try:
        lib.CGPreflightScreenCaptureAccess.restype = ctypes.c_bool
        return bool(lib.CGPreflightScreenCaptureAccess()), ""
    except Exception:
        return False, "לא הצלחתי לבדוק"


K_IOHID_REQUEST_TYPE_LISTEN_EVENT = 1
K_IOHID_ACCESS_GRANTED, K_IOHID_ACCESS_DENIED, K_IOHID_ACCESS_UNKNOWN = 0, 1, 2


def _input_monitoring() -> tuple[bool, str]:
    lib = _iokit()
    if lib is None:
        return False, "לא הצלחתי לבדוק"
    try:
        lib.IOHIDCheckAccess.restype = ctypes.c_uint32
        lib.IOHIDCheckAccess.argtypes = [ctypes.c_uint32]
        st = int(lib.IOHIDCheckAccess(K_IOHID_REQUEST_TYPE_LISTEN_EVENT))
    except Exception:
        return False, "לא הצלחתי לבדוק"
    return st == K_IOHID_ACCESS_GRANTED, {K_IOHID_ACCESS_DENIED: "נדחה", K_IOHID_ACCESS_UNKNOWN: "עוד לא נשאלה"}.get(st, "")


def _agents() -> tuple[bool, str]:
    found: list[str] = []
    try:
        from core import harness  # type: ignore[attr-defined]

        for h in harness.list_harnesses() or []:
            if isinstance(h, dict):
                if h.get("installed") or h.get("available") or h.get("ok"):
                    found.append(str(h.get("label") or h.get("name") or h.get("id") or ""))
            elif isinstance(h, str):
                found.append(h)
    except Exception:
        found = []
    if not found:
        found = [n for n in AGENT_CLIS if shutil.which(n) or _which_login(n)]
    return bool(found), ("נמצא: " + ", ".join(found)) if found else "לא נמצא אף סוכן"


def _which_login(name: str) -> bool:
    """CLIs installed by npm/brew live in paths an app started from Finder may not see."""
    home = Path.home()
    for d in ("/opt/homebrew/bin", "/usr/local/bin", home / ".local/bin", home / ".npm-global/bin",
              home / ".bun/bin", home / ".claude/local", home / ".opencode/bin"):
        p = Path(d) / name
        if p.is_file() and os.access(p, os.X_OK):
            return True
    return False


def _hf_cache() -> Path:
    base = os.getenv("HF_HUB_CACHE") or (Path(os.getenv("HF_HOME", str(Path.home() / ".cache/huggingface"))) / "hub")
    return Path(base)


def _local_whisper_present() -> bool:
    try:
        hub = _hf_cache()
        if not hub.is_dir():
            return False
        for d in hub.iterdir():
            n = d.name.lower()
            if n.startswith("models--") and "whisper" in n and (d / "snapshots").is_dir() and any((d / "snapshots").iterdir()):
                return True
    except Exception:
        pass
    return False


def _speech() -> tuple[bool, str]:
    try:
        from config import settings

        mode = str(getattr(settings, "stt_mode", "local") or "local")
    except Exception:
        mode = "local"
    if mode == "off":
        return True, "דיבור כבוי — רק הקלדה"
    if mode == "gemini":
        if os.getenv("GEMINI_API_KEY"):
            return True, "תמלול בענן (Gemini)"
        if _local_whisper_present():
            return True, "אין מפתח Gemini — משתמשת ב-Whisper המקומי"
        return False, "נבחר Gemini אבל אין GEMINI_API_KEY ואין מודל מקומי"
    return (True, "Whisper מקומי מוכן") if _local_whisper_present() else (False, "מודל Whisper עוד לא הורד")


ITEMS: list[dict[str, Any]] = [
    {"id": "microphone", "title_he": "מיקרופון", "check": _mic,
     "why_he": "כדי לשמוע אותך — ב-⌥⌥ וב״היי מירי״.",
     "fix_he": "לחצו ״לאפשר״ ואשרו בחלון של macOS, או: הגדרות מערכת ← פרטיות ואבטחה ← מיקרופון."},
    {"id": "accessibility", "title_he": "נגישות (Accessibility)", "check": _accessibility,
     "why_he": "כדי ללחוץ, להקליד ולקרוא כפתורים באפליקציות שלך.",
     "fix_he": "הגדרות מערכת ← פרטיות ואבטחה ← נגישות ← להדליק את מירי (או את Terminal/python3)."},
    {"id": "screen", "title_he": "הקלטת מסך", "check": _screen,
     "why_he": "כדי לראות את המסך כשהיא עובדת עליו. בלי זה — עבודה רק בלי מסך.",
     "fix_he": "הגדרות מערכת ← פרטיות ואבטחה ← הקלטת מסך ושמע ← להדליק, ואז לפתוח את מירי מחדש."},
    {"id": "input", "title_he": "ניטור קלט (Input Monitoring)", "check": _input_monitoring,
     "why_he": "כדי לשמוע את ⌥⌥ ואת Esc פעמיים מכל אפליקציה, ולזהות שתפסת את העכבר.",
     "fix_he": "הגדרות מערכת ← פרטיות ואבטחה ← ניטור קלט ← להדליק את מירי."},
    {"id": "automation", "title_he": "אוטומציה (מידע)", "check": None,
     "why_he": "בפעם הראשונה שמירי שולטת ב-Finder, Safari, Music וכד׳, macOS ישאל — זה תקין.",
     "fix_he": "אפשר לראות ולשנות ב: הגדרות מערכת ← פרטיות ואבטחה ← אוטומציה."},
    {"id": "agent", "title_he": "סוכן חושב", "check": _agents,
     "why_he": "מירי משתמשת בסוכן שכבר יש לך: Claude Code, Codex, Grok, Antigravity, Gemini או OpenCode.",
     "fix_he": "התקינו אחד והתחברו אליו בטרמינל (למשל: npm i -g @anthropic-ai/claude-code ואז claude), ובחרו אותו בהגדרות."},
    {"id": "speech", "title_he": "תמלול דיבור", "check": _speech,
     "why_he": "Whisper מקומי (שום קול לא יוצא מהמחשב) או Gemini בענן עם מפתח משלך.",
     "fix_he": "בהגדרות ← תמלול: להוריד מודל מקומי (כמה מאות MB), או לבחור Gemini ולהגדיר GEMINI_API_KEY."},
]


def status() -> dict[str, Any]:
    items: list[dict[str, Any]] = []
    for it in ITEMS:
        check: Callable[[], tuple[bool, str]] | None = it["check"]
        detail = ""
        if check is None:
            ok, info = True, True
        else:
            info = False
            try:
                ok, detail = check()
            except Exception:
                ok, detail = False, "לא הצלחתי לבדוק"
        row = {k: it[k] for k in ("id", "title_he", "why_he", "fix_he")}
        row.update({"ok": bool(ok), "detail_he": detail, "info": info})
        items.append(row)
    return {"items": items, "all_ok": all(r["ok"] for r in items)}


# ---------------------------------------------------------------- requests (may show system dialogs)

def _open(url: str) -> bool:
    try:
        subprocess.Popen(["/usr/bin/open", url], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return True
    except Exception:
        return False


def _request_mic() -> bool:
    cls = _av_capture_device()
    if cls is None:
        return False
    try:
        if int(cls.authorizationStatusForMediaType_(AV_MEDIA_AUDIO)) != 0:
            return False  # already answered: macOS won't ask again, the pane is the only way
        cls.requestAccessForMediaType_completionHandler_(AV_MEDIA_AUDIO, lambda granted: None)
        return True
    except Exception:
        return False


def _request_accessibility() -> bool:
    try:
        from ApplicationServices import AXIsProcessTrustedWithOptions, kAXTrustedCheckOptionPrompt

        AXIsProcessTrustedWithOptions({kAXTrustedCheckOptionPrompt: True})
        return True
    except Exception:
        return False


def _request_screen() -> bool:
    lib = _app_services()
    if lib is None:
        return False
    try:
        lib.CGRequestScreenCaptureAccess.restype = ctypes.c_bool
        lib.CGRequestScreenCaptureAccess()
        return True
    except Exception:
        return False


def _request_input() -> bool:
    lib = _iokit()
    if lib is None:
        return False
    try:
        lib.IOHIDRequestAccess.restype = ctypes.c_bool
        lib.IOHIDRequestAccess.argtypes = [ctypes.c_uint32]
        lib.IOHIDRequestAccess(K_IOHID_REQUEST_TYPE_LISTEN_EVENT)
        return True
    except Exception:
        return False


_REQUESTERS: dict[str, Callable[[], bool]] = {
    "microphone": _request_mic,
    "accessibility": _request_accessibility,
    "screen": _request_screen,
    "input": _request_input,
}


def request(item_id: str) -> dict[str, Any]:
    """Ask macOS for one permission. Always also opens the matching System Settings pane when one exists,
    because a permission that was refused once can only be turned on there."""
    try:
        item_id = str(item_id or "")
        if item_id not in {it["id"] for it in ITEMS}:
            return {"ok": False, "opened": False, "error": "פריט לא מוכר"}
        prompted = False
        fn = _REQUESTERS.get(item_id)
        if fn is not None:
            try:
                prompted = bool(fn())
            except Exception:
                prompted = False
        opened = False
        if item_id in PANES and not (item_id == "microphone" and prompted):
            opened = _open(PANES[item_id])
        elif item_id == "agent":
            opened = _open("https://docs.anthropic.com/en/docs/claude-code/overview")
        return {"ok": True, "opened": opened, "prompted": prompted}
    except Exception as e:
        return {"ok": False, "opened": False, "error": str(e)[:120]}


def complete() -> dict[str, Any]:
    try:
        from core import settings_store

        settings_store.update({"onboarded": True})
        return {"ok": True}
    except Exception as e:
        return {"ok": False, "error": str(e)[:120]}


if __name__ == "__main__":
    import json

    print(json.dumps(status(), ensure_ascii=False, indent=2))
