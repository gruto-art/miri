"""Look for a newer Miri on GitHub releases, and fetch its .dmg when asked.

Nothing is installed silently: download() saves the .dmg to ~/Downloads and the user opens it.
No account, no token, and nothing about the user is sent — only a generic User-Agent.
"""

from __future__ import annotations

import json
import re
import ssl
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

from core.version import __version__

TIMEOUT = 5.0
USER_AGENT = "Miri-updater"
API = "https://api.github.com/repos/{repo}/releases/latest"


def _ssl_context() -> ssl.SSLContext:
    try:
        import certifi  # optional, fixes python.org builds without system certificates

        return ssl.create_default_context(cafile=certifi.where())
    except Exception:
        return ssl.create_default_context()


def _parse(v: str) -> tuple[int, ...]:
    nums = re.findall(r"\d+", (v or "").lstrip("vV").split("-")[0])
    return tuple(int(n) for n in nums[:4]) or (0,)


def _repo() -> str:
    try:
        from config import settings

        return (settings.update_repo or "").strip().strip("/")
    except Exception:
        return ""


def check() -> dict[str, Any]:
    """{ok, current, latest, newer, url, notes} — never raises."""
    current = __version__
    repo = _repo()
    if not repo or not re.fullmatch(r"[\w.-]+/[\w.-]+", repo):
        return {"ok": False, "current": current, "error": "לא הוגדר מאגר עדכונים"}
    try:
        req = urllib.request.Request(
            API.format(repo=repo),
            headers={"User-Agent": USER_AGENT, "Accept": "application/vnd.github+json"},
        )
        with urllib.request.urlopen(req, timeout=TIMEOUT, context=_ssl_context()) as r:
            data = json.loads(r.read().decode("utf-8", "replace"))
        latest = str(data.get("tag_name") or data.get("name") or "").lstrip("vV")
        dmg = next(
            (a.get("browser_download_url", "") for a in data.get("assets") or []
             if str(a.get("name", "")).lower().endswith(".dmg")),
            "",
        )
        return {
            "ok": True,
            "current": current,
            "latest": latest,
            "newer": bool(latest) and _parse(latest) > _parse(current),
            "url": dmg or str(data.get("html_url") or ""),
            "notes": str(data.get("body") or "")[:4000],
        }
    except urllib.error.HTTPError as e:
        msg = "אין עדיין גרסה במאגר" if e.code == 404 else f"שגיאת GitHub {e.code}"
        return {"ok": False, "current": current, "error": msg}
    except Exception as e:
        return {"ok": False, "current": current, "error": f"לא הצלחתי לבדוק עדכונים: {str(e)[:120]}"}


def download(url: str) -> dict[str, Any]:
    """Save a release .dmg into ~/Downloads. {ok, path} — never raises, never installs."""
    try:
        if not url or not url.startswith("https://") or not url.lower().split("?")[0].endswith(".dmg"):
            return {"ok": False, "error": "כתובת ההורדה אינה קובץ ‎.dmg"}
        name = re.sub(r"[^\w.\-]", "_", url.split("?")[0].rsplit("/", 1)[-1]) or "Miri.dmg"
        dest_dir = Path.home() / "Downloads"
        dest_dir.mkdir(parents=True, exist_ok=True)
        dest = dest_dir / name
        part = dest.with_suffix(dest.suffix + ".part")
        req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
        with urllib.request.urlopen(req, timeout=TIMEOUT * 6, context=_ssl_context()) as r, open(part, "wb") as f:
            while True:
                chunk = r.read(1 << 16)
                if not chunk:
                    break
                f.write(chunk)
        part.replace(dest)
        return {"ok": True, "path": str(dest)}
    except Exception as e:
        return {"ok": False, "error": f"ההורדה נכשלה: {str(e)[:120]}"}


if __name__ == "__main__":
    print(json.dumps(check(), ensure_ascii=False, indent=2))
