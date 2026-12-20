"""macOS Application, Window, System & Finder control tool."""

from __future__ import annotations

import os
import subprocess
from typing import Any

from AppKit import NSWorkspace


def _osascript(script: str, timeout: int = 10) -> tuple[bool, str, str]:
    try:
        proc = subprocess.run(["osascript", "-e", script], capture_output=True, text=True, timeout=timeout)
        return proc.returncode == 0, (proc.stdout or "").strip(), (proc.stderr or "").strip()
    except Exception as e:
        return False, "", str(e)


class AppsTool:
    def get_frontmost_app(self) -> dict[str, Any]:
        ws = NSWorkspace.sharedWorkspace()
        app = ws.frontmostApplication()
        if not app:
            return {"name": "", "bundle_id": "", "pid": 0}
        return {
            "name": str(app.localizedName() or ""),
            "bundle_id": str(app.bundleIdentifier() or ""),
            "pid": int(app.processIdentifier()),
        }

    def list_running_apps(self) -> dict[str, Any]:
        ws = NSWorkspace.sharedWorkspace()
        apps = []
        for a in ws.runningApplications():
            # activationPolicy() == 0 means regular GUI app
            if a.activationPolicy() == 0:
                apps.append({
                    "name": str(a.localizedName() or ""),
                    "bundle_id": str(a.bundleIdentifier() or ""),
                    "pid": int(a.processIdentifier()),
                    "active": bool(a.isActive()),
                })
        return {"ok": True, "apps": apps}

    def list_installed_apps(self) -> dict[str, Any]:
        names: set[str] = set()
        for folder in ("/Applications", "/System/Applications", os.path.expanduser("~/Applications")):
            if os.path.isdir(folder):
                for entry in os.listdir(folder):
                    if entry.endswith(".app"):
                        names.add(entry[:-4])
        return {"ok": True, "apps": sorted(names)}

    def resolve_app_name(self, app_name: str) -> str:
        """Map a spoken/approximate name ("word", "וורד", "vscode") to an installed app name."""
        import difflib

        from core.router import APP_ALIASES

        raw = app_name.strip()
        alias = APP_ALIASES.get(raw.lower())
        if alias:
            return alias
        installed = self.list_installed_apps()["apps"]
        low = {a.lower(): a for a in installed}
        if raw.lower() in low:
            return low[raw.lower()]
        contains = [a for a in installed if raw.lower() in a.lower()]
        if contains:
            return min(contains, key=len)
        close = difflib.get_close_matches(raw.lower(), list(low), n=1, cutoff=0.6)
        return low[close[0]] if close else raw

    @staticmethod
    def _wait_front(name: str, limit: float = 2.0) -> bool:
        import time
        from AppKit import NSWorkspace
        ws = NSWorkspace.sharedWorkspace()
        want = name.lower().removesuffix(".app")
        def match(a) -> bool:
            return a is not None and want in {str(a.localizedName() or "").lower(), str((a.bundleURL().lastPathComponent() if a.bundleURL() else "") or "").lower().removesuffix(".app")}
        end = time.time() + limit
        nudged = False
        while time.time() < end:
            if match(ws.frontmostApplication()):
                return True
            if not nudged and time.time() > end - limit + 0.3:
                for a in ws.runningApplications():
                    if match(a):
                        from tools.registry import _bring_forward
                        _bring_forward(a)
                        nudged = True
                        break
            time.sleep(0.05)
        return False

    def open_app(self, app_name: str) -> dict[str, Any]:
        name = self.resolve_app_name(app_name)
        try:
            proc = subprocess.run(["open", "-a", name], capture_output=True, text=True, timeout=10)
            if proc.returncode == 0:
                # `open -a` returns before the app is in front; keys sent now would land in the old app
                front = self._wait_front(name)
                if front:
                    return {"ok": True, "app": name, "stdout": f"נפתחה האפליקציה {name}"}
                return {"ok": True, "app": name, "stdout": f"נפתחה האפליקציה {name}, אבל היא עדיין לא בחזית — הסתכלי על המסך לפני הקלדה"}
            return {"ok": False, "error": proc.stderr.strip() or f"לא ניתן לפתוח את {app_name}"}
        except Exception as e:
            return {"ok": False, "error": str(e)}

    def quit_app(self, app_name: str) -> dict[str, Any]:
        app_name = self.resolve_app_name(app_name)
        safe = app_name.replace('"', '\\"')
        ok, out, err = _osascript(f'tell application "{safe}" to quit')
        return {"ok": ok, "stdout": out or f"נסגרה האפליקציה {app_name}", "error": err if not ok else ""}

    def list_windows(self) -> dict[str, Any]:
        script = '''
        tell application "System Events"
            set out to ""
            repeat with p in (every application process whose visible is true)
                set pName to name of p
                try
                    repeat with w in windows of p
                        set wTitle to name of w
                        set out to out & pName & "|||" & wTitle & linefeed
                    end repeat
                end try
            end repeat
            return out
        end tell
        '''
        ok, out, err = _osascript(script, timeout=6)
        if not ok:
            return {"ok": False, "windows": [], "error": err}
        windows = []
        for line in out.splitlines():
            parts = line.split("|||", 1)
            if len(parts) == 2:
                windows.append({"app": parts[0].strip(), "title": parts[1].strip()})
        return {"ok": True, "windows": windows}

    def arrange_window(self, layout: str, app_name: str | None = None) -> dict[str, Any]:
        """layout: left | right | maximize | center | minimize"""
        if app_name:
            self.open_app(app_name)
        lay = layout.lower().strip()
        if lay == "minimize":
            script = '''
            tell application "System Events"
                set frontApp to first application process whose frontmost is true
                try
                    set value of attribute "AXMinimized" of window 1 of frontApp to true
                end try
            end tell
            '''
            ok, _, err = _osascript(script)
            return {"ok": ok, "stdout": "החלון ממוזער" if ok else "", "error": err}

        script = f'''
        tell application "Finder"
            set screenBounds to bounds of window of desktop
        end tell
        set sw to item 3 of screenBounds
        set sh to item 4 of screenBounds
        set menuH to 25
        if "{lay}" is "left" then
            set pos to {{0, menuH}}
            set sz to {{sw / 2, sh - menuH}}
        else if "{lay}" is "right" then
            set pos to {{sw / 2, menuH}}
            set sz to {{sw / 2, sh - menuH}}
        else if "{lay}" is "center" then
            set pos to {{sw * 0.15, menuH + sh * 0.08}}
            set sz to {{sw * 0.7, sh * 0.8}}
        else
            set pos to {{0, menuH}}
            set sz to {{sw, sh - menuH}}
        end if
        tell application "System Events"
            set frontApp to first application process whose frontmost is true
            tell window 1 of frontApp
                set position to pos
                set size to sz
            end tell
        end tell
        '''
        ok, _, err = _osascript(script)
        return {"ok": ok, "layout": lay, "stdout": f"סודר חלון ({lay})" if ok else "", "error": err if not ok else ""}

    def open_path(self, path: str) -> dict[str, Any]:
        expanded = os.path.expanduser(path)
        proc = subprocess.run(["open", expanded], capture_output=True, text=True, timeout=10)
        return {"ok": proc.returncode == 0, "stdout": f"נפתח {expanded}" if proc.returncode == 0 else "", "error": proc.stderr.strip()}

    def spotlight_search(self, query: str, limit: int = 15) -> dict[str, Any]:
        try:
            proc = subprocess.run(["mdfind", query], capture_output=True, text=True, timeout=10)
            lines = [l for l in proc.stdout.splitlines() if l.strip()][:limit]
            return {"ok": proc.returncode == 0, "results": lines, "count": len(lines)}
        except Exception as e:
            return {"ok": False, "error": str(e)}

    def set_volume(self, level: int | None = None, change: int | None = None) -> dict[str, Any]:
        if level is None:
            ok, out, err = _osascript("output volume of (get volume settings)")
            if not ok:
                return {"ok": False, "error": err}
            try:
                current = int(str(out).strip())
            except ValueError:
                current = 50
            level = current + int(change or 0)
        lvl = max(0, min(100, int(level)))
        ok, _, err = _osascript(f"set volume output volume {lvl}")
        return {"ok": ok, "volume": lvl, "error": err if not ok else ""}

    def get_clipboard(self) -> dict[str, Any]:
        proc = subprocess.run(["pbpaste"], capture_output=True, text=True, timeout=5)
        return {"ok": True, "text": proc.stdout[:4000]}

    def set_clipboard(self, text: str) -> dict[str, Any]:
        proc = subprocess.run(["pbcopy"], input=text, text=True, capture_output=True, timeout=5)
        return {"ok": proc.returncode == 0, "stdout": "הטקסט הועתק ללוח"}

    def notify(self, title: str, message: str) -> dict[str, Any]:
        t = title.replace('"', '\\"')
        m = message.replace('"', '\\"')
        ok, _, err = _osascript(f'display notification "{m}" with title "{t}"')
        return {"ok": ok, "error": err if not ok else ""}
