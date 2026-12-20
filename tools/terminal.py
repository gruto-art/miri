"""Terminal / Shell execution tool with safety classification and cwd tracking."""

from __future__ import annotations

import os
import subprocess
from pathlib import Path
from typing import Any

class TerminalTool:
    def __init__(self, initial_cwd: str | None = None) -> None:
        self.cwd = str(Path(initial_cwd or Path.home()).expanduser().resolve())

    @staticmethod
    def classify_risk(command: str) -> str:
        from core.policy import classify_command

        return classify_command(command)[0]

    def run_command(self, command: str, cwd: str | None = None, timeout: int = 60) -> dict[str, Any]:
        target_cwd = str(Path(cwd).expanduser().resolve()) if cwd else self.cwd
        if not os.path.isdir(target_cwd):
            return {"ok": False, "error": f"תיקייה לא קיימת: {target_cwd}", "cwd": self.cwd}

        # Track pure `cd` commands or update cwd when command starts with cd
        stripped = command.strip()
        if stripped == "cd" or (stripped.startswith("cd ") and "&&" not in stripped and ";" not in stripped and "|" not in stripped):
            dest = stripped[2:].strip() or str(Path.home())
            new_dir = Path(dest).expanduser()
            if not new_dir.is_absolute():
                new_dir = Path(target_cwd) / new_dir
            new_dir = new_dir.resolve()
            if new_dir.is_dir():
                self.cwd = str(new_dir)
                return {"ok": True, "stdout": f"עברתי לתיקייה: {self.cwd}", "stderr": "", "returncode": 0, "cwd": self.cwd}
            return {"ok": False, "error": f"תיקייה לא נמצאה: {new_dir}", "cwd": self.cwd}

        try:
            proc = subprocess.run(
                ["/bin/zsh", "-lc", command],
                cwd=target_cwd,
                capture_output=True,
                text=True,
                timeout=timeout,
            )
            stdout = (proc.stdout or "").strip()
            stderr = (proc.stderr or "").strip()
            # Keep output reasonably bounded for LLM & UI
            if len(stdout) > 8000:
                stdout = stdout[:8000] + "\n... [קוצר]"
            if len(stderr) > 4000:
                stderr = stderr[:4000] + "\n... [קוצר]"
            return {
                "ok": proc.returncode == 0,
                "returncode": proc.returncode,
                "stdout": stdout,
                "stderr": stderr,
                "cwd": target_cwd,
            }
        except subprocess.TimeoutExpired:
            return {"ok": False, "error": f"הפקודה חרגה מזמן ההמתנה ({timeout} שניות)", "cwd": target_cwd}
        except Exception as e:
            return {"ok": False, "error": str(e), "cwd": target_cwd}

    def open_in_terminal_app(self, command: str) -> dict[str, Any]:
        """Open a visible macOS Terminal.app window and run a command inside it."""
        escaped = command.replace("\\", "\\\\").replace('"', '\\"')
        script = f'''
        tell application "Terminal"
            activate
            do script "{escaped}"
        end tell
        '''
        try:
            proc = subprocess.run(["osascript", "-e", script], capture_output=True, text=True, timeout=10)
            return {
                "ok": proc.returncode == 0,
                "stdout": proc.stdout.strip() or f"נפתח חלון Terminal והורצה הפקודה: {command}",
                "stderr": proc.stderr.strip(),
            }
        except Exception as e:
            return {"ok": False, "error": str(e)}
