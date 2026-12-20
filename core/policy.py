"""Miri's safety policy engine.

Every action the model wants to take is classified here, deterministically, from the real tool
name and arguments. The model's own opinion of the risk is never trusted to lower it.

Risk levels:
  safe     — read-only, no side effects (list, read, look at the screen)
  low      — harmless side effects (open an app or URL, volume, wait, scroll)
  medium   — changes state (type, click, write a file, quit an app, create a note)
  high     — hard to undo or leaves the Mac (send a message, trash files, sudo, pay, submit)
  blocked  — never runs, whatever the user or the model says
"""

from __future__ import annotations

import os
import re
import shlex
from dataclasses import dataclass
from pathlib import Path
from typing import Any

RISK_RANK = {"safe": 0, "low": 1, "medium": 2, "high": 3, "blocked": 4}
RISK_HE = {"safe": "בטוח", "low": "נמוך", "medium": "בינוני", "high": "גבוה", "blocked": "חסום"}

HOME = str(Path.home())

# ---------------------------------------------------------------- terminal

BLOCKED_CMD_PATTERNS: list[tuple[str, str]] = [
    (r"\brm\s+(-[a-zA-Z]*\s+)*(/|~/?|\$HOME/?|/\*|~/\*|\$HOME/\*)(\s|$)", "מחיקת תיקיית השורש או הבית"),
    (r"\brm\s+(-[a-zA-Z]*\s+)*(/System|/usr|/bin|/sbin|/Library|/Applications|/private|/etc|/var)(/|\s|$)", "מחיקת קבצי מערכת"),
    (r"\bmkfs(\.\w+)?\b", "פרמוט דיסק"),
    (r"\bdiskutil\s+(erase\w*|zeroDisk|randomDisk|secureErase|partitionDisk|reformat)\b", "מחיקת/פרמוט דיסק"),
    (r"\bdd\b.*\bof=/dev/", "כתיבה ישירה לדיסק"),
    (r">\s*/dev/(r?disk|sd)", "כתיבה ישירה לדיסק"),
    (r"\bcsrutil\s+disable\b", "כיבוי הגנת המערכת (SIP)"),
    (r"\bspctl\s+--master-disable\b", "כיבוי Gatekeeper"),
    (r":\(\)\s*\{\s*:\|:&\s*\};:", "fork bomb"),
    (r"\bsecurity\s+(dump-keychain|find-(generic|internet)-password\b.*\s-[a-zA-Z]*[wg])", "חשיפת סיסמאות מה-Keychain"),
    (r"(~|\$HOME|/Users/[^/\s]+)/\.ssh/id_[a-z0-9]+(?!\.pub)\b", "גישה למפתחות SSH פרטיים"),
    (r"\bchmod\s+(-R\s+)?[0-7]*777\s+(/|~)(\s|$)", "פתיחת הרשאות לכל המערכת"),
    (r"\bnvram\b\s+\S+=", "שינוי NVRAM"),
    (r"\bfdesetup\s+disable\b", "כיבוי הצפנת FileVault"),
    (r"\bsocketfilterfw\b.*--setglobalstate\s+off\b", "כיבוי חומת האש"),
    (r"\bpfctl\s+(-[a-zA-Z]*\s+)*-d\b", "כיבוי חומת האש"),
    (r"\bdefaults\s+write\b.*\b(alf|firewall)\b.*\bglobalstate\s+(-int\s+)?0\b", "כיבוי חומת האש"),
    (r"\bdscl\b.*\s-(delete|passwd|create|append)\b", "שינוי משתמשים/סיסמאות"),
]

