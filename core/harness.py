"""Bring your own agent (George-style): which local agent CLI does Miri's thinking — Claude Code, Codex, Grok,
Antigravity (agy), Gemini CLI or OpenCode — with a model and an effort per agent.

What's here:
- a registry: name, command, installed, a cheap signed-in check (files / env only, nothing over the network),
  models with their effort levels and whether they can see pictures (static tables + the CLIs' own caches;
  lists that need the CLI to ask a server are refreshed in the background and cached in ~/.miri)
- the public API the settings page and the menu bar call: list_harnesses(), current(), set_harness()
- how to start each CLI headless, for the live screen engine (core/live.py) and for non-screen work
  ("files, code and research go to your agent"), and one reader for all their streaming outputs

Miri's own policy (core/policy.py) still gates everything Miri executes. What an agent does inside its own run
(reading files, a terminal command) is limited by the agent's own sandbox: read-only / ask unless full access.
"""

from __future__ import annotations

import glob
import json
import os
import re
import shutil
import signal
import subprocess
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Iterator

from config import DATA_DIR, settings

HOME = Path.home()
CACHE_FILE = DATA_DIR / "harness_cache.json"
LIVE_DIR = DATA_DIR / "live"
WORK_DIR = HOME  # non-screen work runs in the home folder (George: "files, code and research")
CACHE_TTL_S = 24 * 3600
SIGNED_IN_TTL_S = 30.0

SEARCH_DIRS = ["~/.local/bin", "~/.npm-global/bin", "/opt/homebrew/bin", "/usr/local/bin", "~/.bun/bin",
               "~/.opencode/bin", "~/.volta/bin", "/usr/bin", "/bin"]


@dataclass(frozen=True)
class About:
    id: str
    name: str
    command: str
    sign_in: str            # what to type in Terminal to sign in
    install: str
    live: str | None        # "stream" = one process kept open · "turn" = a process per picture · None = can't
    default_model: str = ""
    default_effort: str = ""


AGENTS: dict[str, About] = {
    "claude": About("claude", "Claude Code", "claude", "claude", "curl -fsSL https://claude.ai/install.sh | bash",
                    "stream", "sonnet", "low"),
    "codex": About("codex", "Codex", "codex", "codex login", "npm install -g @openai/codex", "turn"),
    "grok": About("grok", "Grok", "grok", "grok login", "curl -fsSL https://x.ai/cli/install.sh | bash", "turn"),
    "agy": About("agy", "Antigravity (Gemini)", "agy", "agy login", "curl -fsSL https://antigravity.google/cli/install.sh | bash",
                 "stream"),
    "gemini": About("gemini", "Gemini CLI", "gemini", "gemini", "npm install -g @google/gemini-cli", "turn", "auto"),
    "opencode": About("opencode", "OpenCode", "opencode", "opencode auth login", "curl -fsSL https://opencode.ai/install | bash",
                      None),
}
ORDER = ("claude", "codex", "grok", "agy", "gemini", "opencode")

CLAUDE_EFFORTS = ["low", "medium", "high", "xhigh", "max"]
_CLAUDE_MODELS = [
    ("sonnet", "Sonnet (העדכני)"), ("opus", "Opus (העדכני)"), ("haiku", "Haiku (העדכני, מהיר)"),
    ("claude-fable-5-2", "Fable 5.2"), ("claude-opus-5-5", "Opus 5.5"), ("claude-sonnet-5-5", "Sonnet 5.5"),
    ("claude-haiku-5-5", "Haiku 5.5"),
]
# Antigravity lists its models from a server (`agy models`): this is the list until that answer is cached.
_AGY_STATIC = [
    ("gemini-4-neon-medium", "Gemini Neon (Medium)"), ("gemini-4-neon-low", "Gemini Neon (Low)"),
    ("gemini-4-neon-high", "Gemini Neon (High)"), ("gemini-4-carbon-medium", "Gemini Carbon (Medium)"),
    ("gemini-helium-medium", "Gemini Helium (Medium)"), ("claude-sonnet-5-5-medium", "Claude Sonnet 5.5 (Medium)"),
    ("claude-opus-5-5-medium", "Claude Opus 5.5 (Medium)"),
]
AGY_EFFORTS = ["none", "low", "medium", "high", "xhigh", "max"]
_GEMINI_STATIC = [("auto", "אוטומטי"), ("gemini-3.5-flash", "Gemini 3.5 Flash"), ("gemini-2.5-pro", "Gemini 2.5 Pro"),
                  ("gemini-3.1-flash-lite", "Gemini 3.1 Flash Lite")]

