"""Voice lab — a tiny local page for recording test sentences for Miri.

    python3 tests/voicelab/lab.py            → opens http://127.0.0.1:8766

The browser records, converts to 16 kHz mono WAV, and posts it here; we compress it to AAC (.m4a, ~3 KB/s)
with macOS's own afconvert and keep it in ~/.miri/voicelab/recordings. tests/voicelab/run.py then replays
every recording through Whisper → speaker check → Miri's brain (tools stubbed) and writes a report.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import tempfile
import threading
import time
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

HERE = Path(__file__).resolve().parent
LAB = Path(os.getenv("MIRI_VOICELAB", str(Path.home() / ".miri" / "voicelab")))
REC = LAB / "recordings"
MANIFEST = LAB / "manifest.json"
PORT = 8766
HOSTS = {f"127.0.0.1:{PORT}", f"localhost:{PORT}"}
CONDS = {"near": "קרוב", "far": "רחוק", "noise": "עם רעש"}
KEY_RE = re.compile(r"^[A-Za-z0-9-]{1,40}$")
LOCK = threading.Lock()

REC.mkdir(parents=True, exist_ok=True)


def load_manifest() -> dict:
    try:
        return json.loads(MANIFEST.read_text(encoding="utf-8"))
    except Exception:
        return {}


def save_manifest(m: dict) -> None:
    tmp = MANIFEST.with_suffix(".tmp")
    tmp.write_text(json.dumps(m, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(MANIFEST)


def sentences() -> list[dict]:
    base = json.loads((HERE / "sentences.json").read_text(encoding="utf-8"))
    extra = load_manifest().get("_free", [])
    return base + extra


class H(BaseHTTPRequestHandler):
    def log_message(self, *a):  # quiet
        pass

    def _guard(self) -> bool:
        if self.headers.get("Host", "") not in HOSTS:
            self.send_error(403)
            return False
        origin = self.headers.get("Origin")
        if self.command != "GET" and origin and origin.removeprefix("http://") not in HOSTS:
            self.send_error(403)  # other web pages can't write into the lab
            return False
        return True

    def _send(self, code: int, body: bytes, ctype: str) -> None:
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _json(self, obj, code: int = 200) -> None:
        self._send(code, json.dumps(obj, ensure_ascii=False).encode(), "application/json; charset=utf-8")

    def do_GET(self):
        if not self._guard():
            return
        u = urlparse(self.path)
        if u.path == "/":
            return self._send(200, (HERE / "lab.html").read_bytes(), "text/html; charset=utf-8")
        if u.path == "/api/state":
            m = load_manifest()
            recs = {k: v for k, v in m.items() if not k.startswith("_")}
            return self._json({"sentences": sentences(), "recordings": recs, "conds": CONDS})
        if u.path.startswith("/audio/"):
            name = u.path.removeprefix("/audio/")
            if not re.fullmatch(r"[A-Za-z0-9_-]+\.m4a", name) or not (REC / name).exists():
                return self.send_error(404)
            return self._send(200, (REC / name).read_bytes(), "audio/mp4")
        self.send_error(404)

    def do_POST(self):
        if not self._guard():
            return
        u = urlparse(self.path)
        q = {k: v[0] for k, v in parse_qs(u.query).items()}
        n = int(self.headers.get("Content-Length") or 0)
        if n > 8_000_000:
            return self.send_error(413)
        body = self.rfile.read(n)

        if u.path == "/api/save":
            sid, cond = q.get("id", ""), q.get("cond", "near")
            if not KEY_RE.match(sid) or cond not in CONDS or body[:4] != b"RIFF":
                return self._json({"ok": False, "error": "bad request"}, 400)
            key = f"{sid}_{cond}"
            out = REC / f"{key}.m4a"
            with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as f:
                f.write(body)
                wav = f.name
            try:
                r = subprocess.run(["afconvert", wav, "-o", str(out), "-f", "m4af", "-d", "aac", "-b", "24000", "-c", "1"],
                                   capture_output=True, text=True, timeout=30)
            finally:
                Path(wav).unlink(missing_ok=True)
            if r.returncode != 0:
                return self._json({"ok": False, "error": r.stderr[:200]}, 500)
            seconds = (len(body) - 44) / 32000
            text = next((s["text"] for s in sentences() if s["id"] == sid), "")
            with LOCK:
                m = load_manifest()
                m[key] = {"id": sid, "cond": cond, "text": text, "file": out.name, "seconds": round(seconds, 2),
                          "bytes": out.stat().st_size, "at": time.strftime("%Y-%m-%d %H:%M:%S")}
                save_manifest(m)
            return self._json({"ok": True, "rec": m[key]})

        if u.path == "/api/delete":
            key = q.get("key", "")
            if not re.fullmatch(r"[A-Za-z0-9-]+_(near|far|noise)", key):
                return self._json({"ok": False}, 400)
            with LOCK:
                m = load_manifest()
                m.pop(key, None)
                save_manifest(m)
            (REC / f"{key}.m4a").unlink(missing_ok=True)
            return self._json({"ok": True})

        if u.path == "/api/free":  # the user's own sentence, added to the list
            try:
                text = str(json.loads(body or b"{}").get("text", "")).strip()[:300]
            except Exception:
                text = ""
            if not text:
                return self._json({"ok": False}, 400)
            with LOCK:
                m = load_manifest()
                free = m.setdefault("_free", [])
                sid = f"free-{len(free) + 1:03d}"
                free.append({"id": sid, "cat": "משפטים שלי", "text": text, "expect": {}})
                save_manifest(m)
            return self._json({"ok": True, "id": sid})

        self.send_error(404)


def main() -> None:
    srv = ThreadingHTTPServer(("127.0.0.1", PORT), H)
    url = f"http://127.0.0.1:{PORT}/"
    print(f"מעבדת קול: {url}  (הקלטות: {REC})  — Ctrl+C לסגירה")
    if "--no-open" not in sys.argv:
        threading.Timer(0.5, lambda: webbrowser.open(url)).start()
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
