"""Learn by watching: he does the thing once, Miri watches and keeps it as a routine.

Re-implementation of George's recorder (MIT, src-tauri/src/recorder.rs) for Miri, in Python.

Recording is listen-only: a Quartz event tap (kCGEventTapOptionListenOnly) on its own thread and CFRunLoop hears
clicks, drags, scrolls and key presses — it never changes or posts an event. A worker thread turns the raw events
into steps (typed letters grouped into strings, shortcuts named by key whatever the keyboard language), looks up
the accessibility label of what was clicked, notes app switches, and takes a downscaled screenshot at most every
~1.5 s — never while a password field or password manager is on screen. What is typed into a password field is
never stored: the step says "[סיסמה]".

Saved to ~/.miri/recordings/<timestamp>/steps.json + shot_NNN.jpg. learn() turns a recording into a routine in
Miri's memory (memory.save_routine — the same store match_routine replays from).

Public API:
    get() -> Recorder                       (singleton)
    Recorder.start() / stop() / discard() / note(text) / recording
    learn(agent, rec, name="") -> {ok, routine_name, summary_he, error?}
    handle_phrase(agent, text) -> bool      (voice control, regex only)
"""

from __future__ import annotations

import json
import os
import queue
import re
import shutil
import subprocess
import threading
import time
from pathlib import Path
from typing import Any, Callable

from core import privacy

try:
    from config import DATA_DIR
except Exception:  # pragma: no cover - config always exists inside Miri
    DATA_DIR = Path.home() / ".miri"

RECORDINGS_DIR = DATA_DIR / "recordings"

MAX_SECONDS = 10 * 60
MAX_STEPS = 500
SHOT_EVERY_S = 1.5
SHOT_WIDTH = 1024
SHOT_DELAY_S = 0.35          # let the click's result appear before the picture
SCROLL_MERGE_S = 1.5
DRAG_MIN_PTS = 8.0
PASSWORD_MARK = "[סיסמה]"

# CGEventFlags
CMD = 1 << 20
CTRL = 1 << 18
ALT = 1 << 19
SHIFT = 1 << 17

PERMISSION_ERROR = (
    "אין לי הרשאה להסתכל על המקלדת והעכבר. פתח הגדרות מערכת ← פרטיות ואבטחה ← ניטור קלט (Input Monitoring), "
    "וגם ← נגישות (Accessibility), סמן שם את מירי (או את Terminal/Python שמריץ אותה), ואז תגיד לי שוב 'תלמדי ממני'."
)

_LETTERS = {
    0: "a", 11: "b", 8: "c", 2: "d", 14: "e", 3: "f", 5: "g", 4: "h", 34: "i", 38: "j", 40: "k", 37: "l", 46: "m",
    45: "n", 31: "o", 35: "p", 12: "q", 15: "r", 1: "s", 17: "t", 32: "u", 9: "v", 13: "w", 7: "x", 16: "y", 6: "z",
    29: "0", 18: "1", 19: "2", 20: "3", 21: "4", 23: "5", 22: "6", 26: "7", 28: "8", 25: "9", 49: "space",
}
_NAMED = {
    36: "return", 76: "return", 48: "tab", 51: "delete", 53: "escape", 117: "forward-delete", 123: "left",
    124: "right", 125: "down", 126: "up", 115: "home", 119: "end", 116: "pageup", 121: "pagedown",
    122: "f1", 120: "f2", 99: "f3", 118: "f4", 96: "f5", 97: "f6", 98: "f7", 100: "f8", 101: "f9", 109: "f10",
    103: "f11", 111: "f12",
}


def key_combo(code: int, flags: int, text: str) -> str:
    """A key press by name, e.g. 'cmd+shift+t'. ⌘C on a Hebrew keyboard is still 'cmd+c'. '' when unnamed."""
    latin = len(text) == 1 and text.isascii() and text.isalnum()
    key = _NAMED.get(code) or (None if latin else _LETTERS.get(code))
    if not key:
        key = "".join(c for c in (text or "").lower() if c.isprintable()).strip()
    if not key:
        return ""
    parts = [n for bit, n in ((CTRL, "ctrl"), (ALT, "alt"), (SHIFT, "shift"), (CMD, "cmd")) if flags & bit]
    return "+".join(parts + [key])


# ---------------------------------------------------------------------------------------------- step grouping