HIGH_CMD_PATTERNS: list[tuple[str, str]] = [
    (r"\bsudo\b", "הרשאות מנהל (sudo)"),
    (r"\brm\b", "מחיקת קבצים לצמיתות"),
    (r"\bshred\b|\bsrm\b", "מחיקה בלתי הפיכה"),
    (r"\b(shutdown|reboot|halt)\b", "כיבוי/הפעלה מחדש"),
    (r"\bkillall\b|\bkill\s+-9\b|\bpkill\b", "סגירה כפויה של תהליכים"),
    (r"\b(chmod|chown)\s+-R\b", "שינוי הרשאות רקורסיבי"),
    (r"\bgit\s+push\b.*(--force|-f\b)", "git push בכוח"),
    (r"\bgit\s+(reset\s+--hard|clean\s+-[a-zA-Z]*f)", "מחיקת שינויים ב-git"),
    (r"\b(curl|wget)\b.*\|\s*(sudo\s+)?(sh|bash|zsh|python3?)\b", "הרצת סקריפט מהאינטרנט"),
    (r"\b(sh|bash|zsh|python3?)\b.*(<\(|\$\(|`)\s*(curl|wget)\b", "הרצת סקריפט מהאינטרנט"),
    (r"\b(curl|wget)\b.*(&&|;|\|\|).*\b(sh|bash|zsh|python3?|source|chmod\s+\+x)\b", "הורדה והרצה של סקריפט"),
    (r"\bdefaults\s+(write|delete)\b", "שינוי הגדרות מערכת"),
    (r"\blaunchctl\b", "שינוי שירותי רקע"),
    (r"\bcrontab\b", "שינוי משימות מתוזמנות"),
    (r"\bosascript\b.*administrator", "הרצה עם הרשאות מנהל"),
    # AppleScript that changes things bypasses every GUI check (a "close … saving no" once threw away an unsaved document)
    (r"\bosascript\b.*\b(saving\s+no|close|quit|delete|move|duplicate|make\s+new|set\b|save|empty|keystroke|key\s+code|click|send|do\s+shell\s+script|do\s+javascript|restart|shut\s*down|log\s+out)\b",
     "AppleScript שמשנה, סוגר או לוחץ"),
    (r"\b(npm|pnpm|yarn)\s+publish\b", "פרסום חבילה"),
    (r"\bgit\s+push\b", "דחיפה לשרת"),
    (r"(^|[\s;&|(])(ssh|scp|sftp)\s|\brsync\b.*\S:", "חיבור למחשב מרוחק"),
    (r"\bmv\b.*\s/dev/null", "השמדת קבצים"),
    (r"(^|[^>])>\s*[~/]", "דריסת קובץ"),
]

MEDIUM_CMD_PATTERNS: list[tuple[str, str]] = [
    (r"\b(mv|cp|ln|mkdir|touch|rmdir)\b", "שינוי קבצים"),
    (r"\bgit\s+(commit|checkout|switch|merge|rebase|pull|stash|add|tag|branch\s+-[dD])", "שינוי ב-git"),
    (r"\b(npm|pnpm|yarn|pip3?|brew|gem|cargo|uv)\s+(install|uninstall|add|remove|upgrade|update|i)\b", "התקנת תוכנה"),
    (r"\bkill\b", "סגירת תהליך"),
    (r"(^|[\s;&|(])open(\s|$)", "פתיחת קבצים/אפליקציות"),  # the `open` command, not "open" inside a URL
    (r">>?", "כתיבה לקובץ"),
    (r"\b(sed|perl)\s+-i\b", "עריכת קבצים"),
    (r"\bchmod\b|\bchown\b", "שינוי הרשאות"),
    (r"\bdocker\s+(rm|rmi|stop|kill|run|compose)\b", "שינוי קונטיינרים"),
]

# Commands whose first word is purely informational. Anything else defaults to "medium".
READONLY_COMMANDS = {
    "ls", "pwd", "cat", "head", "tail", "less", "wc", "grep", "rg", "find", "mdfind", "which", "whoami",
    "date", "cal", "uptime", "pbpaste", "df", "du", "ps", "top", "echo", "printf", "file", "stat", "tree", "env",
    "uname", "sw_vers", "system_profiler", "pmset", "ifconfig", "networksetup", "ping", "dig", "nslookup",
    "host", "curl", "git", "diskutil", "hostname", "id", "groups", "lsof", "sort", "uniq", "cut", "awk",
    "jq", "basename", "dirname", "realpath", "md5", "shasum", "python3", "node", "npm", "brew", "pip3",
    "mdls", "defaults", "sysctl", "vm_stat", "ioreg", "say", "history", "type", "man", "tldr",
}
READONLY_SUBCOMMANDS = {
    "git": {"status", "log", "diff", "show", "branch", "remote", "config", "rev-parse", "ls-files", "blame", "shortlog", "describe", "tag"},
    "diskutil": {"list", "info", "apfs"},
    "npm": {"ls", "list", "view", "outdated", "--version", "-v"},
    "brew": {"list", "info", "search", "outdated", "--version", "config", "doctor"},
    "pip3": {"list", "show", "freeze", "--version"},
    "defaults": {"read", "domains", "read-type"},
    "python3": {"--version", "-V"},
    "node": {"--version", "-v"},
    "curl": None,  # read-only only when it does not write a file or post data (checked below)
}