_lock = threading.RLock()
_signed_cache: dict[str, tuple[float, bool | None]] = {}
_refreshing: set[str] = set()


# ---------------------------------------------------------------- finding the CLIs

def find_tool(command: str) -> str:
    p = shutil.which(command)
    if p and os.path.isfile(p):
        return p
    for d in SEARCH_DIRS:
        c = os.path.join(os.path.expanduser(d), command)
        if os.path.isfile(c) and os.access(c, os.X_OK):
            return c
    return ""


def _node_dirs() -> list[str]:
    dirs = []
    node = shutil.which("node")
    if node:
        dirs.append(os.path.dirname(node))
    dirs += sorted(glob.glob(os.path.expanduser("~/.nvm/versions/node/*/bin")), reverse=True)[:1]
    return dirs


def tools_env() -> dict[str, str]:
    """PATH with the places agent CLIs (and node, which codex / gemini run on) live — an app opened from Finder
    gets a bare PATH."""
    env = dict(os.environ)
    parts = [os.path.expanduser(d) for d in SEARCH_DIRS] + _node_dirs() + env.get("PATH", "").split(":")
    seen: list[str] = []
    for p in parts:
        if p and p not in seen:
            seen.append(p)
    env["PATH"] = ":".join(seen)
    env.setdefault("NO_COLOR", "1")
    return env


def installed(hid: str) -> bool:
    a = AGENTS.get(hid)
    return bool(a and find_tool(a.command))


# ---------------------------------------------------------------- signed in? (files and env only)

def _read_json(path: Path) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return None


def _signed_in_now(hid: str) -> bool | None:
    env = os.environ
    if hid == "claude":
        if env.get("ANTHROPIC_API_KEY"):
            return True
        d = _read_json(HOME / ".claude.json")
        if isinstance(d, dict):
            return bool(d.get("oauthAccount")) or None
        return None
    if hid == "codex":
        return (HOME / ".codex" / "auth.json").is_file() or bool(env.get("CODEX_API_KEY"))
    if hid == "grok":
        return (HOME / ".grok" / "auth.json").is_file() or bool(env.get("XAI_API_KEY"))
    if hid == "agy":
        return (HOME / ".gemini" / "antigravity-cli" / "antigravity-oauth-token").is_file()
    if hid == "gemini":
        s = _read_json(HOME / ".gemini" / "settings.json") or {}
        kind = (((s.get("security") or {}).get("auth") or {}).get("selectedType")) or s.get("selectedAuthType") or ""
        if kind == "oauth-personal":
            return (HOME / ".gemini" / "oauth_creds.json").is_file()
        if kind == "gemini-api-key":
            return bool(env.get("GEMINI_API_KEY"))
        if kind == "vertex-ai":
            return bool(env.get("GOOGLE_API_KEY") or (env.get("GOOGLE_CLOUD_PROJECT") and env.get("GOOGLE_CLOUD_LOCATION")))
        return False if kind == "" else None
    if hid == "opencode":
        return (HOME / ".local" / "share" / "opencode" / "auth.json").is_file() or None
    return None


def signed_in(hid: str) -> bool | None:
    now = time.time()
    with _lock:
        hit = _signed_cache.get(hid)
        if hit and now - hit[0] < SIGNED_IN_TTL_S:
            return hit[1]
    v = _signed_in_now(hid)
    with _lock:
        _signed_cache[hid] = (now, v)
    return v


def sign_in_hint(hid: str) -> str:
    a = AGENTS.get(hid)
    if a is None:
        return ""
    if not installed(hid):
        return f"{a.name} לא מותקן. כדי להתקין: פתח את הטרמינל והקלד  {a.install}"
    return f"כדי להתחבר ל-{a.name}: פתח את הטרמינל, הקלד  {a.sign_in}  והתחבר עם החשבון שלך."


# ---------------------------------------------------------------- models

def _model(mid: str, name: str, efforts: list[str], vision: bool = True) -> dict[str, Any]:
    return {"id": mid, "name": name or mid, "efforts": list(efforts), "vision": bool(vision)}


def _cache_load() -> dict[str, Any]:
    d = _read_json(CACHE_FILE)
    return d if isinstance(d, dict) else {}


def _cache_put(hid: str, models: list[dict[str, Any]]) -> None:
    with _lock:
        d = _cache_load()
        d[hid] = {"t": time.time(), "models": models}
        try:
            tmp = CACHE_FILE.with_suffix(".tmp")
            tmp.write_text(json.dumps(d, ensure_ascii=False, indent=1), encoding="utf-8")
            tmp.replace(CACHE_FILE)
        except Exception:
            pass


