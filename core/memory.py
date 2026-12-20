"""Miri's persistent memory: facts about the user, learned routines, an audit journal, and undo."""

from __future__ import annotations

import json
import shutil
import threading
import time
import uuid
from pathlib import Path
from typing import Any

from config import DATA_DIR

MEMORY_FILE = DATA_DIR / "memory.json"
JOURNAL_FILE = DATA_DIR / "journal.jsonl"
BACKUP_DIR = DATA_DIR / "backups"


class Memory:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self.data: dict[str, Any] = {"facts": [], "routines": {}, "undo": []}
        self._load()

    # ---------- storage ----------

    def _load(self) -> None:
        if MEMORY_FILE.is_file():
            try:
                loaded = json.loads(MEMORY_FILE.read_text(encoding="utf-8"))
                self.data.update({k: loaded.get(k, v) for k, v in self.data.items()})
            except Exception:
                pass

    def _save(self) -> None:
        tmp = MEMORY_FILE.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.data, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(MEMORY_FILE)

    # ---------- facts ----------

    def remember(self, text: str, category: str = "general") -> dict[str, Any]:
        text = text.strip()
        if not text:
            return {"ok": False, "error": "אין מה לזכור"}
        with self._lock:
            for f in self.data["facts"]:
                if f["text"] == text:
                    return {"ok": True, "stdout": "כבר זוכרת את זה", "id": f["id"]}
            fact = {"id": uuid.uuid4().hex[:6], "text": text, "category": category, "ts": time.time()}
            self.data["facts"].append(fact)
            self.data["facts"] = self.data["facts"][-300:]
            self._save()
        return {"ok": True, "stdout": f"זכרתי: {text}", "id": fact["id"]}

    def forget(self, query: str) -> dict[str, Any]:
        q = query.strip().lower()
        with self._lock:
            before = len(self.data["facts"])
            self.data["facts"] = [f for f in self.data["facts"] if f["id"] != q and q not in f["text"].lower()]
            removed = before - len(self.data["facts"])
            self._save()
        return {"ok": True, "stdout": f"נמחקו {removed} פריטים מהזיכרון", "removed": removed}

    def recall(self, query: str = "", limit: int = 20) -> dict[str, Any]:
        facts = self.data["facts"]
        if query:
            words = [w for w in query.lower().split() if len(w) > 1]
            scored = [(sum(w in f["text"].lower() for w in words), f) for f in facts]
            facts = [f for s, f in sorted(scored, key=lambda x: -x[0]) if s > 0]
        return {"ok": True, "facts": [{"id": f["id"], "text": f["text"]} for f in facts[-limit:]]}

    def facts_for_prompt(self, limit: int = 40) -> str:
        facts = self.data["facts"][-limit:]
        return "\n".join(f"- {f['text']}" for f in facts)

    # ---------- routines (learned macros) ----------

    def save_routine(self, name: str, instructions: str, trigger_phrases: list[str] | None = None) -> dict[str, Any]:
        key = name.strip()
        if not key or not instructions.strip():
            return {"ok": False, "error": "חסר שם או הוראות לשגרה"}
        with self._lock:
            self.data["routines"][key] = {
                "instructions": instructions.strip(),
                "triggers": [t.strip() for t in (trigger_phrases or []) if t.strip()],
                "ts": time.time(),
                "runs": self.data["routines"].get(key, {}).get("runs", 0),
            }
            self._save()
        return {"ok": True, "stdout": f"נשמרה שגרה '{key}'"}

    def delete_routine(self, name: str) -> dict[str, Any]:
        with self._lock:
            removed = self.data["routines"].pop(name.strip(), None)
            self._save()
        return {"ok": removed is not None, "stdout": f"נמחקה השגרה '{name}'" if removed else "", "error": "" if removed else "שגרה לא נמצאה"}

    def match_routine(self, text: str) -> tuple[str, dict[str, Any]] | None:
        low = text.strip().lower()
        for name, r in self.data["routines"].items():
            phrases = [name.lower()] + [t.lower() for t in r.get("triggers", [])]
            if any(low == p or low == f"תפעילי {p}" or low == f"הפעילי {p}" or low == f"run {p}" for p in phrases):
                return name, r
        return None

    def mark_routine_run(self, name: str) -> None:
        with self._lock:
            if name in self.data["routines"]:
                self.data["routines"][name]["runs"] = self.data["routines"][name].get("runs", 0) + 1
                self._save()

    def routines_for_prompt(self) -> str:
        return "\n".join(f"- {n}: {r['instructions'][:160]}" for n, r in self.data["routines"].items())

    # ---------- audit journal ----------

    def journal(self, entry: dict[str, Any]) -> None:
        entry = {"ts": time.time(), **entry}
        try:
            with JOURNAL_FILE.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps(entry, ensure_ascii=False, default=str) + "\n")
        except Exception:
            pass

    def read_journal(self, limit: int = 100) -> list[dict[str, Any]]:
        if not JOURNAL_FILE.is_file():
            return []
        try:
            lines = JOURNAL_FILE.read_text(encoding="utf-8").splitlines()[-limit:]
            return [json.loads(line) for line in lines if line.strip()]
        except Exception:
            return []

    # ---------- undo ----------

    def push_undo(self, kind: str, description: str, payload: dict[str, Any]) -> None:
        with self._lock:
            self.data["undo"].append({"id": uuid.uuid4().hex[:6], "kind": kind, "description": description, "payload": payload, "ts": time.time()})
            self.data["undo"] = self.data["undo"][-50:]
            self._save()

    def backup_file(self, path: Path) -> str:
        dest = BACKUP_DIR / f"{int(time.time())}_{uuid.uuid4().hex[:4]}_{path.name}"
        shutil.copy2(path, dest)
        return str(dest)

    def undo_last(self) -> dict[str, Any]:
        with self._lock:
            if not self.data["undo"]:
                return {"ok": False, "error": "אין פעולות לביטול"}
            item = self.data["undo"].pop()
            self._save()
        p = item["payload"]
        try:
            if item["kind"] == "move":  # also used for trash: moves things back where they were
                for src, dst in reversed(p["moves"]):
                    if Path(dst).exists() and not Path(src).exists():
                        Path(src).parent.mkdir(parents=True, exist_ok=True)
                        shutil.move(dst, src)
            elif item["kind"] == "write":
                if p.get("backup"):
                    shutil.copy2(p["backup"], p["path"])
                elif Path(p["path"]).exists():
                    trash = Path.home() / ".Trash" / f"{Path(p['path']).name}.miri-undo-{int(time.time())}"
                    shutil.move(p["path"], trash)
            elif item["kind"] == "mkdir":
                d = Path(p["path"])
                if d.is_dir() and not any(d.iterdir()):
                    d.rmdir()
            else:
                return {"ok": False, "error": f"סוג ביטול לא נתמך: {item['kind']}"}
        except Exception as e:
            return {"ok": False, "error": f"הביטול נכשל: {e}"}
        return {"ok": True, "stdout": f"בוטל: {item['description']}"}

    def snapshot(self) -> dict[str, Any]:
        return {
            "facts": self.data["facts"][-100:],
            "routines": self.data["routines"],
            "undo": [{"id": u["id"], "description": u["description"], "ts": u["ts"]} for u in self.data["undo"][-10:]],
        }