def classify_command(command: str) -> tuple[str, str]:
    cmd = command.strip()
    if not cmd:
        return "safe", ""
    # Harmless redirections of output to nowhere should not look like file writes.
    cmd = re.sub(r"\s*(\d?&?>{1,2}\s*/dev/null|\d>&\d)", " ", cmd).strip()
    for pat, why in BLOCKED_CMD_PATTERNS:
        if re.search(pat, cmd, re.IGNORECASE):
            return "blocked", why
    for pat, why in HIGH_CMD_PATTERNS:
        if re.search(pat, cmd, re.IGNORECASE):
            return "high", why
    for pat, why in MEDIUM_CMD_PATTERNS:
        if re.search(pat, cmd):
            return "medium", why

    # Every segment of a pipeline / chain must be read-only to count as safe.
    segments = re.split(r"\|\||&&|;|\|", cmd)
    for seg in segments:
        seg = seg.strip()
        if not seg:
            continue
        try:
            words = shlex.split(seg)
        except ValueError:
            return "medium", "פקודה מורכבת"
        # Leading locale/timezone assignments (TZ=Asia/Tokyo date) are harmless; any other VAR=… stays suspicious.
        while words and re.fullmatch(r"(TZ|LANG|LC_[A-Z]+)=\S*", words[0]):
            words = words[1:]
        if not words:
            continue
        head = os.path.basename(words[0])
        if head not in READONLY_COMMANDS:
            return "medium", f"פקודה שאינה לקריאה בלבד ({head})"
        subs = READONLY_SUBCOMMANDS.get(head, "any")
        if head == "curl":
            if any(w in ("-o", "-O", "--output", "-d", "--data", "-X", "-T", "--upload-file", "-F") or w.startswith(("--data", "-XPOST")) for w in words[1:]):
                return "medium", "curl ששולח או כותב נתונים"
            continue
        if head in ("python3", "node") and len(words) > 1 and words[1] not in ("--version", "-V", "-v"):
            return "medium", "הרצת קוד"
        if subs not in ("any", None):
            sub = words[1] if len(words) > 1 else ""
            if sub and sub not in subs:
                return "medium", f"{head} {sub}"
        if head == "find" and any(w in ("-delete", "-exec", "-execdir", "-ok") for w in words):
            return "high", "find שמוחק או מריץ פקודות"
    return "safe", "פקודה לקריאה בלבד"


# ---------------------------------------------------------------- files

PROTECTED_PREFIXES = [
    "/System", "/usr", "/bin", "/sbin", "/private", "/etc", "/var", "/Library", "/Applications", "/cores", "/dev", "/Volumes",
    f"{HOME}/.ssh", f"{HOME}/.gnupg", f"{HOME}/Library/Keychains", f"{HOME}/Library/Cookies",
    f"{HOME}/Library/Application Support/Google/Chrome", f"{HOME}/Library/Mobile Documents",
]
SECRET_NAME_RE = re.compile(r"(^|/)(\.env(\..*)?|id_(rsa|ed25519|ecdsa|dsa)|.*\.pem|.*\.key|credentials(\.json)?|\.netrc|\.npmrc|\.pypirc)$", re.I)


def _norm(path: str) -> str:
    return os.path.realpath(os.path.expanduser(str(path or "")))


WRITABLE_EXCEPTIONS = ("/private/tmp", "/private/var/folders", "/tmp")


def classify_path_write(path: str) -> tuple[str, str]:
    p = _norm(path)
    if any(p.startswith(e + "/") for e in WRITABLE_EXCEPTIONS):
        return "medium", "תיקייה זמנית"
    if p in ("/", HOME, f"{HOME}/Desktop", f"{HOME}/Documents", f"{HOME}/Downloads", f"{HOME}/Library"):
        return "blocked", "תיקייה מרכזית שלמה"
    for pref in PROTECTED_PREFIXES:
        if p == pref or p.startswith(pref + "/"):
            return "blocked", f"נתיב מוגן ({pref})"
    if SECRET_NAME_RE.search(p):
        return "high", "קובץ סודות/מפתחות"
    return "medium", ""


