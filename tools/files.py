"""File system tool. Deletion always goes to the Trash, and every change is undoable."""

from __future__ import annotations

import os
import shutil
import time
from pathlib import Path
from typing import Any

from core.memory import Memory

TEXT_EXTS = {
    ".txt", ".md", ".py", ".js", ".ts", ".tsx", ".jsx", ".json", ".yaml", ".yml", ".toml", ".csv", ".html", ".css",
    ".sh", ".zsh", ".ini", ".cfg", ".log", ".xml", ".sql", ".rb", ".go", ".rs", ".java", ".c", ".h", ".swift", ".srt",
}


def _p(path: str) -> Path:
    return Path(os.path.expanduser(str(path or "."))).resolve()


def _human(n: float) -> str:
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024:
            return f"{n:.0f}{unit}"
        n /= 1024
    return f"{n:.1f}TB"


class FilesTool:
    def __init__(self, memory: Memory) -> None:
        self.memory = memory

    def list_dir(self, path: str = "~", show_hidden: bool = False, limit: int = 80) -> dict[str, Any]:
        d = _p(path)
        if not d.is_dir():
            return {"ok": False, "error": f"תיקייה לא קיימת: {d}"}
        items = []
        try:
            entries = sorted(d.iterdir(), key=lambda e: (not e.is_dir(), e.name.lower()))
        except PermissionError:
            return {"ok": False, "error": f"אין הרשאת גישה ל-{d}"}
        for e in entries:
            if not show_hidden and e.name.startswith("."):
                continue
            try:
                st = e.stat()
                items.append({"name": e.name + ("/" if e.is_dir() else ""), "size": _human(st.st_size) if e.is_file() else "", "modified": time.strftime("%Y-%m-%d %H:%M", time.localtime(st.st_mtime))})
            except OSError:
                continue
            if len(items) >= limit:
                break
        return {"ok": True, "path": str(d), "count": len(items), "items": items}

    def read(self, path: str, max_chars: int = 6000) -> dict[str, Any]:
        f = _p(path)
        if not f.is_file():
            return {"ok": False, "error": f"קובץ לא קיים: {f}"}
        if f.suffix.lower() == ".pdf":
            import subprocess
            proc = subprocess.run(["mdls", "-name", "kMDItemTextContent", "-raw", str(f)], capture_output=True, text=True, timeout=10)
            text = proc.stdout if proc.returncode == 0 and proc.stdout.strip() != "(null)" else ""
            if not text:
                return {"ok": False, "error": "לא ניתן לחלץ טקסט מה-PDF"}
        else:
            if f.suffix.lower() not in TEXT_EXTS and f.stat().st_size > 2_000_000:
                return {"ok": False, "error": "קובץ בינארי או גדול מדי לקריאה"}
            try:
                text = f.read_text(encoding="utf-8", errors="replace")
            except Exception as e:
                return {"ok": False, "error": str(e)}
        truncated = len(text) > max_chars
        return {"ok": True, "path": str(f), "content": text[:max_chars], "truncated": truncated, "chars": len(text)}

    def write(self, path: str, content: str, append: bool = False) -> dict[str, Any]:
        f = _p(path)
        f.parent.mkdir(parents=True, exist_ok=True)
        backup = ""
        if f.exists() and f.is_file():
            backup = self.memory.backup_file(f)
        mode = "a" if append else "w"
        with f.open(mode, encoding="utf-8") as fh:
            fh.write(content)
        verb = "נוסף תוכן ל" if append else "נכתב"
        self.memory.push_undo("write", f"{verb}-{f.name}", {"path": str(f), "backup": backup})
        return {"ok": True, "path": str(f), "stdout": f"{verb} {f}" + (" (גיבוי נשמר)" if backup else "")}

    def mkdir(self, path: str) -> dict[str, Any]:
        d = _p(path)
        existed = d.exists()
        d.mkdir(parents=True, exist_ok=True)
        if not existed:
            self.memory.push_undo("mkdir", f"יצירת תיקייה {d.name}", {"path": str(d)})
        return {"ok": True, "path": str(d), "stdout": f"נוצרה תיקייה {d}"}

    def move(self, src: str, dst: str) -> dict[str, Any]:
        s, d = _p(src), _p(dst)
        if not s.exists():
            return {"ok": False, "error": f"לא קיים: {s}"}
        if d.is_dir():
            d = d / s.name
        if d.exists():
            return {"ok": False, "error": f"היעד כבר קיים: {d}"}
        d.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(s), str(d))
        self.memory.push_undo("move", f"העברת {s.name}", {"moves": [[str(s), str(d)]]})
        return {"ok": True, "stdout": f"הועבר {s} → {d}"}

    def copy(self, src: str, dst: str) -> dict[str, Any]:
        s, d = _p(src), _p(dst)
        if not s.exists():
            return {"ok": False, "error": f"לא קיים: {s}"}
        if d.is_dir():
            d = d / s.name
        if d.exists():
            return {"ok": False, "error": f"היעד כבר קיים: {d}"}
        if s.is_dir():
            shutil.copytree(s, d)
        else:
            d.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(s, d)
        self.memory.push_undo("move", f"העתקת {s.name}", {"moves": [[str(Path.home() / '.Trash' / f'{d.name}.miri-copy-{int(time.time())}'), str(d)]]})
        return {"ok": True, "stdout": f"הועתק {s} → {d}"}

    def trash(self, paths: list[str]) -> dict[str, Any]:
        trash_dir = Path.home() / ".Trash"
        moves: list[list[str]] = []
        errors: list[str] = []
        for raw in paths:
            s = _p(raw)
            if not s.exists():
                errors.append(f"לא קיים: {s}")
                continue
            target = trash_dir / s.name
            if target.exists():
                target = trash_dir / f"{s.stem} {time.strftime('%H-%M-%S')}{s.suffix}"
            try:
                shutil.move(str(s), str(target))
                moves.append([str(s), str(target)])
            except Exception as e:
                errors.append(f"{s.name}: {e}")
        if moves:
            self.memory.push_undo("move", f"העברה לפח של {len(moves)} פריטים", {"moves": moves})
        return {
            "ok": bool(moves) and not errors,
            "stdout": f"הועברו לפח {len(moves)} פריטים (אפשר לבטל)",
            "error": "; ".join(errors),
        }

    def find(self, name: str, folder: str = "~", limit: int = 30) -> dict[str, Any]:
        root = _p(folder)
        q = name.lower()
        hits: list[str] = []
        skip = {".git", "node_modules", "Library", ".Trash", "__pycache__", ".venv", "venv"}
        for dirpath, dirnames, filenames in os.walk(root):
            dirnames[:] = [d for d in dirnames if d not in skip and not d.startswith(".")]
            for fn in filenames + dirnames:
                if q in fn.lower():
                    hits.append(os.path.join(dirpath, fn))
                    if len(hits) >= limit:
                        return {"ok": True, "results": hits, "truncated": True}
        return {"ok": True, "results": hits, "count": len(hits)}
