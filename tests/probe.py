"""Behaviour probe for Miri: run real requests through the real brain, with every tool stubbed.

The router, the models, the agent loop and the safety policy are all real. Nothing touches the Mac:
ToolRegistry.execute is replaced by a recorder that returns plausible fake results, voice is muted,
and memory lives in a throw-away MIRI_HOME.

    python3 tests/probe.py cases.json out.json [--parallel 3]

cases.json: [{"id": "A01", "text": "...", "replies": ["כן"], "autonomy": "balanced", "expect": "..."}]
  replies  — what the "user" answers, in order, whenever Miri asks to confirm or asks a question.
             When they run out: "כן" for confirmations, "תחליטי את" for questions.
"""

from __future__ import annotations

import json
import os
import sys
import tempfile
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

os.environ["MIRI_HOME"] = tempfile.mkdtemp(prefix="miri-probe-")
os.environ["MIRI_WAKE_WORD"] = "0"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from config import DATA_DIR, settings  # noqa: E402

# The map is read-only data: give the probe a copy of the real one so atlas_* tools run for real.
_real_atlas = Path.home() / ".miri" / "atlas.db"
if _real_atlas.exists():
    import shutil
    shutil.copy(_real_atlas, DATA_DIR / "atlas.db")

settings.tts_enabled = False
settings.category_policy = {}

from core.agent import MiriAgent  # noqa: E402

FAKE_CTX = {
    "frontmost_app": "Finder",
    "running_apps": ["Finder", "Google Chrome", "WhatsApp", "Spotify", "Notes"],
    "browser_active_tab": {"browser": "Google Chrome", "title": "Google", "url": "https://www.google.com"},
    "terminal_cwd": str(Path.home()),
    "screen_size": {"width": 1440, "height": 900},
}

FAKE_SCREEN = (
    "[1] button 'Search' (700,80)\n[2] text field 'Search or type URL' (500,80)\n[3] link 'Gmail' (1200,40)\n"
    "[4] button 'Send' (900,820)\n[5] text field 'Type a message' (700,820)\n[6] menu 'File' (60,10)"
)


def fake_result(tool: str, args: dict) -> dict:
    if tool == "screen_observe":
        return {"ok": True, "app": "Google Chrome", "elements": FAKE_SCREEN, "note": "(stub) screen"}
    if tool in ("fs_list", "fs_search", "fs_find"):
        return {"ok": True, "items": ["~/Downloads/report.pdf", "~/Downloads/photo1.jpg", "~/Downloads/old_invoice.pdf"]}
    if tool in ("fs_read", "browser_read_page", "web_read"):
        return {"ok": True, "text": "(stub) תוכן לדוגמה: 24 מעלות, שמשי. כותרות: מבזק חדשות לדוגמה."}
    if tool.startswith("calendar") or tool.startswith("reminders") or tool.startswith("notes"):
        return {"ok": True, "items": [], "stdout": "(stub) בוצע"}
    if tool == "contacts_find":
        q = str(args.get("query") or args.get("name") or "")
        return {"ok": True, "contacts": [{"name": q or "דני", "phone": "+972500000000"}]}
    if tool == "system_info":
        return {"ok": True, "battery": "78%", "wifi": "Home", "volume": 40}
    return {"ok": True, "stdout": "(stub) בוצע", "result": "ok"}


def run_case(case: dict, timeout: float = 150.0) -> dict:
    settings.autonomy = case.get("autonomy", "balanced")
    agent = MiriAgent()
    agent.voice.speak = lambda *a, **k: None
    agent.voice.chime = lambda *a, **k: None
    agent.tools.get_context_snapshot = lambda: dict(FAKE_CTX)
    front = {"app": "Finder", "url": ""}  # tracks what a real Mac would have in front, so the policy sees it
    agent.tools.policy_context = lambda: {"frontmost_app": front["app"], "browser_url": front["url"], "som_labels": {}}
    calls: list[dict] = []

    def fake_execute(name: str, args: dict) -> dict:
        calls.append({"tool": name, "args": args})
        if name == "app_open":
            front["app"], front["url"] = str(args.get("app_name", "")), ""
        elif name in ("browser_open_url", "browser_search"):
            front["app"], front["url"] = "Google Chrome", str(args.get("url", "https://www.google.com/search"))
        elif name == "terminal_run" and "whatsapp://" in str(args.get("command", "")):
            front["app"] = "WhatsApp"
        if name in ("memory_save", "memory_recall", "memory_forget", "routine_save", "routine_delete",
                    "atlas_search", "atlas_alias"):
            try:
                return type(agent.tools).execute(agent.tools, name, args)  # memory is sandboxed, let it run
            except Exception:
                pass
        return fake_result(name, args)

    agent.tools.execute = fake_execute

    replies = list(case.get("replies") or [])
    gates: list[dict] = []
    done = threading.Event()
    out: dict = {"id": case.get("id"), "text": case["text"], "expect": case.get("expect", ""), "autonomy": settings.autonomy}

    def on_event(ev: dict) -> None:
        t = ev.get("type")
        if t in ("confirm_required", "question"):
            reply = replies.pop(0) if replies else ("כן" if t == "confirm_required" else "תחליטי את")
            a = ev.get("action") or {}
            gates.append({"type": t, "kind": ev.get("kind"), "message": ev.get("message", "")[:300],
                          "risk": a.get("risk"), "tool": a.get("tool"), "steps": (ev.get("plan") or {}).get("steps_he"), "reply": reply})
            threading.Timer(0.05, lambda: agent.handle_user_input(reply)).start()
        elif t == "route":
            out["route"] = ev.get("route")
        elif t == "task_finished":
            out["summary"] = ev.get("summary")
            out["success"] = ev.get("success")
            task = ev.get("task") or {}
            out["model"] = task.get("model")
            out["actions"] = [{k: a.get(k) for k in ("tool", "args", "risk", "status", "reason")} for a in task.get("actions", [])]
            done.set()
        elif t == "error":
            out.setdefault("errors", []).append(ev.get("message"))

    agent.add_listener(on_event)
    t0 = time.time()
    if case.get("speaker") is not None:
        agent.handle_user_input(case["text"], speaker=case["speaker"])
    else:
        agent.handle_user_input(case["text"])
    if not done.wait(timeout):
        out["timeout"] = True
        agent.stop()
    out["seconds"] = round(time.time() - t0, 1)
    out["gates"] = gates
    out["tool_calls"] = [c["tool"] for c in calls]
    return out


def main() -> None:
    cases = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
    out_path = Path(sys.argv[2])
    par = int(sys.argv[sys.argv.index("--parallel") + 1]) if "--parallel" in sys.argv else 1
    if par > 1:
        # settings.autonomy is global → only parallelise cases that share one autonomy level
        levels = {c.get("autonomy", "balanced") for c in cases}
        if len(levels) > 1:
            par = 1
    results: list[dict] = []
    with ThreadPoolExecutor(max_workers=par) as pool:
        for r in pool.map(run_case, cases):
            results.append(r)
            print(f"[{r['id']}] {'TIMEOUT' if r.get('timeout') else ('ok' if r.get('success') else 'fail')} "
                  f"{r['seconds']}s tools={r['tool_calls']} gates={len(r['gates'])} → {str(r.get('summary'))[:90]}", flush=True)
            out_path.write_text(json.dumps(results, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
    print(f"wrote {out_path} ({len(results)} cases)")


if __name__ == "__main__":
    main()