def classify_path_read(path: str) -> tuple[str, str]:
    p = _norm(path)
    if re.search(r"/\.ssh/id_[a-z0-9]+$", p) or "/Library/Keychains" in p:
        return "blocked", "מפתחות פרטיים / Keychain"
    if SECRET_NAME_RE.search(p):
        return "high", "קובץ שעשוי להכיל סודות"
    return "safe", ""


# ---------------------------------------------------------------- GUI / web

SENSITIVE_WORDS = (
    "delete", "remove", "erase", "send", "submit", "pay", "purchase", "buy", "order", "checkout", "confirm payment",
    "transfer", "publish", "post", "unsubscribe", "deactivate", "uninstall", "format", "reset", "sign out", "log out",
    "don't save", "don’t save", "do not save", "discard", "אל תשמור", "אל תשמרי", "בלי לשמור", "מחק שינויים", "בטל שינויים",
    "מחק", "מחיקה", "הסר", "שלח", "שליחה", "תשלום", "שלם", "קנה", "רכוש", "הזמן", "העבר", "פרסם", "אפס", "התנתק", "בטל מנוי",
)
MESSAGING_WEB = ("web.whatsapp.com", "wa.me/", "api.whatsapp.com", "whatsapp.com/send", "web.telegram.org", "mail.google.com", "outlook.live.com", "outlook.office",
                 "messenger.com", "facebook.com/messages", "instagram.com/direct", "app.slack.com", "discord.com/channels",
                 "teams.microsoft.com", "x.com/messages", "linkedin.com/messaging")
MESSAGING_APPS = ("whatsapp", "messages", "mail", "slack", "telegram", "discord", "outlook", "signal", "teams", "messenger", "spark")
SECRET_INPUT_RE = re.compile(r"(password|passcode|סיסמ|cvv|\b\d{13,19}\b|כרטיס אשראי|credit card)", re.I)


def _has_sensitive(text: str) -> bool:
    low = (text or "").lower()
    return any(w in low for w in SENSITIVE_WORDS)


@dataclass
class Verdict:
    risk: str
    reason: str = ""

    @property
    def blocked(self) -> bool:
        return self.risk == "blocked"


# `open` on these runs code (scripts, apps, automations), so it is not a harmless "open a document"
OPEN_RUNS_CODE = (".command", ".sh", ".zsh", ".bash", ".tool", ".app", ".terminal", ".workflow", ".scpt", ".applescript",
                  ".jar", ".py", ".pl", ".rb", ".action", ".prefpane", ".mobileconfig", ".webloc", ".inetloc")


