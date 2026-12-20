"""System status and control: battery, Wi-Fi, dark mode, lock, timers, notifications, web reading."""

from __future__ import annotations

import html
import re
import shutil
import ssl
import subprocess
import threading
import time
import urllib.request
from typing import Any, Callable


def _ssl_context() -> ssl.SSLContext:
    # python.org builds of Python on macOS ship without system CA roots; use certifi when present.
    try:
        import certifi

        return ssl.create_default_context(cafile=certifi.where())
    except Exception:
        return ssl.create_default_context()


_SSL = _ssl_context()


def _run(cmd: list[str], timeout: int = 10) -> str:
    try:
        return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout).stdout.strip()
    except Exception:
        return ""


def _osa(script: str, timeout: int = 10) -> tuple[bool, str, str]:
    try:
        p = subprocess.run(["osascript", "-e", script], capture_output=True, text=True, timeout=timeout)
        return p.returncode == 0, p.stdout.strip(), p.stderr.strip()
    except Exception as e:
        return False, "", str(e)


class SystemTool:
    def __init__(self) -> None:
        self._timers: dict[str, dict[str, Any]] = {}
        self.on_timer: Callable[[str], None] | None = None

    def info(self) -> dict[str, Any]:
        batt = _run(["pmset", "-g", "batt"])
        m = re.search(r"(\d+)%;\s*([\w ]+);", batt)
        total, used, free = shutil.disk_usage("/")
        wifi_raw = _run(["networksetup", "-getairportnetwork", "en0"])
        wifi = wifi_raw.replace("Current Wi-Fi Network: ", "") if "Current Wi-Fi Network" in wifi_raw else ""
        load = _run(["sysctl", "-n", "vm.loadavg"])
        vol_ok, vol, _ = _osa("output volume of (get volume settings)")
        dark_ok, dark, _ = _osa('tell application "System Events" to tell appearance preferences to get dark mode')
        return {
            "ok": True,
            "time": time.strftime("%A %d/%m/%Y %H:%M"),
            "battery": f"{m.group(1)}% ({m.group(2).strip()})" if m else "אין סוללה / לא ידוע",
            "disk_free": f"{free / 1e9:.0f}GB פנויים מתוך {total / 1e9:.0f}GB",
            "wifi": wifi or "לא ידוע (macOS מסתיר את שם הרשת)",
            "cpu_load": load,
            "volume": vol if vol_ok else "",
            "dark_mode": dark == "true" if dark_ok else None,
            "macos": _run(["sw_vers", "-productVersion"]),
        }

    def dark_mode(self, enabled: bool | None = None) -> dict[str, Any]:
        value = "not dark mode" if enabled is None else ("true" if enabled else "false")
        ok, _, err = _osa(f'tell application "System Events" to tell appearance preferences to set dark mode to {value}')
        return {"ok": ok, "stdout": "מצב התצוגה עודכן" if ok else "", "error": err}

    def lock_screen(self) -> dict[str, Any]:
        ok, _, err = _osa('tell application "System Events" to keystroke "q" using {control down, command down}')
        return {"ok": ok, "stdout": "המסך ננעל" if ok else "", "error": err}

    def sleep_display(self) -> dict[str, Any]:
        p = subprocess.run(["pmset", "displaysleepnow"], capture_output=True, text=True)
        return {"ok": p.returncode == 0, "stdout": "המסך כבה"}

    def wifi(self, enabled: bool) -> dict[str, Any]:
        p = subprocess.run(["networksetup", "-setairportpower", "en0", "on" if enabled else "off"], capture_output=True, text=True)
        return {"ok": p.returncode == 0, "stdout": f"Wi-Fi {'הופעל' if enabled else 'כובה'}", "error": p.stderr.strip()}

    def notify(self, title: str, message: str) -> dict[str, Any]:
        t = str(title).replace('"', '\\"')
        m = str(message).replace('"', '\\"')
        ok, _, err = _osa(f'display notification "{m}" with title "{t}" sound name "Glass"')
        return {"ok": ok, "stdout": "נשלחה התראה", "error": err}

    def set_timer(self, seconds: int, label: str = "טיימר") -> dict[str, Any]:
        sec = max(1, min(24 * 3600, int(seconds)))
        tid = f"t{int(time.time() * 1000) % 100000}"
        cancel = threading.Event()

        def _fire() -> None:
            if cancel.wait(sec):
                return
            self._timers.pop(tid, None)
            self.notify("מירי — טיימר", f"{label}: הזמן עבר!")
            subprocess.Popen(["afplay", "/System/Library/Sounds/Glass.aiff"])
            if self.on_timer:
                self.on_timer(f"{label}: הזמן עבר")

        self._timers[tid] = {"label": label, "ends": time.time() + sec, "cancel": cancel}
        threading.Thread(target=_fire, daemon=True).start()
        mins, s = divmod(sec, 60)
        return {"ok": True, "id": tid, "stdout": f"הופעל טיימר '{label}' ל-{mins} דקות ו-{s} שניות"}

    def list_timers(self) -> dict[str, Any]:
        now = time.time()
        return {"ok": True, "timers": [{"id": k, "label": v["label"], "seconds_left": int(v["ends"] - now)} for k, v in self._timers.items()]}

    def cancel_timer(self, timer_id: str = "") -> dict[str, Any]:
        ids = [timer_id] if timer_id else list(self._timers)
        for i in ids:
            t = self._timers.pop(i, None)
            if t:
                t["cancel"].set()
        return {"ok": True, "stdout": f"בוטלו {len(ids)} טיימרים"}

    def web_read(self, url: str, max_chars: int = 6000) -> dict[str, Any]:
        """Fetch a public web page and return readable text (read-only, no cookies, no forms)."""
        if not url.startswith(("http://", "https://")):
            url = "https://" + url
        if re.match(r"https?://(localhost|127\.|10\.|192\.168\.|169\.254\.|172\.(1[6-9]|2\d|3[01])\.)", url):
            return {"ok": False, "error": "קריאת כתובות ברשת המקומית חסומה"}
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (Macintosh) Miri/1.0", "Accept-Language": "he,en;q=0.8"})
            with urllib.request.urlopen(req, timeout=15, context=_SSL) as resp:
                raw = resp.read(2_000_000).decode(resp.headers.get_content_charset() or "utf-8", errors="replace")
        except Exception as e:
            return {"ok": False, "error": f"שגיאה בטעינת הדף: {e}"}
        title_m = re.search(r"<title[^>]*>(.*?)</title>", raw, re.S | re.I)
        body = re.sub(r"<(script|style|noscript|svg|head)[^>]*>.*?</\1>", " ", raw, flags=re.S | re.I)
        body = re.sub(r"<br\s*/?>|</(p|div|li|h\d|tr)>", "\n", body, flags=re.I)
        body = html.unescape(re.sub(r"<[^>]+>", " ", body))
        body = re.sub(r"[ \t]+", " ", body)
        body = re.sub(r"\n\s*\n+", "\n", body).strip()
        return {"ok": True, "url": url, "title": html.unescape(title_m.group(1).strip()) if title_m else "", "text": body[:max_chars], "truncated": len(body) > max_chars}