class StepBuilder:
    """Turns raw input into readable steps. Pure logic (no macOS calls), so it can be tested on its own."""

    def __init__(self, clock: Callable[[], float] = time.monotonic) -> None:
        self.clock = clock
        self.started = clock()
        self.steps: list[dict[str, Any]] = []
        self._typing = ""
        self._typing_app = ""
        self._typing_secure = False
        self._down: tuple[float, float, int] | None = None   # (x, y, index of its step)

    # -- helpers
    def _t(self) -> float:
        return round(self.clock() - self.started, 1)

    def push(self, step: dict[str, Any]) -> dict[str, Any]:
        step["n"] = len(self.steps) + 1
        step.setdefault("t", self._t())
        self.steps.append(step)
        return step

    def flush_typing(self) -> None:
        if not self._typing:
            return
        text = PASSWORD_MARK if self._typing_secure else privacy.scrub(self._typing)
        self.push({"kind": "type", "text": text, "app": self._typing_app, **({"secure": True} if self._typing_secure else {})})
        self._typing, self._typing_secure = "", False

    # -- events
    def mouse_down(self, x: float, y: float, button: str = "left", count: int = 1, app: str = "", role: str = "",
                   label: str = "", window: str = "", secure: bool = False) -> dict[str, Any] | None:
        self.flush_typing()
        last = self.steps[-1] if self.steps else None
        if (count >= 2 and last and last.get("kind") in ("click", "double-click") and button == "left"
                and abs(last.get("x", -999) - x) < 6 and abs(last.get("y", -999) - y) < 6):
            last["kind"] = "double-click" if count == 2 else "triple-click"
            self._down = (x, y, len(self.steps) - 1)
            return last
        kind = {"right": "right-click", "middle": "middle-click"}.get(button, "click")
        step: dict[str, Any] = {"kind": kind, "x": round(x), "y": round(y), "app": app,
                                "role": "password field" if secure else role, "label": privacy.scrub(label or "")}
        if window:
            step["window"] = privacy.scrub(window)
        if secure:
            step["secure"] = True
        self.push(step)
        self._down = (x, y, len(self.steps) - 1)
        return step

    def mouse_up(self, x: float, y: float) -> dict[str, Any] | None:
        if not self._down:
            return None
        dx, dy, idx = self._down
        self._down = None
        if idx >= len(self.steps):
            return None
        if ((x - dx) ** 2 + (y - dy) ** 2) ** 0.5 >= DRAG_MIN_PTS:
            st = self.steps[idx]
            if st.get("kind") == "click":
                st["kind"] = "drag"
                st["to_x"], st["to_y"] = round(x), round(y)
                return st
        return None

    def scroll(self, dy: int, dx: int = 0, x: float = 0, y: float = 0, app: str = "") -> dict[str, Any] | None:
        if not dy and not dx:
            return None
        self.flush_typing()
        last = self.steps[-1] if self.steps else None
        now = self._t()
        if last and last.get("kind") == "scroll" and last.get("app") == app and now - last.get("t_end", last["t"]) <= SCROLL_MERGE_S:
            last["dy"] += dy
            last["dx"] += dx
            last["t_end"] = now
            return last
        return self.push({"kind": "scroll", "dy": dy, "dx": dx, "x": round(x), "y": round(y), "app": app, "t_end": now})

    def key(self, code: int, flags: int, text: str, app: str = "", secure: bool = False) -> dict[str, Any] | None:
        plain = not flags & (CMD | CTRL)
        typed = plain and code not in _NAMED and bool(text) and all(c.isprintable() for c in text)
        if typed:
            if app != self._typing_app or secure != self._typing_secure:
                self.flush_typing()
                self._typing_app, self._typing_secure = app, secure
            self._typing += "•" if secure else text  # the real characters of a password never get here
            return None
        if code == 51 and not flags & (CMD | CTRL | ALT) and self._typing:
            self._typing = self._typing[:-1]
            if not self._typing:
                self._typing_secure = False
            return None
        self.flush_typing()
        keys = key_combo(code, flags, text)
        if not keys:
            return None
        return self.push({"kind": "key", "keys": keys, "app": app})

    def app_switch(self, app: str) -> dict[str, Any] | None:
        if not app:
            return None
        last_app = next((s.get("app") for s in reversed(self.steps) if s.get("app")), "")
        if self.steps and self.steps[-1].get("kind") == "app" and self.steps[-1].get("app") == app:
            return None
        if app == last_app and self.steps:
            return None
        self.flush_typing()
        return self.push({"kind": "app", "app": app})

    def say(self, text: str) -> dict[str, Any] | None:
        text = (text or "").strip()
        if not text:
            return None
        self.flush_typing()
        return self.push({"kind": "say", "text": privacy.scrub(text)})

    def finish(self) -> list[dict[str, Any]]:
        self.flush_typing()
        for s in self.steps:
            s.pop("t_end", None)
        return self.steps


def describe_step(step: dict[str, Any]) -> str:
    """One readable line (Hebrew) per step — what the model and the fallback routine read."""
    n, t, app = step.get("n", 0), step.get("t", 0), step.get("app", "")
    where = f" · {app}" if app else ""
    kind = step.get("kind", "")
    if kind == "say":
        return f'{n}. [{t}ש] המשתמש אמר: "{step.get("text", "")}"'
    if kind == "type":
        if step.get("secure"):
            return f"{n}. [{t}ש{where}] הקליד סיסמה בשדה סיסמה (התוכן לא נשמר)"
        return f'{n}. [{t}ש{where}] הקליד "{step.get("text", "")}"'
    if kind == "key":
        return f"{n}. [{t}ש{where}] לחץ {step.get('keys', '')}"
    if kind == "app":
        if step.get("start"):
            return f"{n}. [{t}ש] כשהתחיל, היה פתוח לפניו {app} (מצב התחלה, לא פעולה)"
        return f"{n}. [{t}ש] עבר לאפליקציה {app}"
    if kind == "scroll":
        dy = step.get("dy", 0)
        return f"{n}. [{t}ש{where}] גלל {'למטה' if dy < 0 else 'למעלה'} ({abs(dy)})"
    names = {"click": "לחץ", "double-click": "לחץ פעמיים", "triple-click": "לחץ שלוש פעמים", "right-click": "לחץ ימני",
             "middle-click": "לחץ אמצעי", "drag": "גרר"}
    line = f"{n}. [{t}ש{where}] {names.get(kind, kind)}"
    role, label = step.get("role", ""), step.get("label", "")
    if role:
        line += f" על {role}"
    if label:
        line += f' "{label}"'
    if step.get("window"):
        line += f' · חלון "{step["window"]}"'
    line += f" · בנקודה {step.get('x')},{step.get('y')}"
    if kind == "drag":
        line += f" עד {step.get('to_x')},{step.get('to_y')}"
    if step.get("shot"):
        line += f" · {step['shot']}"
    return line


# ---------------------------------------------------------------------------------------------- macOS helpers


def _app_name(pid: int) -> str:
    try:
        from AppKit import NSRunningApplication
        app = NSRunningApplication.runningApplicationWithProcessIdentifier_(pid)
        return str(app.localizedName() or "") if app else ""
    except Exception:
        return ""