def _codex_models() -> list[dict[str, Any]]:
    d = _read_json(HOME / ".codex" / "models_cache.json") or {}
    out = []
    for m in d.get("models") or []:
        if m.get("visibility") != "list" or not m.get("slug"):
            continue
        efforts = [e.get("effort") if isinstance(e, dict) else e for e in m.get("supported_reasoning_levels") or []]
        efforts = [e for e in efforts if isinstance(e, str) and e not in ("persistent",)]
        vision = "image" in (m.get("input_modalities") or ["text", "image"])
        out.append(_model(m["slug"], m.get("display_name") or m["slug"], efforts, vision))
    return out


def _codex_default() -> str:
    try:
        txt = (HOME / ".codex" / "config.toml").read_text(encoding="utf-8")
        m = re.search(r'(?m)^\s*model\s*=\s*"([^"]+)"', txt)
        if m:
            return m.group(1)
    except Exception:
        pass
    ms = _codex_models()
    return ms[0]["id"] if ms else ""


def _grok_models() -> list[dict[str, Any]]:
    d = _read_json(HOME / ".grok" / "models_cache.json") or {}
    out = []
    for mid, m in (d.get("models") or {}).items():
        info = m.get("info") or {}
        if info.get("hidden"):
            continue
        efforts = [e.get("id") for e in info.get("reasoning_efforts") or [] if isinstance(e, dict) and e.get("id")]
        order = {e: i for i, e in enumerate(["none", "minimal", "low", "medium", "high", "xhigh", "max"])}
        efforts.sort(key=lambda e: order.get(e, 99))
        out.append(_model(mid, info.get("name") or mid, efforts, True))
    return out or [_model("grok-4.6", "Grok 4.6", ["low", "medium", "high", "xhigh"])]


def _grok_default_effort() -> str:
    d = _read_json(HOME / ".grok" / "models_cache.json") or {}
    for _mid, m in (d.get("models") or {}).items():
        e = (m.get("info") or {}).get("reasoning_effort")
        if e:
            return str(e)
    return ""


def _parse_agy_models(text: str) -> list[dict[str, Any]]:
    out = []
    for line in text.splitlines():
        parts = line.strip().split("\t")
        if len(parts) >= 2 and re.fullmatch(r"[\w.\-]+", parts[0]):
            out.append(_model(parts[0], parts[1].strip(), AGY_EFFORTS, True))
    return out


def _parse_gemini_models(text: str) -> list[dict[str, Any]]:
    out = []
    for line in text.splitlines():
        m = re.match(r"^([\w.\-]+) \((.+)\)\s*$", line.strip())
        if m:
            out.append(_model(m.group(1), "אוטומטי" if m.group(1) == "auto" else m.group(2), [], True))
    return out


def _parse_opencode_models(text: str) -> list[dict[str, Any]]:
    return [_model(l.strip(), l.strip(), [], False) for l in text.splitlines() if re.fullmatch(r"[\w.\-]+/[\w.\-:]+", l.strip())]


_ASKERS: dict[str, tuple[list[str], Callable[[str], list[dict[str, Any]]]]] = {
    "agy": (["models"], _parse_agy_models),
    "gemini": (["--list-models"], _parse_gemini_models),
    "opencode": (["models"], _parse_opencode_models),
}


def _refresh_models(hid: str) -> None:
    exe = find_tool(AGENTS[hid].command)
    args, parse = _ASKERS[hid]
    try:
        out = subprocess.run([exe, *args], capture_output=True, text=True, timeout=25, env=tools_env(),
                             stdin=subprocess.DEVNULL, cwd=str(HOME)).stdout
        models = parse(out)
        if models:
            _cache_put(hid, models)
    except Exception:
        pass
    finally:
        with _lock:
            _refreshing.discard(hid)


def _asked_models(hid: str, static: list[dict[str, Any]], background: bool = True) -> list[dict[str, Any]]:
    """Models a CLI has to ask its server for: from the cache; a stale or missing cache is refreshed in the
    background (never blocks the settings page)."""
    entry = _cache_load().get(hid) or {}
    fresh = time.time() - float(entry.get("t", 0)) < CACHE_TTL_S
    if not fresh and installed(hid):
        with _lock:
            go = hid not in _refreshing
            _refreshing.add(hid)
        if go:
            if background:
                threading.Thread(target=_refresh_models, args=(hid,), daemon=True, name=f"models-{hid}").start()
            else:
                _refresh_models(hid)
    return entry.get("models") or static


