"""Unified tool registry: one table defines each tool's schema (for the model), base risk, and handler."""

from __future__ import annotations

import time

from dataclasses import dataclass
from typing import Any, Callable

from AppKit import NSWorkspace

from core import atlas, privacy
from config import settings
from core.memory import Memory
from tools.apps import AppsTool
from tools.browser import BrowserTool
from tools.files import FilesTool
from tools.gui import GuiTool
from tools.productivity import ProductivityTool
from tools.system import SystemTool
from tools.terminal import TerminalTool


@dataclass
class ToolSpec:
    name: str
    description: str
    params: dict[str, Any]
    required: list[str]
    risk: str  # base risk; core.policy may raise it from the real arguments
    handler: Callable[[dict[str, Any]], dict[str, Any]] | None = None
    category: str = ""

    def schema(self) -> dict[str, Any]:
        return {
            "type": "function",
            "function": {
                "name": self.name,
                "description": self.description,
                "parameters": {"type": "object", "properties": self.params, "required": self.required},
            },
        }


S = {"type": "string"}
I = {"type": "integer"}
B = {"type": "boolean"}
N = {"type": "number"}


def _s(desc: str, **extra: Any) -> dict[str, Any]:
    return {"type": "string", "description": desc, **extra}


# Control tools handled by the agent loop itself (not by the registry).
CONTROL_TOOLS: list[ToolSpec] = [
    ToolSpec(
        "propose_plan",
        "Show the user your understanding and the full step list BEFORE doing anything that changes state. "
        "Call it first for any task with more than one action or any change. Miri waits for approval when needed.",
        {
            "understood_he": _s("Hebrew: 'הבנתי ש...' — what the user wants, in one sentence"),
            "steps_he": {"type": "array", "items": S, "description": "Hebrew, the concrete ordered steps you will take"},
            "risk": _s("Riskiest step: safe = only reads/looks; low = opens apps/URLs, volume, timers; "
                       "medium = creates/changes/moves files, types, clicks, notes, events, quits apps; "
                       "high = sends messages, deletes/trashes, sudo, installs, purchases, submits forms",
                       enum=["safe", "low", "medium", "high"]),
            "spoken_he": _s("Short natural Hebrew sentence to say aloud, ending with a question if approval is needed"),
        },
        ["understood_he", "steps_he", "risk", "spoken_he"],
        "safe",
        category="control",
    ),
    ToolSpec(
        "ask_user",
        "Ask the user a short clarifying question and wait for the answer (when a critical detail is missing or ambiguous).",
        {"question_he": _s("Short Hebrew question")},
        ["question_he"],
        "safe",
        category="control",
    ),
    ToolSpec(
        "finish",
        "End the task. Give a short, natural Hebrew answer for the user (shown as text on screen, not spoken). After doing something successfully, leave summary_he empty. Say honestly if something failed.",
        {"summary_he": _s("1–3 Hebrew sentences, no markdown"), "success": B},
        ["summary_he", "success"],
        "safe",
        category="control",
    ),
]


def _bring_forward(app: Any) -> None:
    """Bring a running app to the front. activateWithOptions_ is ignored by macOS 14+ when the caller isn't
    the active app (Miri never is: she lives in the menu bar), so ask LaunchServices, as `open -a` does."""
    import subprocess
    url = app.bundleURL()
    if url is not None:
        subprocess.run(["open", "-a", str(url.path())], capture_output=True, timeout=5)
    else:
        app.activateWithOptions_(1 << 1)


KEYBOARD_TOOLS = {"gui_type", "gui_hotkey"}
# after these succeed, the app in front is the one Miri is working in
FOCUS_SETTERS = {"app_open", "screen_observe", "gui_click_ref", "gui_click_xy", "gui_click_element", "gui_vision_click", "gui_click_menu", "browser_open_url", "browser_switch_tab"}