def _ax(el: Any, attr: str) -> Any:
    try:
        import ApplicationServices as AS
        err, val = AS.AXUIElementCopyAttributeValue(el, attr, None)
        return val if err == 0 else None
    except Exception:
        return None


def element_at(x: float, y: float) -> dict[str, Any]:
    """What's under a point: app, pid, role, label, window, secure. Empty values without Accessibility permission."""
    out: dict[str, Any] = {"pid": 0, "app": "", "role": "", "label": "", "window": "", "secure": False}
    try:
        import ApplicationServices as AS
        sys_el = AS.AXUIElementCreateSystemWide()
        err, el = AS.AXUIElementCopyElementAtPosition(sys_el, float(x), float(y), None)
        if err != 0 or el is None:
            return out
        err, pid = AS.AXUIElementGetPid(el, None)
        if err == 0:
            out["pid"] = int(pid)
            out["app"] = _app_name(int(pid))
        role = str(_ax(el, "AXRole") or "")
        sub = str(_ax(el, "AXSubrole") or "")
        out["secure"] = sub == "AXSecureTextField" or role == "AXSecureTextField"
        out["role"] = "AXSecureTextField" if out["secure"] else role
        label = ""
        for a in ("AXTitle", "AXDescription", "AXLabel", "AXHelp", "AXPlaceholderValue"):
            v = _ax(el, a)
            if v and str(v).strip():
                label = str(v).strip()
                break
        if not label and not out["secure"] and role in ("AXStaticText", "AXCell", "AXMenuItem", "AXLink"):
            v = _ax(el, "AXValue")
            if isinstance(v, str):
                label = v.strip()
        if not label:  # the labelled element around it
            parent = _ax(el, "AXParent")
            for _ in range(3):
                if parent is None:
                    break
                v = _ax(parent, "AXTitle") or _ax(parent, "AXDescription")
                if v and str(v).strip():
                    label = str(v).strip()
                    break
                parent = _ax(parent, "AXParent")
        out["label"] = label[:120]
        win = _ax(el, "AXWindow")
        if win is not None:
            out["window"] = str(_ax(win, "AXTitle") or "")[:120]
    except Exception:
        pass
    return out


def focused_app() -> tuple[int, str]:
    """(pid, name) of the frontmost app — via Accessibility (works from any thread), else NSWorkspace."""
    try:
        import ApplicationServices as AS
        app = _ax(AS.AXUIElementCreateSystemWide(), "AXFocusedApplication")
        if app is not None:
            err, pid = AS.AXUIElementGetPid(app, None)
            if err == 0:
                return int(pid), _app_name(int(pid))
    except Exception:
        pass
    try:
        from AppKit import NSWorkspace
        a = NSWorkspace.sharedWorkspace().frontmostApplication()
        return int(a.processIdentifier()), str(a.localizedName() or "")
    except Exception:
        return 0, ""


def _secure_input_on() -> bool:
    """macOS 'secure keyboard entry' (a password field has focus somewhere)."""
    try:
        import ctypes
        carbon = ctypes.cdll.LoadLibrary("/System/Library/Frameworks/Carbon.framework/Carbon")
        carbon.IsSecureEventInputEnabled.restype = ctypes.c_bool
        return bool(carbon.IsSecureEventInputEnabled())
    except Exception:
        return False


def focused_is_secure() -> bool:
    if _secure_input_on():
        return True
    try:
        import ApplicationServices as AS
        el = _ax(AS.AXUIElementCreateSystemWide(), "AXFocusedUIElement")
        if el is None:
            return False
        return "AXSecureTextField" in (str(_ax(el, "AXSubrole") or ""), str(_ax(el, "AXRole") or ""))
    except Exception:
        return False


def ax_trusted() -> bool:
    try:
        import ApplicationServices as AS
        return bool(AS.AXIsProcessTrusted())
    except Exception:
        return False


def take_shot(path: Path) -> bool:
    """Downscaled (≤1024 px) JPEG of the screen, into its own file (not the agent's shared screen.jpg)."""
    raw = path.with_suffix(".raw.jpg")
    try:
        r = subprocess.run(["screencapture", "-x", "-t", "jpg", str(raw)], capture_output=True, timeout=8)
        if r.returncode != 0 or not raw.exists():
            return False
        from PIL import Image
        img = Image.open(raw)
        scale = min(1.0, SHOT_WIDTH / float(img.width))
        size = (int(img.width * scale), int(img.height * scale))
        img.draft("RGB", size)
        img = img.convert("RGB")
        if img.size != size:
            img = img.resize(size, Image.Resampling.BILINEAR)
        img.save(path, "JPEG", quality=70)
        return True
    except Exception:
        return False
    finally:
        raw.unlink(missing_ok=True)


# ---------------------------------------------------------------------------------------------- recorder


