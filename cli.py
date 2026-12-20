"""Miri in the terminal: voice or text, with live plan, actions, and confirmations."""

from __future__ import annotations

import threading
from typing import Any

from rich.console import Console
from rich.panel import Panel

from config import settings
from core.agent import MiriAgent

console = Console()
RISK_COLOR = {"safe": "green", "low": "blue", "medium": "yellow", "high": "red", "blocked": "dim"}
ICON = {"pending": "◌", "awaiting": "✋", "running": "⏳", "done": "✅", "error": "❌", "rejected": "🚫", "blocked": "⛔"}


def main() -> None:
    agent = MiriAgent()
    finished = threading.Event()
    finished.set()

    def on_event(ev: dict[str, Any]) -> None:
        t = ev.get("type")
        if t == "plan_ready":
            p = ev["plan"]
            steps = "\n".join(f"  {i}. {s}" for i, s in enumerate(p.get("steps_he", []), 1))
            console.print(Panel(f"[bold]{p.get('understood_he', '')}[/bold]\n{steps}", title=f"תכנית · סיכון {p.get('risk')}", border_style="magenta"))
        elif t == "action":
            a = ev["action"]
            if a["status"] in ("running", "pending"):
                return
            c = RISK_COLOR.get(a["risk"], "white")
            console.print(f"  {ICON.get(a['status'], '•')} {a['title']} [{c}]({a.get('risk_he', a['risk'])})[/{c}]")
            if a["status"] == "error" and a.get("result"):
                console.print(f"     [dim]{a['result'][:300]}[/dim]")
        elif t in ("confirm_required", "question"):
            console.print(f"\n[bold cyan]🗨️  {ev.get('message', '')}[/bold cyan]")
            console.print("[dim]  (כן / לא / אשרי הכל / או כתוב תיקון)[/dim]" if t == "confirm_required" else "")
        elif t == "status":
            console.print(f"[dim]… {ev.get('message', '')}[/dim]")
        elif t == "escalated":
            console.print(f"[magenta]🚀 {ev.get('message')} ({ev.get('model')})[/magenta]")
        elif t == "task_finished":
            color = "green" if ev.get("success", True) else "red"
            console.print(Panel(ev.get("summary", ""), title=settings.assistant_name, border_style=color))
            finished.set()
        elif t == "timer":
            console.print(f"\n[bold yellow]⏰ {ev.get('message')}[/bold yellow]")
        elif t == "error":
            console.print(f"[red]⚠️ {ev.get('message')}[/red]")

    agent.set_event_callback(on_event)
    agent.voice.preload_whisper()
    console.print(Panel(
        f"[bold]{settings.assistant_name}[/bold] — העוזרת שמפעילה את המק\n"
        "• Enter ריק = לדבר במיקרופון   • או כתוב בקשה\n"
        f"• אוטונומיה: [cyan]{settings.autonomy}[/cyan]   • 'עצרי' בזמן עבודה = עצירה   • exit ליציאה",
        border_style="magenta",
    ))

    while True:
        waiting = agent.state.startswith("awaiting")
        try:
            raw = input("\n[תשובה] > " if waiting else "\n> ").strip()
        except (EOFError, KeyboardInterrupt):
            agent.stop()
            break
        if raw.lower() in ("exit", "quit", "יציאה"):
            break
        if not raw:
            console.print("[red]🎙️  מקשיבה...[/red]")
            rec = agent.voice.record_until_silence()
            if not rec.get("ok"):
                console.print(f"[yellow]{rec.get('error')}[/yellow]")
                continue
            raw = rec["text"]
            console.print(f"[blue]🗣️  {raw}[/blue]")
        if not waiting and not agent.busy:
            finished.clear()
        agent.handle_user_input(raw)
        # Wait until the task ends or Miri asks something.
        while not finished.wait(0.15):
            if agent.state.startswith("awaiting"):
                break


if __name__ == "__main__":
    main()