def models(hid: str) -> list[dict[str, Any]]:
    if hid == "claude":
        return [_model(i, n, CLAUDE_EFFORTS) for i, n in _CLAUDE_MODELS]
    if hid == "codex":
        return _codex_models()
    if hid == "grok":
        return _grok_models()
    if hid == "agy":
        return _asked_models("agy", [_model(i, n, AGY_EFFORTS) for i, n in _AGY_STATIC])
    if hid == "gemini":
        return _asked_models("gemini", [_model(i, n, []) for i, n in _GEMINI_STATIC])
    if hid == "opencode":
        return _asked_models("opencode", []) if installed("opencode") else []
    return []


def default_model(hid: str) -> str:
    if hid == "claude":
        return str(getattr(settings, "live_model", "") or "sonnet")
    if hid == "codex":
        return _codex_default()
    if hid == "grok":
        ms = _grok_models()
        return ms[0]["id"] if ms else ""
    if hid == "agy":
        s = _read_json(HOME / ".gemini" / "antigravity-cli" / "settings.json") or {}
        name = str(s.get("model") or "")
        for m in models("agy"):
            if name and (m["name"] == name or m["id"] == name):
                return m["id"]
        return _AGY_STATIC[0][0]
    return AGENTS[hid].default_model if hid in AGENTS else ""


def default_effort(hid: str) -> str:
    if hid == "grok":
        return _grok_default_effort()
    return AGENTS[hid].default_effort if hid in AGENTS else ""


def model_info(hid: str, mid: str) -> dict[str, Any] | None:
    return next((m for m in models(hid) if m["id"] == mid), None)


def can_see(hid: str, mid: str) -> bool:
    if AGENTS.get(hid) is None or AGENTS[hid].live is None:
        return False
    m = model_info(hid, mid)
    return True if m is None else bool(m.get("vision", True))  # a model typed by hand: assume it can


# ---------------------------------------------------------------- the public API

def list_harnesses() -> list[dict[str, Any]]:
    out = []
    for hid in ORDER:
        a = AGENTS[hid]
        inst = installed(hid)
        out.append({
            "id": hid, "name": a.name, "installed": inst,
            "signed_in": signed_in(hid) if inst else False,
            "models": models(hid), "default_model": default_model(hid), "default_effort": default_effort(hid),
            "sign_in_hint": sign_in_hint(hid), "live": bool(a.live),
        })
    return out


def resolve(hid: str | None = None) -> tuple[str, str, str]:
    """(harness, model, effort) for this harness from the settings; "" in the settings = the agent's default."""
    h = hid or str(getattr(settings, "harness", "claude") or "claude")
    if h not in AGENTS:
        h = "claude"
    model = str((getattr(settings, "harness_models", {}) or {}).get(h) or "") or default_model(h)
    effort = str((getattr(settings, "harness_efforts", {}) or {}).get(h) or "") or default_effort(h)
    m = model_info(h, model)
    if m is not None and m["efforts"] and effort and effort not in m["efforts"]:
        effort = default_effort(h) if default_effort(h) in m["efforts"] else ""
    if m is not None and not m["efforts"]:
        effort = "" if h != "agy" else effort
    return h, model, effort


def current() -> dict[str, Any]:
    h, model, effort = resolve()
    return {"harness": h, "model": model, "effort": effort}


def set_harness(hid: str, model: str = "", effort: str = "") -> dict[str, Any]:
    """Switch agent. model / effort "" = keep the one chosen before for that agent; "default" = its own default."""
    from core import settings_store

    hid = (hid or "").strip()
    if hid not in AGENTS:
        raise ValueError(f"אין סוכן בשם {hid}")
    changes: dict[str, Any] = {"harness": hid}
    if model:
        changes["harness_models"] = {hid: "" if model == "default" else model}
    if effort:
        changes["harness_efforts"] = {hid: "" if effort == "default" else effort}
    settings_store.update(changes)
    return current()


# ---------------------------------------------------------------- explaining an agent's error

def explain(hid: str, error: str) -> str:
    """An agent's own error, as one plain Hebrew sentence he can act on."""
    a = AGENTS.get(hid) or AGENTS["claude"]
    said = (error or "").lower()
    if any(w in said for w in ("not logged in", "not signed in", "/login", "unauthorized", "401", "authenticat",
                               "token expired", "token has expired", "log in again", "sign in again", "no_credential",
                               "must specify", "google_cloud_project")):
        return f"{a.name} לא מחובר במחשב הזה. פתח את הטרמינל, הקלד {a.sign_in} והתחבר."
    if any(w in said for w in ("rate limit", "quota", "usage limit", "credit", "billing", "exceeded", "429")):
        return f"נגמרה המכסה של {a.name} כרגע. אפשר לעבור לסוכן אחר או לנסות אחר כך."
    if any(w in said for w in ("model is not supported", "model_not_found", "invalid model", "does not exist", "not have access")):
        return f"החשבון שלך ב-{a.name} לא יכול להשתמש במודל שנבחר. בחר מודל אחר בהגדרות."
    if any(w in said for w in ("unknown option", "unexpected argument", "unrecognized", "unknown argument")):
        return f"הגרסה של {a.name} ישנה מדי. כדאי לעדכן אותה."
    return ""