class Recorder:
    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._take: dict[str, Any] | None = None
        self._builder: StepBuilder | None = None
        self._q: queue.Queue = queue.Queue()
        self._tap_thread: threading.Thread | None = None
        self._worker: threading.Thread | None = None
        self._loop: Any = None
        self._tap: Any = None
        self._shots_pending = 0
        self.on_capped: Callable[[], None] | None = None   # called once when the length cap stops listening
        # True while Miri herself is acting on the screen (her osascript/helper events aren't his demonstration)
        self.ignore_if: Callable[[], bool] | None = None

    # -- state
    @property
    def recording(self) -> bool:
        """True from start() until stop()/discard() — also after the length cap stopped listening (still unsaved)."""
        return self._take is not None

    def status(self) -> dict[str, Any]:
        with self._lock:
            if not self._take:
                return {"recording": False}
            return {"recording": True, "steps": len(self._builder.steps) if self._builder else 0,
                    "seconds": round(time.monotonic() - self._take["t0"]), "capped": self._take["capped"],
                    "path": str(self._take["dir"])}

    # -- start / stop
    def start(self) -> dict[str, Any]:
        with self._lock:
            if self._take:
                return {"ok": False, "error": "אני כבר מסתכלת. תגיד 'סיימתי' כשתסיים."}
            try:
                import Quartz
                if hasattr(Quartz, "CGPreflightListenEventAccess") and not Quartz.CGPreflightListenEventAccess():
                    try:
                        Quartz.CGRequestListenEventAccess()  # shows the system prompt / adds Miri to the list
                    except Exception:
                        pass
                    return {"ok": False, "error": PERMISSION_ERROR, "permission": "input_monitoring"}
            except Exception as e:
                return {"ok": False, "error": f"אין לי גישה לאירועי המקלדת והעכבר במק הזה ({str(e)[:80]})"}
            stamp = time.strftime("%Y%m%d-%H%M%S")
            folder = RECORDINGS_DIR / stamp
            i = 1
            while folder.exists():
                i += 1
                folder = RECORDINGS_DIR / f"{stamp}-{i}"
            folder.mkdir(parents=True, exist_ok=True)
            self._builder = StepBuilder()
            self._q = queue.Queue()
            self._take = {"dir": folder, "t0": time.monotonic(), "started": time.time(), "capped": False,
                          "last_shot": 0.0, "shot_n": 0, "app": focused_app()[1], "names": ax_trusted(),
                          "secure_cache": (0.0, False)}
            ready = threading.Event()
            result: dict[str, Any] = {}
            self._tap_thread = threading.Thread(target=self._tap_main, args=(ready, result), daemon=True, name="miri-recorder-tap")
            self._tap_thread.start()
            ready.wait(3.0)
            if not result.get("ok"):
                self._halt_tap()
                shutil.rmtree(folder, ignore_errors=True)
                self._take, self._builder = None, None
                return {"ok": False, "error": PERMISSION_ERROR, "permission": "input_monitoring"}
            self._worker = threading.Thread(target=self._work, daemon=True, name="miri-recorder-worker")
            self._worker.start()
            if self._take["app"]:
                self._builder.push({"kind": "app", "app": self._take["app"], "t": 0.0, "start": True})
            return {"ok": True, "path": str(folder), "names": self._take["names"]}

    def stop(self) -> dict[str, Any]:
        take, steps = self._finish()
        if take is None:
            return {"ok": False, "path": "", "steps": 0, "error": "לא הקלטתי כרגע."}
        folder: Path = take["dir"]
        real = [s for s in steps if not s.get("start")]
        if not real:
            shutil.rmtree(folder, ignore_errors=True)
            return {"ok": False, "path": "", "steps": 0, "error": "לא ראיתי שום פעולה. תגיד 'תלמדי ממני' ותנסה שוב."}
        meta = {"started": take["started"], "seconds": round(time.monotonic() - take["t0"]), "capped": take["capped"],
                "names": take["names"], "steps": steps}
        (folder / "steps.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
        (folder / "recording.md").write_text("\n".join(describe_step(s) for s in steps) + "\n", encoding="utf-8")
        return {"ok": True, "path": str(folder), "steps": len(real), "capped": take["capped"]}

    def discard(self) -> dict[str, Any]:
        take, _ = self._finish()
        if take is None:
            return {"ok": False, "error": "לא הקלטתי כרגע."}
        shutil.rmtree(take["dir"], ignore_errors=True)
        return {"ok": True}

    def note(self, text: str) -> None:
        """Something he said while showing ("this name changes every time") — kept as a step."""
        with self._lock:
            if self._builder and self._take and not self._take["capped"]:
                self._builder.say(text)

    def _finish(self) -> tuple[dict[str, Any] | None, list[dict[str, Any]]]:
        with self._lock:
            take = self._take
            if take is None:
                return None, []
        self._halt_tap()
        self._q.put(None)
        if self._worker and self._worker is not threading.current_thread():
            self._worker.join(timeout=3)
        deadline = time.monotonic() + 3
        while self._shots_pending > 0 and time.monotonic() < deadline:
            time.sleep(0.05)
        with self._lock:
            steps = self._builder.finish() if self._builder else []
            self._take, self._builder = None, None
        return take, steps

    # -- event tap
    def _tap_main(self, ready: threading.Event, result: dict[str, Any]) -> None:
        try:
            import Quartz
            types = (Quartz.kCGEventLeftMouseDown, Quartz.kCGEventLeftMouseUp, Quartz.kCGEventRightMouseDown,
                     Quartz.kCGEventRightMouseUp, Quartz.kCGEventOtherMouseDown, Quartz.kCGEventOtherMouseUp,
                     Quartz.kCGEventScrollWheel, Quartz.kCGEventKeyDown)
            mask = 0
            for t in types:
                mask |= Quartz.CGEventMaskBit(t)
            tap = Quartz.CGEventTapCreate(Quartz.kCGSessionEventTap, Quartz.kCGHeadInsertEventTap,
                                          Quartz.kCGEventTapOptionListenOnly, mask, self._on_event, None)
            if tap is None:
                result["ok"] = False
                ready.set()
                return
            src = Quartz.CFMachPortCreateRunLoopSource(None, tap, 0)
            loop = Quartz.CFRunLoopGetCurrent()
            Quartz.CFRunLoopAddSource(loop, src, Quartz.kCFRunLoopCommonModes)
            Quartz.CGEventTapEnable(tap, True)
            self._tap, self._loop = tap, loop
            result["ok"] = True
            ready.set()
            Quartz.CFRunLoopRun()
        except Exception as e:
            result["ok"], result["error"] = False, str(e)
            ready.set()

    def _on_event(self, proxy: Any, etype: int, event: Any, refcon: Any) -> Any:
        """Runs on the tap's run loop: copy the few fields we need and hand off; never block, never modify."""
        try:
            import Quartz
            if etype in (Quartz.kCGEventTapDisabledByTimeout, Quartz.kCGEventTapDisabledByUserInput):
                if self._tap is not None:
                    Quartz.CGEventTapEnable(self._tap, True)
                return event
            src_pid = Quartz.CGEventGetIntegerValueField(event, Quartz.kCGEventSourceUnixProcessID)
            if src_pid == os.getpid():
                return event  # Miri's own synthetic clicks/keys are not part of what he showed
            raw: dict[str, Any] = {"type": int(etype), "ts": time.monotonic()}
            if etype == Quartz.kCGEventKeyDown:
                raw["code"] = int(Quartz.CGEventGetIntegerValueField(event, Quartz.kCGKeyboardEventKeycode))
                raw["flags"] = int(Quartz.CGEventGetFlags(event))
                try:
                    _n, chars = Quartz.CGEventKeyboardGetUnicodeString(event, 8, None, None)
                    raw["text"] = str(chars or "")
                except Exception:
                    raw["text"] = ""
            elif etype == Quartz.kCGEventScrollWheel:
                raw["dy"] = int(Quartz.CGEventGetIntegerValueField(event, Quartz.kCGScrollWheelEventDeltaAxis1))
                raw["dx"] = int(Quartz.CGEventGetIntegerValueField(event, Quartz.kCGScrollWheelEventDeltaAxis2))
                p = Quartz.CGEventGetLocation(event)
                raw["x"], raw["y"] = float(p.x), float(p.y)
            else:
                p = Quartz.CGEventGetLocation(event)
                raw["x"], raw["y"] = float(p.x), float(p.y)
                raw["count"] = int(Quartz.CGEventGetIntegerValueField(event, Quartz.kCGMouseEventClickState))
            self._q.put(raw)
        except Exception:
            pass
        return event

    def _halt_tap(self) -> None:
        try:
            import Quartz
            if self._tap is not None:
                Quartz.CGEventTapEnable(self._tap, False)
                Quartz.CFMachPortInvalidate(self._tap)
            if self._loop is not None:
                Quartz.CFRunLoopStop(self._loop)
        except Exception:
            pass
        self._tap, self._loop = None, None
        if self._tap_thread and self._tap_thread is not threading.current_thread():
            self._tap_thread.join(timeout=2)
        self._tap_thread = None

    # -- worker: raw events → steps
    def _work(self) -> None:
        import Quartz
        down_types = {Quartz.kCGEventLeftMouseDown: "left", Quartz.kCGEventRightMouseDown: "right",
                      Quartz.kCGEventOtherMouseDown: "middle"}
        up_types = {Quartz.kCGEventLeftMouseUp, Quartz.kCGEventRightMouseUp, Quartz.kCGEventOtherMouseUp}
        last_poll = 0.0
        while True:
            try:
                raw = self._q.get(timeout=0.5)
            except queue.Empty:
                raw = False
            if raw is None:
                return
            take, b = self._take, self._builder
            if take is None or b is None:
                return
            try:
                if raw is not False and self.ignore_if is not None and self.ignore_if():
                    continue
            except Exception:
                pass
            try:
                now = time.monotonic()
                if now - last_poll > 0.4:
                    last_poll = now
                    pid, name = focused_app()
                    if pid and pid != os.getpid():
                        with self._lock:
                            st = b.app_switch(name)
                        if st:
                            take["secure_cache"] = (0.0, False)
                            self._maybe_shot(st, name, [])
                if raw is False:
                    pass
                elif raw["type"] in down_types:
                    el = element_at(raw["x"], raw["y"])
                    if el["pid"] == os.getpid():
                        continue  # a click on Miri's own bubble/window
                    take["secure_cache"] = (0.0, False)
                    with self._lock:
                        st = b.mouse_down(raw["x"], raw["y"], down_types[raw["type"]], raw.get("count", 1), el["app"],
                                          el["role"], el["label"], el["window"], el["secure"])
                    if st and st.get("kind") in ("click", "right-click"):
                        self._maybe_shot(st, el["app"], [{"role": el["role"], "label": el["label"]}])
                elif raw["type"] in up_types:
                    with self._lock:
                        b.mouse_up(raw["x"], raw["y"])
                elif raw["type"] == Quartz.kCGEventScrollWheel:
                    with self._lock:
                        b.scroll(raw["dy"], raw["dx"], raw["x"], raw["y"], focused_app()[1])
                elif raw["type"] == Quartz.kCGEventKeyDown:
                    pid, app = focused_app()
                    if pid == os.getpid():
                        continue  # typing into Miri's own window
                    with self._lock:
                        b.key(raw["code"], raw["flags"], raw.get("text", ""), app, self._secure_now(take))
            except Exception:
                pass
            self._check_caps(take, b)

    def _secure_now(self, take: dict[str, Any]) -> bool:
        t, val = take["secure_cache"]
        if time.monotonic() - t < 0.5:
            return val
        val = focused_is_secure()
        take["secure_cache"] = (time.monotonic(), val)
        return val

    def _check_caps(self, take: dict[str, Any], b: StepBuilder) -> None:
        if take["capped"]:
            return
        if len(b.steps) >= MAX_STEPS or time.monotonic() - take["t0"] >= MAX_SECONDS:
            take["capped"] = True
            threading.Thread(target=self._halt_tap, daemon=True).start()
            cb = self.on_capped
            if cb:
                try:
                    cb()
                except Exception:
                    pass

    # -- screenshots
    def _maybe_shot(self, step: dict[str, Any], app: str, elements: list[dict[str, Any]]) -> None:
        take = self._take
        if take is None or step.get("secure"):
            return
        now = time.monotonic()
        if now - take["last_shot"] < SHOT_EVERY_S or privacy.screenshot_blocked(app, elements):
            return
        take["last_shot"] = now
        take["shot_n"] += 1
        name = f"shot_{take['shot_n']:03d}.jpg"
        path = take["dir"] / name
        self._shots_pending += 1

        def _go() -> None:
            try:
                time.sleep(SHOT_DELAY_S)
                fapp = focused_app()[1] or app
                if focused_is_secure() or privacy.screenshot_blocked(fapp, elements):
                    return
                if take_shot(path):
                    with self._lock:
                        step["shot"] = name
            finally:
                self._shots_pending -= 1

        threading.Thread(target=_go, daemon=True, name="miri-recorder-shot").start()


_singleton: Recorder | None = None
_singleton_lock = threading.Lock()


def get() -> Recorder:
    global _singleton
    with _singleton_lock:
        if _singleton is None:
            _singleton = Recorder()
        return _singleton


# ---------------------------------------------------------------------------------------------- learning


def load_steps(rec: dict[str, Any]) -> tuple[list[dict[str, Any]], Path | None]:
    if isinstance(rec.get("events"), list):
        return rec["events"], Path(rec["path"]) if rec.get("path") else None
    path = Path(rec.get("path") or "")
    f = path / "steps.json"
    if not rec.get("path") or not f.is_file():
        return [], None
    data = json.loads(f.read_text(encoding="utf-8"))
    return (data.get("steps", []) if isinstance(data, dict) else data), path


def _pick_shots(steps: list[dict[str, Any]], folder: Path | None, k: int = 4) -> list[tuple[str, str]]:
    if folder is None:
        return []
    names = [s["shot"] for s in steps if s.get("shot") and (folder / s["shot"]).is_file()]
    if len(names) > k:
        idx = sorted({round(i * (len(names) - 1) / (k - 1)) for i in range(k)})
        names = [names[i] for i in idx]
    import base64
    return [(n, base64.b64encode((folder / n).read_bytes()).decode()) for n in names]


def mechanical_instructions(steps: list[dict[str, Any]]) -> str:
    """No model: a plain numbered list from the steps themselves."""
    out: list[str] = []
    for s in steps:
        kind, app = s.get("kind"), s.get("app", "")
        if s.get("start"):
            continue
        if kind == "app":
            line = f"לפתוח/לעבור לאפליקציה {app}"
        elif kind == "type":
            line = "כאן הוא הקליד סיסמה — לא להקליד בעצמך, לבקש ממנו" if s.get("secure") else f'להקליד "{s.get("text", "")}"'
        elif kind == "key":
            line = f"ללחוץ {s.get('keys', '')}"
        elif kind == "scroll":
            line = f"לגלול {'למטה' if s.get('dy', 0) < 0 else 'למעלה'}"
        elif kind == "say":
            line = f'(הערה שלו: "{s.get("text", "")}")'
        else:
            what = s.get("label") or s.get("role") or "המקום"
            verb = {"double-click": "ללחוץ פעמיים על", "right-click": "ללחוץ קליק ימני על", "drag": "לגרור את"}.get(kind, "ללחוץ על")
            line = f'{verb} "{what}"' + (f" ב-{app}" if app else "") + f" (בערך בנקודה {s.get('x')},{s.get('y')})"
        if out and out[-1] == line:
            continue
        out.append(line)
    return "\n".join(f"{i}. {l}" for i, l in enumerate(out, 1))


LEARN_SYSTEM = """את מירי, עוזרת קולית שמפעילה את המק של המשתמש. הוא הראה לך פעם אחת איך עושים משהו, ואת קיבלת את רשימת
הפעולות שלו (לחיצות עם שם הכפתור מהנגישות, הקלדות, קיצורי מקלדת, מעברי אפליקציה) ועוד כמה צילומי מסך מוקטנים.
כתבי ממנה שגרה שתוכלי לבצע בעצמך בפעם הבאה.
- instructions: צעדים ממוספרים בעברית פשוטה, כל צעד בשורה. תארי מה לוחצים לפי שם הכפתור/התפריט והאפליקציה, לא לפי
  קואורדינטות (אפשר להוסיף נקודה בסוגריים כרמז בלבד). אחדי פעולות מיותרות (לחיצות סרק, גלילות, תיקוני הקלדה).
  טקסט שהוקלד — העתיקי במדויק, אלא אם ברור שהוא משתנה בכל פעם (אז כתבי "לשאול אותו מה להקליד").
  "[סיסמה]" פירושו שהוא הקליד סיסמה: לעולם אל תכתבי סיסמה ואל תנחשי — כתבי "לבקש ממנו להקליד את הסיסמה".
- name: שם קצר לשגרה (2–4 מילים בעברית), בלי המילה "שגרה".
- triggers: 2–4 משפטים קצרים שהוא עשוי להגיד כדי להפעיל אותה (בלשון פנייה אלייך, נקבה: "תפתחי...", "תעשי...").
- summary_he: משפט אחד קצר, בגוף ראשון נקבה, שמתאר מה למדת (לדוגמה: "למדתי לפתוח את דוח המכירות ולשלוח אותו לדנה").
החזירי JSON בלבד."""

LEARN_SCHEMA = {
    "type": "object",
    "properties": {
        "name": {"type": "string"},
        "instructions": {"type": "string"},
        "triggers": {"type": "array", "items": {"type": "string"}},
        "summary_he": {"type": "string"},
    },
    "required": ["name", "instructions", "summary_he"],
}


def _ask_model(text: str, shots: list[tuple[str, str]], name_hint: str) -> dict[str, Any]:
    """One model call; raises when no model is available (learn() then falls back)."""
    from config import settings
    from core import llm
    content: list[dict[str, Any]] = [{"type": "text", "text": (f"השם שהוא ביקש לשגרה: {name_hint}\n\n" if name_hint else "")
                                      + "הפעולות שהוא עשה:\n" + text}]
    for n, b64 in shots:
        content.append({"type": "text", "text": f"צילום {n}:"})
        content.append({"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{b64}"}})
    return llm.json_call(settings.llm_model, LEARN_SYSTEM, content, LEARN_SCHEMA, "routine", max_tokens=1200)