class ToolRegistry:
    def __init__(self, memory: Memory | None = None) -> None:
        self.memory = memory or Memory()
        self.terminal = TerminalTool()
        self.browser = BrowserTool(default_browser=settings.default_browser)
        self.apps = AppsTool()
        self.gui = GuiTool()
        self.files = FilesTool(self.memory)
        self.prod = ProductivityTool()
        self.system = SystemTool()
        self.vision_locator: Callable[..., dict[str, Any]] | None = None
        self.specs: dict[str, ToolSpec] = {t.name: t for t in self._build()}
        for t in CONTROL_TOOLS:
            self.specs[t.name] = t

    # ------------------------------------------------------------------ table

    def _build(self) -> list[ToolSpec]:
        t, b, a, g, f, p, sy, m = self.terminal, self.browser, self.apps, self.gui, self.files, self.prod, self.system, self.memory
        return [
            # ---- Terminal
            ToolSpec("terminal_run", "Run a zsh command (non-interactive) and get stdout/stderr. Prefer specific tools (fs_*, app_*) when they exist. Never use rm — use fs_trash.",
                     {"command": S, "cwd": _s("Working directory (optional)"), "timeout": I}, ["command"], "medium",
                     lambda x: t.run_command(str(x["command"]), x.get("cwd"), int(x.get("timeout", 60))), "terminal"),
            ToolSpec("terminal_open_window", "Open a visible Terminal.app window running an interactive/long command (servers, ssh, top).",
                     {"command": S}, ["command"], "medium", lambda x: t.open_in_terminal_app(str(x["command"])), "terminal"),

            # ---- Browser
            ToolSpec("browser_open_url", "Open a URL in Chrome/Safari. profile: a Chrome profile's name as the user says it "
                     "(e.g. 'דני', 'עבודה') — opens the URL directly in that profile; never switch profiles by clicking.",
                     {"url": S, "new_tab": B, "browser": S, "profile": S}, ["url"], "low",
                     lambda x: b.open_url(str(x["url"]), bool(x.get("new_tab", True)), x.get("browser"), x.get("profile")), "browser"),
            ToolSpec("browser_search", "Search the web in the browser (opens results for the user to see).",
                     {"query": S, "engine": _s("", enum=["google", "youtube", "github", "wikipedia"]), "browser": S}, ["query"], "low",
                     lambda x: b.search_web(str(x["query"]), str(x.get("engine", "google")), x.get("browser")), "browser"),
            ToolSpec("browser_list_tabs", "List all open browser tabs.", {"browser": S}, [], "safe", lambda x: b.list_tabs(x.get("browser")), "browser"),
            ToolSpec("browser_switch_tab", "Switch to an open tab by title/URL substring or 1-based index.", {"query": S, "index": I, "browser": S}, [], "low",
                     lambda x: b.switch_tab(str(x.get("query", "")), x.get("index"), x.get("browser")), "browser"),
            ToolSpec("browser_close_tab", "Close the active tab.", {"browser": S}, [], "medium", lambda x: b.close_active_tab(x.get("browser")), "browser"),
            ToolSpec("browser_navigate", "Back / forward / reload the active tab.", {"action": _s("", enum=["back", "forward", "reload"]), "browser": S}, ["action"], "low",
                     lambda x: b.navigate(str(x["action"]), x.get("browser")), "browser"),
            ToolSpec("browser_read_page", "Read the active tab: title, URL, visible text and clickable elements. Use this to SEE a web page.",
                     {"browser": S}, [], "safe", lambda x: b.get_page_elements(x.get("browser")), "browser"),
            ToolSpec("browser_click", "Click a link/button on the active page by visible text or CSS selector.", {"text_or_selector": S, "browser": S}, ["text_or_selector"], "medium",
                     self._browser_click, "browser"),
            ToolSpec("browser_fill", "Fill an input on the active page (by label/placeholder/selector). submit=true presses Enter/submits.",
                     {"selector_or_label": S, "value": S, "submit": B, "browser": S}, ["selector_or_label", "value"], "medium", self._browser_fill, "browser"),
            ToolSpec("web_read", "Fetch a public web page in the background and return its text (does not touch the user's browser). Good for answering questions, weather (wttr.in/<city>?format=3&lang=he), news.",
                     {"url": S}, ["url"], "safe", lambda x: sy.web_read(str(x["url"])), "browser"),

            # ---- Apps & windows
            ToolSpec("app_open", "Open or focus an app. Approximate names are resolved against installed apps.", {"app_name": S}, ["app_name"], "low",
                     lambda x: a.open_app(str(x["app_name"])), "apps"),
            ToolSpec("app_quit", "Quit an app (it may ask to save).", {"app_name": S}, ["app_name"], "medium", lambda x: a.quit_app(str(x["app_name"])), "apps"),
            ToolSpec("app_list_running", "List running GUI apps.", {}, [], "safe", lambda x: a.list_running_apps(), "apps"),
            ToolSpec("app_list_installed", "List installed apps.", {}, [], "safe", lambda x: a.list_installed_apps(), "apps"),
            ToolSpec("app_list_windows", "List open windows across apps.", {}, [], "safe", lambda x: a.list_windows(), "apps"),
            ToolSpec("app_arrange_window", "Tile/resize the frontmost (or named) window.", {"layout": _s("", enum=["left", "right", "maximize", "center", "minimize"]), "app_name": S}, ["layout"], "low",
                     lambda x: a.arrange_window(str(x["layout"]), x.get("app_name")), "apps"),

            # ---- System
            ToolSpec("system_info", "Time/date, battery, disk space, Wi-Fi network, volume, dark mode, macOS version.", {}, [], "safe", lambda x: sy.info(), "system"),
            ToolSpec("system_open_path", "Open a file or folder with its default app / Finder.", {"path": S}, ["path"], "low", lambda x: a.open_path(str(x["path"])), "system"),
            ToolSpec("system_spotlight", "Search the whole Mac with Spotlight (file names and contents).", {"query": S, "limit": I}, ["query"], "safe",
                     lambda x: a.spotlight_search(str(x["query"]), int(x.get("limit", 15))), "system"),
            ToolSpec("system_volume", "Set output volume: `level` 0–100 (absolute), or `change` (e.g. +15 / -15) relative to now.",
                     {"level": I, "change": I}, [], "low",
                     lambda x: a.set_volume(int(x["level"])) if x.get("level") is not None else a.set_volume(change=int(x.get("change", 0))), "system"),
            ToolSpec("system_dark_mode", "Turn dark mode on/off (omit `enabled` to toggle).", {"enabled": B}, [], "low", lambda x: sy.dark_mode(x.get("enabled")), "system"),
            ToolSpec("system_lock_screen", "Lock the screen.", {}, [], "low", lambda x: sy.lock_screen(), "system"),
            ToolSpec("system_sleep_display", "Turn the display off.", {}, [], "low", lambda x: sy.sleep_display(), "system"),
            ToolSpec("system_wifi", "Turn Wi-Fi on/off.", {"enabled": B}, ["enabled"], "medium", lambda x: sy.wifi(bool(x["enabled"])), "system"),
            ToolSpec("system_clipboard_get", "Read the clipboard text.", {}, [], "safe", lambda x: a.get_clipboard(), "system"),
            ToolSpec("system_clipboard_set", "Copy text to the clipboard.", {"text": S}, ["text"], "low", lambda x: a.set_clipboard(str(x["text"])), "system"),
            ToolSpec("notify", "Show a macOS notification.", {"title": S, "message": S}, ["message"], "low",
                     lambda x: sy.notify(str(x.get("title", "מירי")), str(x["message"])), "system"),
            ToolSpec("timer_set", "Start a countdown timer; Miri announces when it ends.", {"seconds": I, "label": S}, ["seconds"], "low",
                     lambda x: sy.set_timer(int(x["seconds"]), str(x.get("label", "טיימר"))), "system"),
            ToolSpec("timer_list", "List running timers.", {}, [], "safe", lambda x: sy.list_timers(), "system"),
            ToolSpec("timer_cancel", "Cancel a timer (all if no id).", {"timer_id": S}, [], "low", lambda x: sy.cancel_timer(str(x.get("timer_id", ""))), "system"),

            # ---- Files (deletion only via fs_trash; every change is undoable)
            ToolSpec("fs_list", "List a folder.", {"path": S, "show_hidden": B}, ["path"], "safe", lambda x: f.list_dir(str(x["path"]), bool(x.get("show_hidden", False))), "files"),
            ToolSpec("fs_read", "Read a text/PDF file.", {"path": S}, ["path"], "safe", lambda x: f.read(str(x["path"])), "files"),
            ToolSpec("atlas_search", "FIRST choice for finding anything on this Mac: projects, folders, files, apps, bookmarks. "
                     "Miri's bilingual map — query in Hebrew or English, even by sound ('רימושן') or by meaning ('הפרויקט של הבלוג'). "
                     "Returns paths, one-line descriptions, what's inside, and copies. ~5 ms. kinds: project|folder|file|app|site.",
                     {"query": S, "kinds": {"type": "array", "items": _s("", enum=["project", "folder", "file", "app", "site", "package"])},
                      "within": _s("Only under this folder (optional)"), "limit": I}, ["query"], "safe",
                     lambda x: {"ok": True, "results": atlas.search(str(x["query"]), list(x.get("kinds") or []) or None,
                                                                    min(int(x.get("limit", 8)), 25), str(x.get("within", "")))}, "files"),
            ToolSpec("atlas_alias", "Teach the map the user's own name for a place, e.g. 'הפרויקט של הכיסאות' → ~/Downloads/gmc/chair_ivr. "
                     "Use when the user names a place, or after you found what they meant by a nickname.",
                     {"path": S, "alias": _s("The user's words for it, Hebrew or English")}, ["path", "alias"], "safe",
                     lambda x: atlas.add_alias(str(x["path"]), str(x["alias"])), "memory"),
            ToolSpec("atlas_rebuild", "Rebuild the map of the Mac now (~10 s), e.g. after big file changes or when something new isn't found.",
                     {}, [], "safe", lambda x: atlas.build(), "files"),
            ToolSpec("fs_find", "Find files/folders by name under a folder (default home). Slow deep scan — try atlas_search first.", {"name": S, "folder": S}, ["name"], "safe",
                     lambda x: f.find(str(x["name"]), str(x.get("folder", "~"))), "files"),
            ToolSpec("fs_write", "Create or overwrite a text file (a backup is kept), or append.", {"path": S, "content": S, "append": B}, ["path", "content"], "medium",
                     lambda x: f.write(str(x["path"]), str(x["content"]), bool(x.get("append", False))), "files"),
            ToolSpec("fs_mkdir", "Create a folder.", {"path": S}, ["path"], "low", lambda x: f.mkdir(str(x["path"])), "files"),
            ToolSpec("fs_move", "Move or rename a file/folder.", {"src": S, "dst": S}, ["src", "dst"], "medium", lambda x: f.move(str(x["src"]), str(x["dst"])), "files"),
            ToolSpec("fs_copy", "Copy a file/folder.", {"src": S, "dst": S}, ["src", "dst"], "medium", lambda x: f.copy(str(x["src"]), str(x["dst"])), "files"),
            ToolSpec("fs_trash", "Move files/folders to the Trash (the ONLY way to delete; undoable).", {"paths": {"type": "array", "items": S}}, ["paths"], "high",
                     lambda x: f.trash([str(p_) for p_ in x.get("paths") or []]), "files"),
            ToolSpec("undo_last", "Undo the last file change Miri made (move, trash, write, mkdir).", {}, [], "medium", lambda x: m.undo_last(), "files"),

            # ---- Productivity
            ToolSpec("notes_create", "Create an Apple Note.", {"title": S, "body": S}, ["title"], "medium", lambda x: p.notes_create(str(x["title"]), str(x.get("body", ""))), "productivity"),
            ToolSpec("notes_search", "Search Apple Notes.", {"query": S}, ["query"], "safe", lambda x: p.notes_search(str(x["query"])), "productivity"),
            ToolSpec("reminders_create", "Create a reminder. `due` format: 'YYYY-MM-DD HH:MM' (optional).",
                     {"title": S, "due": S, "list_name": S}, ["title"], "medium",
                     lambda x: p.reminders_create(str(x["title"]), str(x.get("due", "")), str(x.get("list_name", ""))), "productivity"),
            ToolSpec("reminders_list", "List open reminders.", {}, [], "safe", lambda x: p.reminders_list(), "productivity"),
            ToolSpec("calendar_events", "List calendar events for the next N days (1 = today).", {"days": I}, [], "safe", lambda x: p.calendar_events(int(x.get("days", 1))), "productivity"),
            ToolSpec("calendar_create", "Create a calendar event. `start` format: 'YYYY-MM-DD HH:MM'.",
                     {"title": S, "start": S, "duration_minutes": I, "calendar": S}, ["title", "start"], "medium",
                     lambda x: p.calendar_create(str(x["title"]), str(x["start"]), int(x.get("duration_minutes", 60)), str(x.get("calendar", ""))), "productivity"),
            ToolSpec("contacts_find", "Look up a contact's phone/email by name.", {"name": S}, ["name"], "safe", lambda x: p.contacts_find(str(x["name"])), "productivity"),
            ToolSpec("messages_send", "Send an iMessage/SMS via Messages. ALWAYS high risk — confirm the recipient and the exact text in the plan.",
                     {"to": _s("Phone number or email"), "text": S}, ["to", "text"], "high", lambda x: p.messages_send(str(x["to"]), str(x["text"])), "productivity"),
            ToolSpec("mail_draft", "Open a Mail draft for the user to review (does not send).", {"to": S, "subject": S, "body": S}, ["to", "subject", "body"], "medium",
                     lambda x: p.mail_draft(str(x["to"]), str(x["subject"]), str(x["body"])), "productivity"),
            ToolSpec("media_control", "Control Spotify/Music. action: play | pause | toggle | next | previous | now_playing | 'search:<song or artist>'.",
                     {"action": S, "app": _s("", enum=["Spotify", "Music"])}, ["action"], "low", lambda x: p.media_control(str(x["action"]), str(x.get("app", ""))), "productivity"),

            # ---- Screen & GUI
            ToolSpec("screen_observe", "Look at the screen: returns a screenshot with numbered red tags [N] on clickable elements of the frontmost app, plus the element list. Use it to understand any app and to VERIFY results after GUI actions.",
                     {"app_name": S}, [], "safe", self._screen_observe, "gui"),
            ToolSpec("gui_click_ref", "Click element [N] from the latest screen_observe (most reliable click).", {"ref_id": I, "clicks": I, "button": _s("", enum=["left", "right"])}, ["ref_id"], "medium",
                     lambda x: g.click_ref(int(x["ref_id"]), int(x.get("clicks", 1)), str(x.get("button", "left"))), "gui"),
            ToolSpec("gui_click_element", "Click a UI element by its visible label via Accessibility (falls back to vision).", {"label": S, "role": S, "app_name": S}, ["label"], "medium",
                     self._gui_click_element, "gui"),
            ToolSpec("gui_click_menu", "Click a menu-bar item, e.g. ['File','New Window'] (up to 3 levels).", {"menu_path": {"type": "array", "items": S}, "app_name": S}, ["menu_path"], "medium",
                     lambda x: g.click_menu_item(list(x.get("menu_path") or []), x.get("app_name")), "gui"),
            ToolSpec("gui_vision_click", "Find something on screen by description with vision AI and click it.", {"target_description": S, "clicks": I, "button": S}, ["target_description"], "medium",
                     lambda x: self._run_vision_click(str(x["target_description"]), int(x.get("clicks", 1)), str(x.get("button", "left"))), "gui"),
            ToolSpec("gui_click_xy", "Click a point given in PIXELS OF THE LATEST SCREENSHOT (exactly as you see it; the grid numbers are these pixels). clicks=2 double-click, button=right for a context menu.",
                     {"x": I, "y": I, "button": S, "clicks": I}, ["x", "y"], "medium",
                     lambda x: g.click(*map(int, g.to_screen(x["x"], x["y"])), str(x.get("button", "left")), int(x.get("clicks", 1))), "gui"),
            ToolSpec("gui_type", "Type Hebrew/English text. With ref_id: focus field [N] from screen_observe first and type into it (one step). press_enter=true sends Enter after.",
                     {"text": S, "press_enter": B, "ref_id": I}, ["text"], "medium", self._gui_type, "gui"),
            ToolSpec("gui_drag", "Drag with the mouse held down through points (screenshot pixels): move files, sliders, select text, resize — "
                     "and DRAW inside apps (paint, Preview markup, whiteboards, Freeform): pick the app's pen/brush/shape tool first, then one gui_drag per stroke. "
                     "Never draw a signature or initials for the user.",
                     {"points": {"type": "array", "items": {"type": "array", "items": N}}, "button": S, "seconds": N}, ["points"], "medium",
                     lambda x: g.drag([g.to_screen(p[0], p[1]) for p in (x.get("points") or []) if len(p) >= 2], str(x.get("button", "left")), float(x.get("seconds") or 0)), "gui"),
            ToolSpec("gui_move", "Hover: move the pointer to a point (screenshot pixels) without clicking — opens tooltips and hover menus.",
                     {"x": I, "y": I}, ["x", "y"], "low", lambda x: g.move(*g.to_screen(x["x"], x["y"])), "gui"),
            ToolSpec("screen_zoom", "Zoom into a region of the latest screenshot (x, y, w, h in screenshot pixels) to read small text or see details. Returns an enlarged picture.",
                     {"x": N, "y": N, "w": N, "h": N}, ["x", "y", "w", "h"], "safe",
                     lambda x: g.zoom(float(x["x"]), float(x["y"]), float(x["w"]), float(x["h"])), "gui"),
            ToolSpec("gui_hotkey", "Press a key or shortcut: 'cmd+t', 'cmd+shift+n', 'enter', 'escape', 'tab', 'down'...", {"keys": S}, ["keys"], "medium",
                     lambda x: g.press_hotkey(str(x["keys"])), "gui"),
            ToolSpec("gui_scroll", "Scroll (negative dy = down).", {"dy": I, "dx": I}, [], "low", lambda x: g.scroll(int(x.get("dy", -6)), int(x.get("dx", 0))), "gui"),
            ToolSpec("gui_wait", "Wait N seconds for something to load.", {"seconds": N}, ["seconds"], "safe", lambda x: g.wait(float(x.get("seconds", 1.0))), "gui"),

            # ---- Memory & routines
            ToolSpec("memory_save", "Remember a lasting fact/preference about the user (name, favourite app, contacts' numbers, how they like things done).",
                     {"fact": S, "category": S}, ["fact"], "safe", lambda x: m.remember(str(x["fact"]), str(x.get("category", "general"))), "memory"),
            ToolSpec("memory_recall", "Search what Miri remembers.", {"query": S}, [], "safe", lambda x: m.recall(str(x.get("query", ""))), "memory"),
            ToolSpec("memory_forget", "Forget facts matching text or id.", {"query": S}, ["query"], "low", lambda x: m.forget(str(x["query"])), "memory"),
            ToolSpec("routine_save", "Save a reusable routine ('מצב עבודה', 'בוקר טוב'): a name, trigger phrases, and the full instructions to carry out.",
                     {"name": S, "instructions": S, "trigger_phrases": {"type": "array", "items": S}}, ["name", "instructions"], "low",
                     lambda x: m.save_routine(str(x["name"]), str(x["instructions"]), list(x.get("trigger_phrases") or [])), "memory"),
            ToolSpec("routine_delete", "Delete a saved routine.", {"name": S}, ["name"], "low", lambda x: m.delete_routine(str(x["name"])), "memory"),
        ]

    # ------------------------------------------------------------------ API

    def schemas(self) -> list[dict[str, Any]]:
        return [s.schema() for s in self.specs.values()]

    def catalog_text(self) -> str:
        cats: dict[str, list[str]] = {}
        for s in self.specs.values():
            if s.category != "control":
                cats.setdefault(s.category, []).append(s.name)
        return "\n".join(f"- {c}: {', '.join(n)}" for c, n in cats.items())

    def frontmost_app(self) -> str:
        app = NSWorkspace.sharedWorkspace().frontmostApplication()
        return str(app.localizedName() or "").strip("\u200e\u200f ") if app else ""

    def get_context_snapshot(self) -> dict[str, Any]:
        """A fast live snapshot of the Mac state for the router and the agent."""
        running = self.apps.list_running_apps().get("apps", [])
        try:
            active_tab = self.browser.get_active_tab()
        except Exception:
            active_tab = {}
        sw, sh = self.gui.get_screen_size()
        return {
            "frontmost_app": self.frontmost_app(),
            "running_apps": [a["name"] for a in running][:25],
            "browser_active_tab": {"browser": active_tab.get("browser", ""), "title": active_tab.get("title", ""), "url": active_tab.get("url", "")},
            "terminal_cwd": self.terminal.cwd,
            "screen_size": {"width": sw, "height": sh},
        }

    def policy_context(self) -> dict[str, Any]:
        front = self.frontmost_app()
        url = ""
        if any(b in front for b in ("Chrome", "Safari", "Arc", "Brave", "Edge", "Firefox")):
            # WhatsApp Web / Gmail in a browser is still a messaging app for the safety policy
            try:
                url = str(self.browser.get_active_tab(front if front in ("Google Chrome", "Safari") else None).get("url", ""))
            except Exception:
                url = ""
        return {
            "frontmost_app": front,
            "browser_url": url,
            "som_labels": {k: v["meta"].get("label", "") for k, v in self.gui._som_refs.items()},
        }

    def execute(self, tool_name: str, args: dict[str, Any]) -> dict[str, Any]:
        spec = self.specs.get(tool_name)
        if spec is None or spec.handler is None:
            return {"ok": False, "error": f"כלי לא מוכר: {tool_name}"}
        missing = [r for r in spec.required if r not in (args or {})]
        if missing:
            return {"ok": False, "error": f"חסרים פרמטרים ל-{tool_name}: {', '.join(missing)}"}
        if tool_name in KEYBOARD_TOOLS and not self._focus_ok(tool_name, args or {}):
            return {"ok": False, "error": self._focus_error}
        try:
            res = spec.handler(args or {})
        except Exception as e:
            return {"ok": False, "error": f"שגיאה בהרצת {tool_name}: {e}"}
        if res.get("ok") and tool_name in FOCUS_SETTERS:
            self._remember_front(res.get("app") if tool_name == "app_open" else None)
        return res

    # ------------------------------------------------------------------ focus guard
    # Keystrokes go to whatever app is in front. If something else came forward between Miri's steps
    # (a terminal, a notification, the user), they'd land there: in the 20-task run, Enter and ⇧⌘T
    # meant for TextEdit went into Terminal. So keys only go to the app Miri was last working in.
    _target_pid: int | None = None
    _target_name: str = ""
    _focus_error: str = ""

    def _remember_front(self, opened: str | None = None) -> None:
        ws = NSWorkspace.sharedWorkspace()
        app = ws.frontmostApplication()
        if opened:  # the app Miri just opened is the one she means, even if it isn't in front yet
            want = opened.lower().removesuffix(".app")
            app = next((a for a in ws.runningApplications() if str(a.localizedName() or "").lower() == want
                        or str((a.bundleURL().lastPathComponent() if a.bundleURL() else "") or "").lower().removesuffix(".app") == want), app)
        if app is not None:
            self._target_pid, self._target_name = int(app.processIdentifier()), str(app.localizedName() or "")

    def _focus_ok(self, tool_name: str, args: dict[str, Any]) -> bool:
        keys = str(args.get("keys", "")).lower().replace(" ", "")
        if self._target_pid is None or keys in ("cmd+space", "cmd+tab"):
            return True
        ws = NSWorkspace.sharedWorkspace()
        front = ws.frontmostApplication()
        if front is not None and int(front.processIdentifier()) == self._target_pid:
            return True
        target = next((a for a in ws.runningApplications() if int(a.processIdentifier()) == self._target_pid), None)
        if target is not None:
            _bring_forward(target)
            for _ in range(16):
                time.sleep(0.05)
                front = ws.frontmostApplication()
                if front is not None and int(front.processIdentifier()) == self._target_pid:
                    return True
        now = str(front.localizedName() or "") if front is not None else "?"
        self._focus_error = (f"ההקשה לא נשלחה: {self._target_name or 'האפליקציה'} לא בחזית (בחזית עכשיו: {now}). "
                             f"פתחי אותה שוב עם app_open או הסתכלי על המסך, ורק אז הקלידי.")
        return False

    # ------------------------------------------------------------------ composite handlers

    def _screen_observe(self, x: dict[str, Any]) -> dict[str, Any]:
        som = self.gui.capture_som(app_name=x.get("app_name"), max_elements=70)
        if not som.get("ok"):
            return {"ok": False, "error": som.get("error", "צילום המסך נכשל")}
        els = [{"ref": e["index"], "role": e["role"].replace("AX", ""), "label": e["label"]} for e in som.get("elements", [])]
        res = {"ok": True, "app": som.get("app", ""), "elements": els, "image_b64": som["base64_jpeg"],
               "screen": f"{som['screen_width']}x{som['screen_height']}"}
        why = privacy.screenshot_blocked(res["app"], els)
        if why:
            # privacy: the picture never leaves the Mac; the model still gets the (scrubbed) list of buttons/fields
            res.pop("image_b64")
            res["privacy_note"] = f"צילום המסך לא נשלח כי {why}. עבדי עם רשימת האלמנטים בלבד, ואל תבקשי סיסמאות."
        return res

    def _browser_click(self, x: dict[str, Any]) -> dict[str, Any]:
        res = self.browser.click_element(str(x["text_or_selector"]), browser=x.get("browser"))
        if not res.get("ok") and res.get("needs_js_permission"):
            return self._run_vision_click(str(x["text_or_selector"]), 1, "left")
        return res

    def _browser_fill(self, x: dict[str, Any]) -> dict[str, Any]:
        res = self.browser.fill_input(str(x["selector_or_label"]), str(x["value"]), bool(x.get("submit", False)), browser=x.get("browser"))
        if not res.get("ok") and res.get("needs_js_permission"):
            click = self._run_vision_click(str(x["selector_or_label"]), 1, "left")
            if click.get("ok"):
                return self.gui.type_text(str(x["value"]), press_enter=bool(x.get("submit", False)))
            return click
        return res

    def _gui_type(self, x: dict[str, Any]) -> dict[str, Any]:
        ref = x.get("ref_id")
        if ref is not None:
            entry = self.gui._som_refs.get(int(ref))
            if not entry:
                return {"ok": False, "error": f"אלמנט [{ref}] לא נמצא — הסתכלי שוב על המסך"}
            focused = False
            if entry.get("ax") is not None:
                try:
                    import ApplicationServices as AS

                    focused = AS.AXUIElementSetAttributeValue(entry["ax"], "AXFocused", True) == 0
                except Exception:
                    focused = False
            if not focused:
                r = self.gui.click(entry["meta"]["x"], entry["meta"]["y"])
                if not r.get("ok"):
                    return r
            time.sleep(0.08)
        return self.gui.type_text(str(x["text"]), bool(x.get("press_enter", False)))

    def _gui_click_element(self, x: dict[str, Any]) -> dict[str, Any]:
        res = self.gui.click_ui_element(str(x["label"]), x.get("role"), x.get("app_name"))
        if not res.get("ok") and self.vision_locator is not None:
            return self._run_vision_click(str(x["label"]), 1, "left")
        return res

    def _run_vision_click(self, target_description: str, clicks: int, button: str) -> dict[str, Any]:
        if self.vision_locator is None:
            return {"ok": False, "error": "Vision locator לא זמין"}
        som = self.gui.capture_som(max_elements=60)
        if not som.get("ok"):
            return som
        why = privacy.screenshot_blocked(som.get("app", ""), som.get("elements", []))
        if why:
            return {"ok": False, "error": f"לא שולחת את המסך לזיהוי חזותי כי {why}. השתמשי ב-screen_observe ו-gui_click_ref."}
        loc = self.vision_locator(
            target_description=target_description,
            screenshot_b64=som["base64_jpeg"],
            screen_width=som["screen_width"],
            screen_height=som["screen_height"],
            ui_elements=som.get("elements", []),
        )
        if not loc.get("found"):
            return {"ok": False, "error": loc.get("reason") or f"לא נמצא על המסך: {target_description}"}
        if loc.get("element_ref") is not None:
            ref_res = self.gui.click_ref(int(loc["element_ref"]), clicks=clicks, button=button)
            if ref_res.get("ok"):
                ref_res["vision_reason"] = loc.get("reason", "")
                return ref_res
        res = self.gui.click(x=int(loc["x"]), y=int(loc["y"]), button=button, clicks=clicks)
        res["vision_reason"] = loc.get("reason", "")
        return res