def quota_or_login(error: str) -> bool:
    m = (error or "").lower()
    return any(w in m for w in ("limit", "quota", "usage", "log in", "login", "authenticat", "not logged", "not signed",
                                "credit", "billing", "unauthorized", "google_cloud_project"))


# ---------------------------------------------------------------- reading their streams

class StreamReader:
    """One JSON line of an agent's output → events:
       ("text", s)   a piece of what it writes (to show / to split into command lines)
       ("break", "") what came before is a finished message (a tool call follows, or a step ended)
       ("end", {"is_error": bool, "result": final text, "error": str, "tokens": int})"""

    def __init__(self, kind: str) -> None:
        self.kind = kind            # claude (also grok) | codex | gemini | agy
        self.final = ""             # the agent's last whole message
        self._cur = ""              # what it is writing now
        self._deltas = False
        self.error = ""
        self.ended = False

    def _text(self, s: str) -> list[tuple[str, Any]]:
        self._cur += s
        return [("text", s)]

    def _break(self) -> list[tuple[str, Any]]:
        if self._cur.strip():
            self.final = self._cur
        self._cur = ""
        return [("break", "")]

    def _end(self, is_error: bool, result: str = "", tokens: int = 0) -> list[tuple[str, Any]]:
        if self._cur.strip():
            self.final = self._cur
        self.ended = True
        return [("end", {"is_error": is_error, "result": (result or self.final or "").strip(),
                         "error": self.error if is_error else "", "tokens": tokens})]

    def feed(self, ev: dict[str, Any]) -> list[tuple[str, Any]]:
        try:
            return getattr(self, "_feed_" + self.kind)(ev)
        except Exception:
            return []

    # Claude Code and grok's streaming-messages-json (the same Messages wire format)
    def _feed_claude(self, ev: dict[str, Any]) -> list[tuple[str, Any]]:
        kind = ev.get("type")
        if kind == "stream_event":
            e = ev.get("event") or {}
            d = e.get("delta") or {}
            if d.get("type") == "text_delta":
                self._deltas = True
                return self._text(d.get("text", ""))
            if e.get("type") == "content_block_start" and (e.get("content_block") or {}).get("type") == "tool_use":
                return self._break()
            return []
        if kind == "assistant":
            content = (ev.get("message") or {}).get("content") or []
            out: list[tuple[str, Any]] = []
            if not self._deltas:
                for c in content:
                    if c.get("type") == "text" and c.get("text"):
                        out += self._text(c["text"] + "\n")
            if any(c.get("type") == "tool_use" for c in content):
                out += self._break()
            return out
        if kind == "result":
            u = ev.get("usage") or {}
            tokens = sum(int(u.get(k, 0) or 0) for k in ("input_tokens", "cache_read_input_tokens",
                                                        "cache_creation_input_tokens", "output_tokens"))
            is_err = bool(ev.get("is_error"))
            if is_err:
                self.error = str(ev.get("result") or ev.get("errors") or ev.get("subtype") or "error")[:400]
            return self._end(is_err, str(ev.get("result") or "") if not is_err else "", tokens)
        return []

    def _feed_codex(self, ev: dict[str, Any]) -> list[tuple[str, Any]]:
        kind = ev.get("type")
        if kind in ("item.completed", "item.updated") and (ev.get("item") or {}).get("type") == "agent_message":
            if kind == "item.updated":
                return []
            text = str(ev["item"].get("text") or "")
            out = self._text(text + "\n")
            return out + self._break()
        if kind == "item.started" and (ev.get("item") or {}).get("type") not in ("agent_message", "reasoning"):
            return self._break()
        if kind == "error":
            self.error = str(ev.get("message") or "")[:400]
            return []
        if kind == "turn.failed":
            self.error = str((ev.get("error") or {}).get("message") or self.error or "codex failed")[:400]
            return self._end(True)
        if kind == "turn.completed":
            u = ev.get("usage") or {}
            return self._end(False, tokens=int(u.get("input_tokens", 0) or 0) + int(u.get("output_tokens", 0) or 0))
        return []

    def _feed_gemini(self, ev: dict[str, Any]) -> list[tuple[str, Any]]:
        kind = ev.get("type")
        if kind == "message" and ev.get("role") == "assistant":
            return self._text(str(ev.get("content") or "") + ("" if ev.get("delta") else "\n"))
        if kind == "tool_use":
            return self._break()
        if kind == "error":
            self.error = str(ev.get("message") or ev.get("error") or "")[:400]
            return []
        if kind == "result":
            ok = str(ev.get("status") or "success") == "success"
            if not ok:
                err = ev.get("error") or {}
                self.error = str(err.get("message") if isinstance(err, dict) else err or self.error or "error")[:400]
            stats = ev.get("stats") or {}
            return self._end(not ok, tokens=int(stats.get("total_tokens", 0) or 0))
        return []

    def _feed_agy(self, ev: dict[str, Any]) -> list[tuple[str, Any]]:
        # A step's text is held until the next event: text followed by a tool call is narration ("let me open the
        # picture"), not an answer — dropped, so a line like "Open the file…" never becomes an `open` command.
        kind = ev.get("event")
        out: list[tuple[str, Any]] = []
        held = getattr(self, "_held", "")
        if kind == "step_update":
            s = ev.get("step_update") or {}
            if s.get("step_type") == "tool":
                self._held = ""
                self._step = ""
                return self._break() if s.get("state") == "ACTIVE" else []
            if held:
                out += self._text(held) + self._break()
                self._held = ""
            if s.get("step_type") == "agent_response":
                self._step = getattr(self, "_step", "") + str(s.get("text_delta") or "")
                if s.get("state") == "DONE":
                    self._held, self._step = self._step, ""
            return out
        if kind == "result":
            pending = held + getattr(self, "_step", "")
            if pending:
                out += self._text(pending) + self._break()
            self._held = self._step = ""
            r = ev.get("result") or {}
            ok = str(r.get("status") or "") == "SUCCESS"
            if not ok:
                self.error = str(r.get("error") or r.get("finished_reason") or "error")[:400]
            u = r.get("usage") or {}
            return out + self._end(not ok, str(r.get("response") or "") if ok else "",
                                   int(u.get("total_tokens", 0) or 0) + int(u.get("cache_read_tokens", 0) or 0))
        return out