def _clean_name(name: str) -> str:
    name = re.sub(r"[\"'״׳.,!?:]+", " ", name or "")
    name = re.sub(r"^\s*(השגרה|שגרה|שגרת)\s+", "", name)
    return re.sub(r"\s+", " ", name).strip()[:40]


def _triggers_for(name: str, extra: list[str]) -> list[str]:
    base = [f"תריצי את השגרה {name}", f"תריצי שגרה {name}", f"תריצי את {name}", f"תריצי {name}", f"תעשי {name}",
            f"השגרה {name}", f"תפעילי את השגרה {name}", f"תפעילי את {name}", f"שגרה {name}"]
    out: list[str] = []
    for t in list(extra or []) + base:
        t = re.sub(r"[.!?,]+$", "", str(t).strip())
        if t and t.lower() not in [o.lower() for o in out] and t.lower() != name.lower():
            out.append(t)
    return out[:16]


def learn(agent: Any, rec: dict[str, Any], name: str = "") -> dict[str, Any]:
    """Turn a recording (Recorder.stop() result) into a routine saved in Miri's memory."""
    try:
        steps, folder = load_steps(rec or {})
    except Exception as e:
        return {"ok": False, "routine_name": "", "summary_he": "", "error": f"לא הצלחתי לקרוא את ההקלטה ({str(e)[:80]})"}
    steps = [s for s in steps if not s.get("start") or s.get("kind") == "app"]
    if not any(s.get("kind") != "app" for s in steps):
        return {"ok": False, "routine_name": "", "summary_he": "", "error": "ההקלטה ריקה — לא ראיתי פעולות."}

    text = privacy.scrub("\n".join(describe_step(s) for s in steps))
    if len(text) > 16000:
        text = text[:16000] + "\n…(ההמשך נחתך)"
    name = _clean_name(name)
    model_out: dict[str, Any] = {}
    try:
        model_out = _ask_model(text, _pick_shots(steps, folder), name) or {}
    except Exception:
        model_out = {}
    instructions = privacy.scrub(str(model_out.get("instructions") or "").strip())
    used_model = bool(instructions)
    if not used_model:
        instructions = mechanical_instructions(steps)
    instructions = instructions.replace(PASSWORD_MARK, "[סיסמה — לבקש ממנו להקליד]")
    if folder is not None:
        instructions += f"\n\n(נלמד מהקלטה: {folder})"

    memory = getattr(agent, "memory", None)
    existing = set((getattr(memory, "data", {}) or {}).get("routines", {}).keys()) if memory is not None else set()
    final = name or _clean_name(str(model_out.get("name") or ""))
    if not final:
        apps = [s.get("app") for s in steps if s.get("app")]
        final = f"{apps[0]} {time.strftime('%d.%m')}" if apps else f"הקלטה {time.strftime('%d.%m %H:%M')}"
    if not name:  # a name he didn't choose never overwrites an existing routine
        base, i = final, 2
        while final in existing:
            final, i = f"{base} {i}", i + 1
    triggers = _triggers_for(final, [str(t) for t in (model_out.get("triggers") or []) if isinstance(t, str)])

    if memory is None or not hasattr(memory, "save_routine"):
        return {"ok": False, "routine_name": final, "summary_he": "", "error": "אין לי זיכרון לשמור בו את השגרה."}
    res = memory.save_routine(final, instructions, triggers)
    if not res.get("ok"):
        return {"ok": False, "routine_name": final, "summary_he": "", "error": res.get("error", "השמירה נכשלה")}
    try:
        agent._emit("memory_updated", memory=memory.snapshot())
    except Exception:
        pass
    learned = str(model_out.get("summary_he") or "").strip().rstrip(".") if used_model else ""
    summary = (f"{learned}. " if learned else "למדתי. ") + f"שמרתי את זה בשם '{final}'. תגיד 'תריצי את השגרה {final}' כשתרצה."
    return {"ok": True, "routine_name": final, "summary_he": summary, "instructions": instructions,
            "used_model": used_model, "triggers": triggers}