def classify_action(tool: str, args: dict[str, Any], base_risk: str, ctx: dict[str, Any] | None = None) -> Verdict:
    """Deterministic risk for one concrete tool call."""
    a = args or {}
    front = str((ctx or {}).get("frontmost_app", "")).lower()
    url = str((ctx or {}).get("browser_url", "")).lower()
    in_messaging = any(m in front for m in MESSAGING_APPS) or any(d in url for d in MESSAGING_WEB)
    blob = " ".join(str(v) for v in a.values())

    if tool in ("terminal_run", "terminal_open_window"):
        risk, why = classify_command(str(a.get("command", "")))
        if tool == "terminal_open_window" and risk == "safe":
            risk = "low"
        return Verdict(risk, why)

    if tool in ("fs_write", "fs_append", "fs_mkdir"):
        risk, why = classify_path_write(str(a.get("path", "")))
        if tool == "fs_write" and risk == "medium" and os.path.exists(_norm(str(a.get("path", "")))):
            return Verdict("medium", "דריסת קובץ קיים (נשמר גיבוי לביטול)")
        return Verdict(risk, why)
    if tool in ("fs_move", "fs_copy"):
        worst = Verdict("medium", "")
        for key in ("src", "dst"):
            r, why = classify_path_write(str(a.get(key, "")))
            if RISK_RANK[r] > RISK_RANK[worst.risk]:
                worst = Verdict(r, why)
        return worst
    if tool == "fs_trash":
        paths = a.get("paths") or [a.get("path", "")]
        for p in paths:
            r, why = classify_path_write(str(p))
            if r == "blocked":
                return Verdict("blocked", why)
        return Verdict("high", f"העברה לפח של {len(paths)} פריטים (ניתן לביטול)")
    if tool == "fs_read":
        r, why = classify_path_read(str(a.get("path", "")))
        return Verdict(r, why)

    if tool in ("gui_type", "browser_fill"):
        text = str(a.get("text", a.get("value", "")))
        if SECRET_INPUT_RE.search(blob):
            return Verdict("high", "הקלדת מידע רגיש (סיסמה/כרטיס)")
        if a.get("press_enter") or a.get("submit"):
            if in_messaging or tool == "browser_fill":
                return Verdict("high", "הקלדה ושליחה")
        if _has_sensitive(text) and a.get("press_enter"):
            return Verdict("high", "הקלדה עם פעולה רגישה")
        return Verdict("medium", "הקלדה")

    if tool == "gui_hotkey":
        keys = str(a.get("keys", "")).lower().replace(" ", "")
        if keys in ("enter", "return", "cmd+enter", "cmd+return") and in_messaging:
            return Verdict("high", "Enter באפליקציית הודעות = שליחה")
        if keys in ("cmd+backspace", "cmd+delete", "cmd+shift+backspace", "cmd+shift+delete", "cmd+alt+backspace"):
            return Verdict("high", "קיצור מחיקה")
        if keys in ("cmd+q", "cmd+w", "cmd+shift+w", "cmd+alt+esc", "ctrl+cmd+q"):
            return Verdict("medium", "סגירה")
        if keys in ("cmd+c", "cmd+a", "cmd+f", "cmd+l", "cmd+t", "escape", "esc", "tab", "up", "down", "left", "right", "pageup", "pagedown", "space", "cmd+space"):
            return Verdict("low", "")
        return Verdict("medium", "קיצור מקלדת")

    if tool in ("gui_click_xy", "gui_vision_click", "gui_click_element", "gui_click_ref", "browser_click", "gui_click_menu"):
        target = blob
        if tool == "gui_click_ref":
            target = str((ctx or {}).get("som_labels", {}).get(int(a.get("ref_id", -1) or -1), ""))
        if _has_sensitive(target):
            return Verdict("high", "לחיצה על פעולה רגישה")
        if tool == "gui_click_menu" and any(w in blob.lower() for w in ("quit", "close", "יציאה", "סגור")):
            return Verdict("medium", "סגירה דרך תפריט")
        return Verdict("medium", "לחיצה בממשק")

    if tool == "messages_send" or tool == "mail_send":
        return Verdict("high", "שליחת הודעה בשמך")

    if tool == "system_open_path":
        target = str(a.get("path", "")).lower().rstrip("/")
        if target.endswith((".pkg", ".mpkg", ".dmg")):
            return Verdict("high", "פתיחת קובץ התקנה")
        installed_app = target.endswith(".app") and os.path.dirname(os.path.expanduser(target)) in (
            "/applications", "/system/applications", "/system/applications/utilities", "/applications/utilities",
            os.path.expanduser("~/applications").lower())
        if target.endswith(OPEN_RUNS_CODE) and not installed_app:
            return Verdict("medium", "פתיחת קובץ שמריץ קוד")

    return Verdict(base_risk, "")


def needs_confirmation(risk: str, autonomy: str, plan_approved: bool) -> bool:
    if risk == "blocked":
        return True  # never reached — blocked actions are refused before this
    if risk == "safe":
        return False
    if autonomy == "cautious":
        return True
    if autonomy == "autonomous":
        return risk == "high"
    # balanced
    if risk == "low":
        return False
    if risk == "medium":
        return not plan_approved
    return True


SECRET_ARG_KEYS = re.compile(r"(password|token|secret|api[_-]?key|cvv)", re.I)


def redact(args: dict[str, Any]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for k, v in (args or {}).items():
        if SECRET_ARG_KEYS.search(k) or (isinstance(v, str) and SECRET_INPUT_RE.search(v)):
            out[k] = "•••"
        elif isinstance(v, str) and len(v) > 300:
            out[k] = v[:300] + "…"
        else:
            out[k] = v
    return out