READER_KIND = {"claude": "claude", "grok": "claude", "codex": "codex", "gemini": "gemini", "agy": "agy", "opencode": "plain"}


# ---------------------------------------------------------------- commands

def _effort_ok(hid: str, model: str, effort: str) -> str:
    if not effort:
        return ""
    m = model_info(hid, model)
    if m is not None and m["efforts"] and effort not in m["efforts"]:
        return ""
    if m is not None and not m["efforts"] and hid not in ("agy",):
        return ""
    return effort


def live_turn_command(hid: str, model: str, effort: str, prompt: str, image_path: str, image_b64: str) -> list[str]:
    """A one-picture headless run for the live screen engine (codex / grok / gemini). It must only write command
    lines: no tools, no edits, nothing that asks for approval."""
    exe = find_tool(AGENTS[hid].command)
    effort = _effort_ok(hid, model, effort)
    if hid == "codex":
        cmd = [exe, "exec", "--json", "--skip-git-repo-check", "--ephemeral", "--sandbox", "read-only", "-C", str(LIVE_DIR)]
        if model:
            cmd += ["-m", model]
        if effort:
            cmd += ["-c", f"model_reasoning_effort={effort}"]
        return cmd + ["-i", image_path, "--", prompt]
    if hid == "grok":
        body = {"type": "acp", "content": [{"type": "image", "data": image_b64, "mimeType": "image/jpeg"},
                                           {"type": "text", "text": prompt}]}
        cmd = [exe, "--prompt-json", json.dumps(body, ensure_ascii=False), "--output-format", "streaming-messages-json",
               "--include-partial-messages", "--no-subagents", "--disable-web-search", "--max-turns", "1",
               "--cwd", str(LIVE_DIR), "--no-auto-update"]
        if model:
            cmd += ["-m", model]
        if effort:
            cmd += ["--effort", effort]
        return cmd
    if hid == "gemini":
        cmd = [exe, "-p", f"@{os.path.basename(image_path)} {prompt}", "-o", "stream-json", "--skip-trust",
               "--approval-mode", "plan"]
        if model and model != "auto":
            cmd += ["-m", model]
        return cmd
    raise ValueError(f"{hid} has no one-turn live mode")