# ---------------------------------------------------------------------------------------------- voice control

_P = r"[\s,.!?״\"'־-]*"
_LEAD = rf"^(?:(?:היי\s+)?מירי{_P})?"
_TAIL = rf"(?:{_P}(?:עכשיו|בבקשה|רגע))*{_P}$"
START_RE = re.compile(
    _LEAD + r"(?:"
    r"(?:תלמדי|למדי|את יכולה ללמוד)\s+ממני(?:\s+משהו)?"
    r"|(?:תסתכלי|תראי|תצפי|צפי|הסתכלי)\s+(?:על\s+)?מה\s+(?:שאני|אני)\s+עושה"
    r"|(?:תסתכלי|תצפי|הסתכלי)\s+עליי?"
    r"|(?:תתחילי|התחילי)\s+(?:להקליט|הקלטה|ללמוד)"
    r"|(?:תקליטי|הקליטי)\s+(?:אותי|מה\s+(?:שאני|אני)\s+עושה)"
    r"|אני\s+(?:אראה|מראה)\s+לך(?:\s+(?:משהו|איך))?"
    r")" + _TAIL)
def _NAME_G(i: int) -> str:
    return rf"(?P<name{i}>[^\n]{{1,40}}?)"
STOP_RE = re.compile(
    _LEAD + r"(?:(?:זהו|אוקיי|טוב|יאללה)" + _P + r")?(?:"
    r"(?:סיימתי|גמרתי|זהו)(?:" + _P + r"(?:תשמרי|שמרי)(?:\s+את\s+זה)?(?:\s+(?:בשם|כ)\s*" + _NAME_G(1) + r")?)?"
    r"|(?:תשמרי|שמרי)\s+(?:את\s+זה|את\s+השגרה)(?:\s+(?:בשם|כ)\s*" + _NAME_G(2) + r")?"
    r"|(?:תשמרי|שמרי)\s+(?:בשם|כ)\s*" + _NAME_G(3) +
    r"|(?:תפסיקי|הפסיקי|תעצרי|עצרי)\s+(?:להקליט|את\s+ההקלטה|הקלטה|להסתכל)"
    r"|(?:סיימתי|זהו)" + _P + r"(?:תקראי|קראי)\s+לזה\s+" + _NAME_G(4) +
    r")" + rf"{_P}$")
CANCEL_RE = re.compile(_LEAD + r"(?:(?:תבטלי|בטלי|תמחקי|מחקי)\s+(?:את\s+)?(?:ה)?הקלטה|(?:עזבי|לא משנה)" + _P + r"(?:אל תשמרי|תבטלי)?)" + rf"{_P}$")


# said loosely, in a short sentence: "תסתכלי מה אני עושה, הנה אני מראה לך, תלמדי."
START_LOOSE_RE = re.compile(
    r"(?:^|[\s,.])(?:תלמדי|למדי)(?:\s+ממני)?" + _P + "$"
    r"|(?:תסתכלי|תראי|תצפי|הסתכלי)\s+(?:על\s+)?מה\s+(?:שאני|אני)\s+עושה"
    r"|(?:הנה\s+)?אני\s+(?:אראה|מראה)\s+לך\s+(?:איך|מה)")


def parse_phrase(text: str, recording: bool) -> tuple[str, str] | None:
    """('start'|'stop'|'cancel'|'already', name) or None. Stop/cancel only count while recording."""
    t = (text or "").strip()
    if not t or len(t) > 120:
        return None
    if START_RE.match(t) or (len(t.split()) <= 12 and START_LOOSE_RE.search(t)):
        return ("already" if recording else "start", "")
    if recording:
        m = STOP_RE.match(t)
        if m:
            found = next((v for k, v in m.groupdict().items() if k.startswith("name") and v), "")
            return "stop", _clean_name(found)
        if CANCEL_RE.match(t):
            return "cancel", ""
    return None