def agy_stream_command(model: str, effort: str) -> list[str]:
    """Antigravity kept open: one NDJSON message per line on stdin, a turn for each. It can't take a picture in
    the message, so it opens the picture file itself; only reading is allowed."""
    cmd = [find_tool("agy"), "--input-format", "stream-json", "--output-format", "stream-json", "--mode", "plan",
           "--disable-slash-commands"]
    if model:
        cmd += ["--model", model]
    if effort:
        cmd += ["--effort", effort]
    return cmd + ["-p", ""]


AGENT_NOTE = ("\n\n---\nאתה עובד בשביל מירי, עוזרת קולית במק של המשתמש. ענה בעברית, קצר ופשוט (משפט עד שלושה), בלי מונחים טכניים "
              "ובלי קוד אלא אם ביקש. התשובה מוצגת לו כטקסט קצר. אל תשלח הודעות, אל תשלם, אל תמחק קבצים ואל תעשה שום דבר "
              "שאי אפשר לבטל — אם זה מה שצריך, אמור במשפט אחד מה צריך לעשות ושמירי תבקש ממנו אישור. "
              "בחיפוש קובץ או תיקייה (mdfind, Glob): שם בעברית עשוי להיות שמור באותיות לועזיות (מצגת מעבר → matzeget-maavar), "
              "ומילים שנשמעו בתמלול עשויות להיות משובשות — חפש גם חלקי מילים ותעתיק, ותן את הנתיב המלא של מה שמצאת.")
AGENT_NOTE_SAFE = (" אין לך הרשאה לשנות קבצים או להריץ פקודות שמשנות משהו. אם המשימה צריכה את זה, אל תנסה לעקוף — "
                   "אמור במשפט אחד: \"כדי לעשות את זה צריך להפעיל גישה מלאה לסוכן בהגדרות של מירי.\"")


def agent_command(hid: str, model: str, effort: str, prompt: str, full_access: bool) -> list[str]:
    """A headless run for non-screen work, in the home folder. Full access → that CLI's skip-approvals flag;
    otherwise its safe mode (read-only / anything that needs a yes is refused, since nobody can answer)."""
    exe = find_tool(AGENTS[hid].command)
    effort = _effort_ok(hid, model, effort)
    if hid == "claude":
        cmd = [exe, "-p", prompt, "--output-format", "stream-json", "--verbose", "--include-partial-messages",
               "--no-session-persistence", "--permission-mode", "bypassPermissions" if full_access else "default"]
        if not full_access:
            cmd += ["--disallowedTools", "Bash(rm *)", "Write", "Edit", "NotebookEdit"]
            cmd += ["--allowedTools", "Bash(mdfind:*)", "Bash(ls:*)", "Bash(mdls:*)", "Glob", "Grep", "Read"]  # finding files is read-only
        if model:
            cmd += ["--model", model]
        if effort:
            cmd += ["--effort", effort]
        return cmd
    if hid == "codex":
        cmd = [exe, "exec", "--json", "--skip-git-repo-check", "--ephemeral", "-C", str(WORK_DIR)]
        cmd += ["--dangerously-bypass-approvals-and-sandbox"] if full_access else ["--sandbox", "read-only"]
        if model:
            cmd += ["-m", model]
        if effort:
            cmd += ["-c", f"model_reasoning_effort={effort}"]
        return cmd + ["--", prompt]
    if hid == "grok":
        cmd = [exe, "-p", prompt, "--output-format", "streaming-messages-json", "--include-partial-messages",
               "--cwd", str(WORK_DIR), "--no-auto-update", "--permission-mode", "bypassPermissions" if full_access else "default"]
        if model:
            cmd += ["-m", model]
        if effort:
            cmd += ["--effort", effort]
        return cmd
    if hid == "agy":
        cmd = [exe, "--output-format", "stream-json", "--disable-slash-commands", "--print-timeout", "540s"]
        cmd += ["--dangerously-skip-permissions"] if full_access else ["--settings", json.dumps({"toolPermission": "strict"}), "--mode", "plan"]
        if model:
            cmd += ["--model", model]
        if effort:
            cmd += ["--effort", effort]
        return cmd + ["-p", prompt]
    if hid == "gemini":
        cmd = [exe, "-p", prompt, "-o", "stream-json", "--skip-trust", "--approval-mode", "yolo" if full_access else "plan"]
        if model and model != "auto":
            cmd += ["-m", model]
        return cmd
    if hid == "opencode":
        cmd = [exe, "run", prompt]
        if model:
            cmd += ["-m", model]
        return cmd
    raise ValueError(hid)