def _say_done(agent: Any, text: str, success: bool, task_id: str | None = None) -> None:
    """Finish through the agent's own path (bubble + speech) when its current task is still ours."""
    cur = (getattr(agent, "task", None) or {}).get("id")
    if hasattr(agent, "_finish_task") and (task_id is None or cur == task_id):
        agent._finish_task(text, success, speak=True)
    else:
        try:
            agent._emit("assistant_message", text=text)
            agent.voice.speak(text)
        except Exception:
            pass


def handle_phrase(agent: Any, text: str) -> bool:
    """Voice control for learning by watching. No model. True when the phrase was ours."""
    rec = get()
    parsed = parse_phrase(text, rec.recording)
    if parsed is None:
        return False
    action, name = parsed
    task = getattr(agent, "task", None)
    if hasattr(agent, "_new_task") and (task is None or task.get("request") != text or task.get("ended")):
        agent._new_task(text)

    if action == "already":
        _say_done(agent, "אני כבר מסתכלת. תגיד 'סיימתי' כשתסיים.", True)
        return True
    if action == "start":
        rec.ignore_if = lambda: getattr(agent, "state", "") in ("acting", "reviewing")
        res = rec.start()
        if res.get("ok"):
            try:
                agent._emit("recording", recording=True, path=res.get("path", ""))
            except Exception:
                pass
            extra = "" if res.get("names", True) else " (בלי הרשאת נגישות לא אראה שמות של כפתורים.)"
            _say_done(agent, "מסתכלת. תעשה את זה פעם אחת, ותגיד 'סיימתי' כשתסיים." + extra, True)
        else:
            _say_done(agent, res.get("error", "לא הצלחתי להתחיל להסתכל."), False)
        return True
    if action == "cancel":
        rec.discard()
        try:
            agent._emit("recording", recording=False)
        except Exception:
            pass
        _say_done(agent, "בסדר, לא שמרתי.", True)
        return True

    # stop + learn: stopping is quick; learning (a model call) runs off to the side
    res = rec.stop()
    try:
        agent._emit("recording", recording=False, steps=res.get("steps", 0))
    except Exception:
        pass
    if not res.get("ok"):
        _say_done(agent, res.get("error", "לא ראיתי שום פעולה."), False)
        return True
    task_id = (getattr(agent, "task", None) or {}).get("id")
    try:
        agent._set_state("thinking")
        agent._emit("status", message=f"לומדת את מה שעשית ({res['steps']} צעדים)…")
    except Exception:
        pass

    def _go() -> None:
        try:
            out = learn(agent, res, name)
        except Exception as e:
            out = {"ok": False, "error": f"משהו השתבש בלמידה ({str(e)[:80]})"}
        if out.get("ok"):
            _say_done(agent, out["summary_he"], True, task_id)
        else:
            _say_done(agent, out.get("error") or "לא הצלחתי לשמור את זה.", False, task_id)

    threading.Thread(target=_go, daemon=True, name="miri-recorder-learn").start()
    return True