def spawn(cmd: list[str], cwd: str | Path, stdin: bool = False) -> subprocess.Popen:
    return subprocess.Popen(cmd, stdin=subprocess.PIPE if stdin else subprocess.DEVNULL, stdout=subprocess.PIPE,
                            stderr=subprocess.PIPE, text=True, cwd=str(cwd), env=tools_env(), bufsize=1,
                            start_new_session=True)


def kill(proc: subprocess.Popen | None) -> None:
    if proc is None or proc.poll() is not None:
        return
    try:
        os.killpg(proc.pid, signal.SIGTERM)
    except Exception:
        try:
            proc.terminate()
        except Exception:
            pass


def tail_stderr(proc: subprocess.Popen, keep: int = 8) -> list[str]:
    """Collect the last lines an agent writes to stderr (when it won't start, they say why)."""
    lines: list[str] = []

    def go() -> None:
        try:
            assert proc.stderr is not None
            for line in proc.stderr:
                lines.append(line.rstrip()[:400])
                del lines[:-keep]
        except Exception:
            pass

    threading.Thread(target=go, daemon=True).start()
    return lines


def run_headless(hid: str, model: str, effort: str, prompt: str, full_access: bool,
                 on_event: Callable[[str, Any], None] | None = None, abort: threading.Event | None = None,
                 timeout: float = 600.0, quiet_timeout: float = 240.0) -> dict[str, Any]:
    """Run non-screen work on an agent CLI. → {"ok", "text", "error", "explained"}"""
    if not installed(hid):
        return {"ok": False, "text": "", "error": "not installed", "explained": sign_in_hint(hid)}
    cmd = agent_command(hid, model, effort, prompt, full_access)
    proc = spawn(cmd, WORK_DIR)
    err_lines = tail_stderr(proc)
    reader = StreamReader(READER_KIND.get(hid, "claude"))
    plain: list[str] = []
    last = [time.time()]
    result: dict[str, Any] | None = None
    done = threading.Event()

    def watchdog() -> None:
        t0 = time.time()
        while not done.wait(0.25):
            if (abort is not None and abort.is_set()) or time.time() - t0 > timeout or time.time() - last[0] > quiet_timeout:
                kill(proc)
                return

    threading.Thread(target=watchdog, daemon=True).start()
    try:
        assert proc.stdout is not None
        for line in proc.stdout:
            last[0] = time.time()
            if reader.kind == "plain":
                plain.append(line)
                continue
            try:
                ev = json.loads(line)
            except json.JSONDecodeError:
                continue
            for kind, item in reader.feed(ev):
                if on_event is not None and kind != "end":
                    try:
                        on_event(kind, item)
                    except Exception:
                        pass
                if kind == "end":
                    result = item
        proc.wait(timeout=10)
    except Exception as e:
        reader.error = reader.error or str(e)
    finally:
        done.set()
        kill(proc)
    if abort is not None and abort.is_set():
        return {"ok": False, "text": "", "error": "aborted", "explained": ""}
    if reader.kind == "plain":
        text = "".join(plain).strip()
        ok = proc.returncode == 0 and bool(text)
        err = "" if ok else ("\n".join(err_lines) or "no answer")
        return {"ok": ok, "text": text, "error": err, "explained": explain(hid, err) if err else ""}
    if result is None:
        err = reader.error or "\n".join(err_lines[-4:]) or "the agent stopped without an answer"
        return {"ok": False, "text": reader.final.strip(), "error": err, "explained": explain(hid, err)}
    if result["is_error"]:
        err = result.get("error") or "\n".join(err_lines[-4:]) or "error"
        return {"ok": False, "text": "", "error": err, "explained": explain(hid, err)}
    return {"ok": bool(result["result"]), "text": result["result"], "error": "" if result["result"] else "empty answer",
            "explained": ""}


def agent_ready(hid: str | None = None) -> tuple[bool, str]:
    """Can non-screen work go to this agent now? → (ok, reason)."""
    h = hid or resolve()[0]
    if not installed(h):
        return False, f"{h} not installed"
    if signed_in(h) is False:
        return False, f"{h} not signed in"
    return True, ""


def live_ready(hid: str | None = None) -> tuple[bool, str]:
    """Can the live screen engine run on this agent? → (ok, reason)."""
    h, model, _e = resolve(hid)
    if AGENTS[h].live is None:
        return False, f"{AGENTS[h].name} can't run the live screen engine"
    if not installed(h):
        return False, f"{AGENTS[h].name} not installed"
    if signed_in(h) is False:
        return False, f"{AGENTS[h].name} not signed in"
    if not can_see(h, model):
        return False, f"{AGENTS[h].name} model {model} can't see pictures"
    return True, ""
