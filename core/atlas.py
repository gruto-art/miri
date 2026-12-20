"""Miri's Atlas: a local, bilingual (Hebrew/English) map of the whole Mac, a small and very fast RAG for navigation.

What it holds (SQLite + FTS5 trigram, ~/.miri/atlas.db):
  • every meaningful folder under the home folder (no Library, node_modules, .git, build output, venvs, hidden)
  • projects: folders with a project marker (.git, package.json, pyproject, CLAUDE.md...), with a one-line
    description (README / package.json / CLAUDE.md), tech tags in both languages, and their "family"
    (aishots, aishots-b2, aishots-wt: copies or worktrees of one project)
  • files: project-root files, and in ordinary folders the most recent files (capped per folder)
  • installed apps, with their localized (Hebrew) display names and the router's aliases
  • Chrome bookmarks
  • learned knowledge: nicknames the user gave a place (atlas_alias) and what Miri actually used (frecency)

Bilingual understanding, with no embedding model (the disk is nearly full):
  1. a Hebrew↔English dictionary of everyday words (הורדות↔downloads, כיסאות↔chairs, בוט↔bot, ...)
  2. a phonetic key shared by both scripts, so "רימושן" finds "remotion" and "ורסל" finds "vercel"
  3. Hebrew type words for file types and tech stacks (סרטון→mp4, בוט טלגרם→telegraf, ...)
  4. trigram full-text search, so partial and inner matches work in either script

Graph: every node knows its parent; projects know their family; search results for folders/projects carry
their main children, so Miri knows where to go next without listing folders.

Query time: one FTS query + Python ranking, typically 5–30 ms.

    python3 -m core.atlas build          # (re)build the map
    python3 -m core.atlas "הפרויקט של הכיסאות"
    python3 -m core.atlas --context "תפתחי לי את הסרטון של המקרר"
"""

from __future__ import annotations

import json
import math
import os
import re
import sqlite3
import sys
import threading
import time
from pathlib import Path
from typing import Any, Iterable

from config import DATA_DIR

HOME = Path.home()
DB_PATH = DATA_DIR / "atlas.db"
USAGE_PATH = DATA_DIR / "atlas_usage.json"
ALIASES_PATH = DATA_DIR / "atlas_aliases.json"
STALE_AFTER_S = 6 * 3600

# ---------------------------------------------------------------------------------------------- scan rules

SKIP_DIRS = {
    "Library", "node_modules", ".git", "__pycache__", ".venv", "venv", "env", ".Trash", "site-packages", "dist", "build",
    ".next", ".nuxt", ".turbo", ".parcel-cache", "out", "target", "coverage", "Pods", "DerivedData", "miniforge3",
    "google-cloud-sdk", "bower_components", ".gradle", ".idea", ".svelte-kit", ".expo", "vendor", ".cache", "tmp",
    "__MACOSX", "CachedData", "Cache", "Caches", "GPUCache", "Code Cache", "logs",
}
# macOS packages: shown as one item, never opened up
PACKAGE_EXTS = {".app", ".photoslibrary", ".fcpbundle", ".imovielibrary", ".logicx", ".band", ".xcodeproj", ".xcworkspace",
                ".bundle", ".framework", ".plugin", ".kext", ".pkg", ".rtfd", ".pages", ".numbers", ".key", ".musiclibrary",
                ".tvlibrary", ".photolibrary", ".dSYM", ".playground", ".sparsebundle", ".abl", ".als"}
JUNK_FILE_EXTS = {".o", ".d", ".pcm", ".tfx", ".timestamp", ".dia", ".scan", ".h", ".hpp", ".dll", ".original", ".pyc",
                  ".map", ".lock", ".log", ".tmp", ".part", ".crdownload", ".ds_store", ".so", ".dylib", ".a", ".class",
                  ".obj", ".pdb", ".idx", ".pack", ".tsbuildinfo", ".swp"}
SECRET_NAME = re.compile(r"(secret|credential|password|passwd|private[_-]?key|id_rsa|id_ed25519|\.pem$|\.p12$|\.keychain|token\.json$|\.env$)", re.I)
PROJECT_MARKERS = (".git", "package.json", "pyproject.toml", "requirements.txt", "setup.py", "Cargo.toml", "go.mod", "CLAUDE.md",
                   "Dockerfile", "docker-compose.yml", "remotion.config.ts", "composer.json", "Gemfile", "pubspec.yaml",
                   "manifest.json", "wrangler.toml", "vercel.json", "SKILL.md")
MAX_FILES_PER_DIR = 60          # newest first; the folder records how many it really has
MAX_FILES_TOP_DIR = 3000        # ~/Downloads, ~/Desktop... (depth ≤ 2, not in a project) are where things land: map them whole
STANDARD_DIRS = {"Downloads", "Documents", "Desktop", "Movies", "Pictures", "Music", "Public", "GDrive", "Applications", "SSD"}
PROJECT_DIR_DEPTH = 4           # folders inside a project are mapped this deep
PROJECT_FILE_DEPTH = 1          # files inside a project: root and first level only
MAX_DEPTH = 14

# ---------------------------------------------------------------------------------------------- bilingual layer

# English word → Hebrew words. Reverse direction is derived. Lowercase English, plural/singular both welcome.
EN_HE: dict[str, str] = {
    # standard places
    "downloads": "הורדות", "documents": "מסמכים", "desktop": "שולחן עבודה", "pictures": "תמונות", "photos": "תמונות",
    "movies": "סרטים סרטונים", "music": "מוזיקה שירים", "applications": "אפליקציות יישומים תוכנות", "home": "בית",
    "public": "ציבורי", "archives": "ארכיון", "archive": "ארכיון", "backup": "גיבוי", "backups": "גיבויים", "trash": "פח",
    # content
    "video": "וידאו סרטון", "videos": "סרטונים", "audio": "אודיו", "song": "שיר", "songs": "שירים", "voice": "קול",
    "image": "תמונה", "images": "תמונות", "photo": "תמונה", "logo": "לוגו", "avatar": "אווטאר דמות", "icon": "אייקון",
    "reel": "ריל סרטון", "promo": "פרומו קידום", "ad": "פרסומת", "news": "חדשות", "post": "פוסט", "story": "סטורי",
    "book": "ספר", "books": "ספרים", "library": "ספרייה", "invoice": "חשבונית", "invoices": "חשבוניות", "receipt": "קבלה",
    "receipts": "קבלות", "contract": "חוזה", "report": "דוח", "resume": "קורות חיים", "cv": "קורות חיים", "tickets": "כרטיסים",
    "survey": "סקר", "form": "טופס", "forms": "טפסים", "letter": "מכתב", "presentation": "מצגת", "slides": "מצגת שקפים",
    "table": "טבלה", "sheet": "גיליון", "data": "נתונים", "notes": "פתקים הערות", "summary": "סיכום", "transcript": "תמלול",
    "subtitles": "כתוביות", "captions": "כתוביות", "lyrics": "מילים", "recording": "הקלטה", "recordings": "הקלטות",
    "wedding": "חתונה", "event": "אירוע", "events": "אירועים", "school": "בית ספר", "yeshiva": "ישיבה", "kehila": "קהילה",
    "community": "קהילה", "amuta": "עמותה", "gemach": "גמח", "shabbat": "שבת", "torah": "תורה",
    # software
    "project": "פרויקט", "projects": "פרויקטים", "app": "אפליקציה", "site": "אתר", "website": "אתר", "web": "אתר רשת",
    "page": "דף", "landing": "דף נחיתה", "bot": "בוט", "bots": "בוטים", "agent": "סוכן", "agents": "סוכנים", "game": "משחק",
    "games": "משחקים", "server": "שרת", "client": "לקוח", "api": "ממשק", "database": "מסד נתונים", "db": "מסד נתונים",
    "script": "סקריפט", "scripts": "סקריפטים", "tool": "כלי", "tools": "כלים", "config": "הגדרות", "settings": "הגדרות",
    "dashboard": "לוח בקרה דשבורד", "admin": "ניהול", "panel": "פאנל", "monitor": "ניטור מעקב", "tracker": "מעקב",
    "test": "בדיקה", "tests": "בדיקות", "health": "תקינות", "security": "אבטחה", "deploy": "העלאה פריסה", "skill": "סקיל",
    "skills": "סקילים", "template": "תבנית", "templates": "תבניות", "assets": "נכסים קבצים", "src": "קוד", "code": "קוד",
    "mobile": "מובייל נייד", "android": "אנדרואיד", "ios": "אייפון", "extension": "תוסף", "plugin": "תוסף", "mcp": "שרת כלים",
    "assistant": "עוזר עוזרת", "chat": "צ'אט שיחה", "mail": "מייל דואר", "email": "מייל", "calendar": "יומן", "map": "מפה",
    "search": "חיפוש", "scanner": "סורק", "ocr": "זיהוי טקסט", "translate": "תרגום", "translation": "תרגום",
    "payments": "תשלומים", "payment": "תשלום", "billing": "חיוב", "subscription": "מנוי", "shop": "חנות", "store": "חנות",
    "orders": "הזמנות", "order": "הזמנה", "booking": "הזמנה", "rental": "השאלה השכרה", "rides": "נסיעות", "ride": "נסיעה",
    "drivers": "נהגים", "driver": "נהג", "taxi": "מונית", "dispatch": "שיבוץ", "dispatcher": "סדרן", "verify": "אימות",
    "verification": "אימות", "chair": "כיסא", "chairs": "כיסאות", "ivr": "מערכת טלפונית", "phone": "טלפון", "sms": "מסרון",
    "whatsapp": "וואטסאפ ווטסאפ", "telegram": "טלגרם", "instagram": "אינסטגרם", "tiktok": "טיקטוק", "youtube": "יוטיוב",
    "facebook": "פייסבוק", "twitter": "טוויטר", "social": "רשתות חברתיות", "scheduler": "מתזמן", "broadcast": "תפוצה שידור",
    "group": "קבוצה", "groups": "קבוצות", "members": "חברים", "users": "משתמשים", "real": "נדלן", "estate": "נדלן",
    "apartment": "דירה", "apartments": "דירות", "match": "התאמה", "lego": "לגו",
    "watermark": "סימן מים", "clean": "ניקוי", "face": "פנים", "alerts": "התראות", "alert": "התראה", "export": "ייצוא",
    "import": "ייבוא", "share": "שיתוף", "work": "עבודה", "studio": "סטודיו", "ai": "בינה מלאכותית", "brain": "מוח",
    "battery": "סוללה", "fridge": "מקרר", "kit": "ערכה", "edit": "עריכה", "editor": "עורך", "edition": "מהדורה",
    "headlines": "כותרות", "jobs": "משרות דרושים", "quiz": "חידון", "writers": "כותבים", "pics": "תמונות", "sec": "אבטחה",
    "hackathon": "האקתון", "custom": "מותאם", "price": "מחיר", "prices": "מחירים", "cleaner": "ניקוי",
}
HE_EN: dict[str, list[str]] = {}
for _en, _he in EN_HE.items():
    for _w in _he.split():
        HE_EN.setdefault(_w, []).append(_en)
# multi-word Hebrew phrases that must be matched before splitting
HE_PHRASES = {"שולחן העבודה": "desktop", "שולחן עבודה": "desktop", "קורות חיים": "resume", "מסד נתונים": "database", "דף נחיתה": "landing",
              "בינה מלאכותית": "ai", "מערכת טלפונית": "ivr", "סימן מים": "watermark", "לוח בקרה": "dashboard",
              "רשתות חברתיות": "social", "בית ספר": "school"}

EXT_HE: dict[str, str] = {
    ".pdf": "פידיאף מסמך", ".doc": "מסמך וורד", ".docx": "מסמך וורד", ".txt": "טקסט", ".md": "טקסט מסמך", ".rtf": "מסמך",
    ".xlsx": "טבלה אקסל גיליון", ".xls": "טבלה אקסל", ".csv": "טבלה נתונים", ".pptx": "מצגת", ".key": "מצגת",
    ".mp4": "סרטון וידאו", ".mov": "סרטון וידאו", ".mkv": "סרטון", ".webm": "סרטון", ".avi": "סרטון", ".gif": "גיף אנימציה",
    ".jpg": "תמונה", ".jpeg": "תמונה", ".png": "תמונה", ".webp": "תמונה", ".heic": "תמונה", ".avif": "תמונה", ".svg": "לוגו גרפיקה",
    ".mp3": "שיר אודיו", ".wav": "שיר אודיו הקלטה", ".m4a": "הקלטה אודיו", ".aac": "אודיו", ".flac": "שיר", ".ogg": "הקלטה",
    ".zip": "ארכיון כיווץ", ".rar": "ארכיון", ".7z": "ארכיון", ".dmg": "התקנה", ".pkg": "התקנה", ".srt": "כתוביות",
    ".html": "דף אתר", ".py": "סקריפט פייתון", ".js": "סקריפט", ".ts": "קוד", ".sh": "סקריפט", ".json": "נתונים הגדרות",
    ".ipynb": "מחברת", ".blend": "תלת מימד בלנדר", ".psd": "פוטושופ", ".ai": "אילוסטרייטור", ".ttf": "פונט", ".otf": "פונט",
    ".epub": "ספר", ".ics": "יומן", ".vcf": "איש קשר",
}
# dependency / marker → tech tags (both languages, so Hebrew concept words reach English code)
TECH_TAGS: dict[str, str] = {
    "remotion": "remotion וידאו סרטון", "hyperframes": "וידאו סרטון", "next": "nextjs אתר", "react": "react אתר",
    "vite": "vite אתר", "vue": "vue אתר", "svelte": "svelte אתר", "astro": "astro אתר", "express": "express שרת",
    "fastify": "שרת", "flask": "flask שרת", "fastapi": "fastapi שרת", "django": "django אתר שרת",
    "telegraf": "בוט טלגרם", "node-telegram-bot-api": "בוט טלגרם", "grammy": "בוט טלגרם", "python-telegram-bot": "בוט טלגרם",
    "aiogram": "בוט טלגרם", "@whiskeysockets/baileys": "בוט וואטסאפ", "baileys": "בוט וואטסאפ", "whatsapp-web.js": "בוט וואטסאפ",
    "venom-bot": "בוט וואטסאפ", "twilio": "טלפוניה מערכת טלפונית", "stripe": "תשלומים סליקה", "electron": "אפליקציית דסקטופ",
    "react-native": "אפליקציה מובייל", "expo": "אפליקציה מובייל", "playwright": "אוטומציה דפדפן", "puppeteer": "אוטומציה דפדפן",
    "selenium": "אוטומציה דפדפן", "openai": "בינה מלאכותית", "@anthropic-ai/sdk": "בינה מלאכותית claude", "anthropic": "בינה מלאכותית claude",
    "@google/genai": "בינה מלאכותית gemini", "google-genai": "בינה מלאכותית gemini", "elevenlabs": "קול דיבור tts",
    "tailwindcss": "עיצוב", "prisma": "מסד נתונים", "sqlite3": "מסד נתונים", "better-sqlite3": "מסד נתונים", "mongoose": "מסד נתונים",
    "supabase": "מסד נתונים", "@supabase/supabase-js": "מסד נתונים", "firebase": "firebase מסד נתונים", "socket.io": "זמן אמת",
    "three": "תלת מימד", "pyobjc": "מק", "rumps": "מק תפריט", "mlx-whisper": "תמלול", "faster-whisper": "תמלול",
    "googleapis": "גוגל", "gspread": "גוגל שיטס", "@modelcontextprotocol/sdk": "שרת כלים mcp", "mcp": "שרת כלים mcp",
}

# Words that carry no "where" meaning in a request
STOPWORDS = set("""
את של לי לו לה לנו שלי שלך שלו שלה שלנו עם על אל אם כי גם רק עוד כל זה זו זאת הזה הזאת יש אין מה מי איפה איך למה מתי
אני אתה את הוא היא אנחנו הם הן בבקשה מירי תודה טוב בסדר כן לא אולי אותו אותה אותם יותר פה כאן שם עכשיו היום אתמול מחר
תפתחי פתחי תפתח פתח תראי הראי תראה תמצאי מצאי תמצא תחפשי חפשי תחפש תעברי עברי תעבור תכנסי היכנסי תיכנסי תביאי הביאי
תגידי תקראי קראי תשלחי תעתיקי תזיזי תעבירי תמחקי תסגרי תריצי הריצי תבני תעשי עשי תני רוצה צריך צריכה איפהשהו
קובץ הקובץ קבצים הקבצים תיקייה התיקייה תיקיה התיקיה תיקיות
the a an of to in on at for my me open find show go run please where is are it this that with from and or file folder
""".split())

HEB_PREFIXES = ("וה", "שה", "בה", "לה", "מה", "כש", "ה", "ב", "ל", "מ", "ש", "ו", "כ")
_WORD = re.compile(r"[A-Za-z0-9]+|[֐-׿\"']+")
_CAMEL = re.compile(r"(?<=[a-z])(?=[A-Z])")

# One phonetic alphabet for both scripts: consonant skeletons, vowels and vowel-letters dropped.
_HE_PHON = {"ב": "b", "פ": "b", "ף": "b", "כ": "k", "ך": "k", "ק": "k", "ח": "h", "ג": "g", "ד": "d", "ט": "t", "ת": "t",
            "ז": "s", "ס": "s", "ש": "s", "צ": "s", "ץ": "s", "ל": "l", "מ": "m", "ם": "m", "נ": "n", "ן": "n", "ר": "r",
            "א": "", "ע": "", "ו": "", "י": "", "ה": "h"}
_LAT_RULES = [("tion", "sn"), ("sion", "sn"), ("ph", "b"), ("ck", "k"), ("ch", "k"), ("sh", "s"), ("th", "t"), ("kh", "h"),
              ("ts", "s"), ("tz", "s"), ("qu", "k"), ("x", "ks"), ("ce", "se"), ("ci", "si"), ("cy", "sy"), ("j", "g")]
_LAT_MAP = str.maketrans({"c": "k", "q": "k", "z": "s", "p": "b", "f": "b", "v": "", "w": "", "y": "",
                          "a": "", "e": "", "i": "", "o": "", "u": ""})


def phon(word: str) -> str:
    """Consonant skeleton shared by Hebrew and English: phon('remotion') == phon('רימושן') == 'rmsn'."""
    w = word.lower().strip("'\"")
    if not w:
        return ""
    if re.search(r"[֐-׿]", w):
        w = w.replace("צ'", "s").replace("ג'", "g").replace("ז'", "s").replace("'", "").replace("טס", "ס").replace("תס", "ס")
        if w.endswith("ה"):
            w = w[:-1]
        out = "".join(_HE_PHON.get(ch, "") for ch in w)
    else:
        w = re.sub(r"[^a-z]", "", w)
        for a, b in _LAT_RULES:
            w = w.replace(a, b)
        first_h = w.startswith("h")
        w = w.replace("h", "")
        out = ("h" if first_h else "") + w.translate(_LAT_MAP)
    return re.sub(r"(.)\1+", r"\1", out)


def split_name(name: str) -> list[str]:
    """'aishots-wt_r1118Jobs.final' → ['aishots', 'wt', 'r1118', 'jobs', 'final']."""
    name = _CAMEL.sub(" ", name)
    return [w.lower() for w in _WORD.findall(name) if w]


def strip_prefix(word: str) -> list[str]:
    """Hebrew clings prepositions/articles to words: 'בהורדות' → ['בהורדות', 'הורדות']."""
    out = [word]
    if re.match(r"[֐-׿]", word):
        for p in HEB_PREFIXES:
            if word.startswith(p) and len(word) - len(p) >= 2:
                out.append(word[len(p):])
    return out


def translate_terms(words: Iterable[str]) -> list[str]:
    """Expand words with their translation in the other language."""
    out: list[str] = []
    for w in words:
        out.append(w)
        if w in EN_HE:
            out += EN_HE[w].split()
        for base in strip_prefix(w):
            if base != w:
                out.append(base)
            out += HE_EN.get(base, [])
    return out


def _uniq(seq: Iterable[str]) -> list[str]:
    seen: set[str] = set()
    return [x for x in seq if x and not (x in seen or seen.add(x))]


# ---------------------------------------------------------------------------------------------- learned knowledge

_lock = threading.Lock()
_usage_cache: dict[str, list[float]] | None = None


def _load_json(path: Path, default: Any) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return default


def _save_json(path: Path, data: Any) -> None:
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, path)


def usage() -> dict[str, list[float]]:
    global _usage_cache
    if _usage_cache is None:
        _usage_cache = _load_json(USAGE_PATH, {})
    return _usage_cache


def touch(path: str) -> None:
    """Miri really used this place: it ranks higher next time (frecency)."""
    p = _canon(path)
    if not p or not os.path.exists(p):
        return
    with _lock:
        u = usage()
        n, _ = u.get(p, [0, 0])
        u[p] = [n + 1, time.time()]
        if len(u) > 3000:  # keep the most recent
            for k, _v in sorted(u.items(), key=lambda kv: kv[1][1])[: len(u) - 3000]:
                u.pop(k, None)
        try:
            _save_json(USAGE_PATH, u)
        except Exception:
            pass


def add_alias(path: str, alias: str) -> dict[str, Any]:
    """The user's own name for a place ('הפרויקט של הכיסאות' → ~/Downloads/chair-ivr). Survives rebuilds."""
    p = _canon(path)
    alias = alias.strip()
    if not p or not os.path.exists(p):
        return {"ok": False, "error": f"הנתיב לא קיים: {path}"}
    if not alias:
        return {"ok": False, "error": "חסר כינוי"}
    with _lock:
        al: dict[str, list[str]] = _load_json(ALIASES_PATH, {})
        al[p] = _uniq(al.get(p, []) + [alias])
        _save_json(ALIASES_PATH, al)
    try:  # update the live map right away
        con = _connect()
        row = con.execute("SELECT id, terms, phon FROM nodes WHERE path=?", (p,)).fetchone()
        if row:
            words = split_name(alias) + translate_terms(split_name(alias))
            terms = row[1] + " " + alias + " " + " ".join(words)
            ph = row[2] + " " + " ".join(phon(w) for w in words)
            con.execute("UPDATE nodes SET terms=?, phon=?, aliases=? WHERE id=?", (terms, ph, " | ".join(al[p]), row[0]))
            con.execute("DELETE FROM fts WHERE rowid=?", (row[0],))
            con.execute("INSERT INTO fts(rowid, name, terms, phon) SELECT id, name, terms, phon FROM nodes WHERE id=?", (row[0],))
            con.commit()
        con.close()
    except Exception:
        pass
    touch(p)
    return {"ok": True, "path": p, "alias": alias, "stdout": f"מעכשיו '{alias}' = {_pretty(p)}"}


def _canon(path: str) -> str:
    if not path:
        return ""
    if re.match(r"^[a-z]+://", path):
        return path
    try:
        return str(Path(os.path.expanduser(str(path))).resolve())
    except Exception:
        return ""


def _pretty(p: str) -> str:
    h = str(HOME)
    return "~" + p[len(h):] if p.startswith(h) else p


# ---------------------------------------------------------------------------------------------- build

SCHEMA = """
CREATE TABLE nodes (
  id INTEGER PRIMARY KEY, path TEXT UNIQUE, name TEXT, kind TEXT, parent TEXT, depth INTEGER, mtime REAL,
  size INTEGER, n_items INTEGER, ext TEXT, desc TEXT, tags TEXT, family TEXT, aliases TEXT, terms TEXT, phon TEXT
);
CREATE INDEX nodes_parent ON nodes(parent);
CREATE INDEX nodes_family ON nodes(family);
CREATE INDEX nodes_kind ON nodes(kind, mtime);
CREATE VIRTUAL TABLE fts USING fts5(name, terms, phon, tokenize='trigram');
CREATE TABLE meta (k TEXT PRIMARY KEY, v TEXT);
"""


def _clean_line(s: str) -> str:
    s = re.sub(r"<[^>]+>|!\[[^\]]*\]\([^)]*\)|\[([^\]]*)\]\([^)]*\)", r"\1", s)
    s = re.sub(r"[#>*_`|]+", " ", s)
    return re.sub(r"\s+", " ", s).strip()


def _read_head(path: Path, n: int = 4000) -> str:
    try:
        with open(path, "r", encoding="utf-8", errors="ignore") as f:
            return f.read(n)
    except Exception:
        return ""


def describe_project(d: Path, names: set[str]) -> tuple[str, list[str]]:
    """One-line description + tech tags, from the project's own files."""
    desc, tags = "", []
    deps: set[str] = set()
    if "package.json" in names:
        try:
            pj = json.loads(_read_head(d / "package.json", 60000) or "{}")
            desc = str(pj.get("description") or "")
            deps |= set((pj.get("dependencies") or {}).keys()) | set((pj.get("devDependencies") or {}).keys())
            tags.append("node")
        except Exception:
            pass
    for req in ("requirements.txt", "pyproject.toml"):
        if req in names:
            tags.append("python")
            txt = _read_head(d / req, 8000).lower()
            deps |= set(re.findall(r"^\s*\"?([a-z0-9_.\-]+)", txt, re.M))
            if req == "pyproject.toml" and not desc:
                m = re.search(r'^description\s*=\s*"([^"]+)"', _read_head(d / req, 8000), re.M)
                desc = m.group(1) if m else ""
    for marker, tag in (("remotion.config.ts", "remotion"), ("Dockerfile", "docker"), ("SKILL.md", "סקיל skill"),
                        ("manifest.json", "תוסף"), ("vercel.json", "vercel"), ("wrangler.toml", "cloudflare")):
        if marker in names:
            tags.append(tag)
    for dep in deps:
        if dep in TECH_TAGS:
            tags.append(TECH_TAGS[dep])
    if not desc:
        for fn in ("README.md", "readme.md", "README.MD", "README.txt", "README", "CLAUDE.md", "SKILL.md", "AGENTS.md"):
            if fn in names:
                head = _read_head(d / fn)
                m = re.search(r"^description:\s*(.+)$", head, re.M)  # SKILL.md front matter
                if m:
                    desc = m.group(1)
                    break
                title = ""
                for line in head.splitlines():
                    c = _clean_line(line)
                    if not c or c.startswith("---") or c.lower().startswith(("name:", "badge", "http")):
                        continue
                    if line.lstrip().startswith("#") and not title:
                        title = c
                        continue
                    if len(c) > 20:
                        desc = (title + " — " if title else "") + c
                        break
                desc = desc or title
                if desc:
                    break
    return _clean_line(desc)[:200], _uniq(tags)


def _family(name: str) -> str:
    stem = re.split(r"[-_ .]", name.lower(), maxsplit=1)[0]
    return stem if len(stem) >= 3 else name.lower()


class _Builder:
    def __init__(self, con: sqlite3.Connection, aliases: dict[str, list[str]]) -> None:
        self.con = con
        self.aliases = aliases
        self.rows: list[tuple] = []
        self.count = 0

    def add(self, path: str, name: str, kind: str, parent: str, depth: int, mtime: float, size: int = 0, n_items: int = 0,
            ext: str = "", desc: str = "", tags: list[str] | None = None, family: str = "", extra_terms: str = "") -> None:
        tags = tags or []
        al = self.aliases.get(path, [])
        words = split_name(name) + split_name(extra_terms)
        for a in al:
            words += split_name(a)
        trans = translate_terms(words)
        tag_words = " ".join(tags).split()
        desc_words = [w.lower() for w in _WORD.findall(desc)][:30]
        terms = " ".join(_uniq([name.lower(), *trans, *tag_words, EXT_HE.get(ext, ""), *al, *desc_words]))
        ph = " ".join(_uniq(phon(w) for w in words + [w for w in trans if w not in words] + tag_words if len(phon(w)) >= 2))
        self.rows.append((path, name, kind, parent, depth, mtime, size, n_items, ext, desc, " ".join(tags), family,
                          " | ".join(al), terms, ph))
        if len(self.rows) >= 2000:
            self.flush()

    def flush(self) -> None:
        if not self.rows:
            return
        self.con.executemany(
            "INSERT OR IGNORE INTO nodes(path,name,kind,parent,depth,mtime,size,n_items,ext,desc,tags,family,aliases,terms,phon)"
            " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)", self.rows)
        self.count += len(self.rows)
        self.rows = []

    # ---- sources

    def walk_home(self) -> None:
        # (dir, depth, project_root or None)
        stack: list[tuple[str, int, str | None]] = [(str(HOME), 0, None)]
        while stack:
            d, depth, proj = stack.pop()
            try:
                entries = list(os.scandir(d))
            except Exception:
                continue
            names = {e.name for e in entries}
            is_project = depth > 0 and not (depth == 1 and os.path.basename(d) in STANDARD_DIRS) and any(m in names for m in PROJECT_MARKERS) and d != proj
            if is_project and depth > 0:
                desc, tags = describe_project(Path(d), names)
                self._update_dir(d, "project", desc, tags)
                proj = d
            rel_depth = 0 if proj is None else d.count(os.sep) - proj.count(os.sep)

            files: list[os.DirEntry] = []
            for e in entries:
                nm = e.name
                if nm.startswith(".") or SECRET_NAME.search(nm):
                    continue
                try:
                    is_dir = e.is_dir(follow_symlinks=False)
                except OSError:
                    continue
                ext = os.path.splitext(nm)[1].lower()
                if is_dir and ext not in PACKAGE_EXTS:
                    if nm in SKIP_DIRS or depth >= MAX_DEPTH or (depth == 0 and nm in ("Applications",)):
                        continue
                    if proj is not None and rel_depth + 1 > PROJECT_DIR_DEPTH:
                        continue
                    try:
                        st = e.stat(follow_symlinks=False)
                        n_items = len(os.listdir(e.path))
                    except Exception:
                        continue
                    self.add(e.path, nm, "folder", d, depth + 1, st.st_mtime, n_items=n_items, family=_family(nm))
                    stack.append((e.path, depth + 1, proj))
                else:
                    if ext in JUNK_FILE_EXTS:
                        continue
                    if proj is not None and rel_depth > PROJECT_FILE_DEPTH:
                        continue
                    files.append(e)
            cap = MAX_FILES_TOP_DIR if (proj is None and depth <= 2) else MAX_FILES_PER_DIR
            if len(files) > cap:
                try:
                    files.sort(key=lambda e: e.stat(follow_symlinks=False).st_mtime, reverse=True)
                except Exception:
                    pass
                files = files[:cap]
            for e in files:
                try:
                    st = e.stat(follow_symlinks=False)
                except Exception:
                    continue
                ext = os.path.splitext(e.name)[1].lower()
                kind = "package" if ext in PACKAGE_EXTS else "file"
                self.add(e.path, e.name, kind, d, depth + 1, st.st_mtime, size=st.st_size, ext=ext)

    def _update_dir(self, path: str, kind: str, desc: str, tags: list[str]) -> None:
        """Turn an already-queued folder row into a project (rows may still be in the buffer)."""
        for i, r in enumerate(self.rows):
            if r[0] == path:
                r = list(r)
                r[2], r[9], r[10] = kind, desc, " ".join(tags)
                extra = " ".join(tags).split() + [w.lower() for w in _WORD.findall(desc)][:30]
                r[13] = " ".join(_uniq(r[13].split() + extra + ["פרויקט", "project"]))
                r[14] = " ".join(_uniq(r[14].split() + [phon(w) for w in " ".join(tags).split() if len(phon(w)) >= 2]))
                self.rows[i] = tuple(r)
                return
        self.flush()
        row = self.con.execute("SELECT terms, phon FROM nodes WHERE path=?", (path,)).fetchone()
        if row:
            extra = " ".join(tags).split() + [w.lower() for w in _WORD.findall(desc)][:30]
            terms = " ".join(_uniq(row[0].split() + extra + ["פרויקט", "project"]))
            ph = " ".join(_uniq(row[1].split() + [phon(w) for w in " ".join(tags).split() if len(phon(w)) >= 2]))
            self.con.execute("UPDATE nodes SET kind=?, desc=?, tags=?, terms=?, phon=? WHERE path=?",
                             (kind, desc, " ".join(tags), terms, ph, path))

    def apps(self) -> None:
        try:
            from Foundation import NSFileManager
            fm = NSFileManager.defaultManager()
        except Exception:
            fm = None
        try:
            from core.router import APP_ALIASES
        except Exception:
            APP_ALIASES = {}
        rev: dict[str, list[str]] = {}
        for k, v in APP_ALIASES.items():
            rev.setdefault(v, []).append(k)
        roots = ["/Applications", "/System/Applications", "/System/Applications/Utilities", str(HOME / "Applications"),
                 "/Applications/Utilities"]
        for root in roots:
            try:
                entries = list(os.scandir(root))
            except Exception:
                continue
            for e in entries:
                if not e.name.endswith(".app"):
                    continue
                name = e.name[:-4]
                local = ""
                if fm is not None:
                    try:
                        local = str(fm.displayNameAtPath_(e.path) or "").removesuffix(".app")
                    except Exception:
                        local = ""
                extra = " ".join(_uniq([local if local != name else "", *rev.get(name, []), "אפליקציה", "app"]))
                try:
                    mt = e.stat().st_mtime
                except Exception:
                    mt = 0
                self.add(e.path, name, "app", root, 1, mt, desc=local if local and local != name else "", extra_terms=extra)

    def bookmarks(self) -> None:
        base = HOME / "Library/Application Support/Google/Chrome"
        files = list(base.glob("*/Bookmarks")) if base.is_dir() else []
        seen: set[str] = set()

        def walk(node: dict[str, Any], folder: str) -> None:
            if node.get("type") == "url":
                url = str(node.get("url", ""))
                if url in seen or not url.startswith("http"):
                    return
                seen.add(url)
                title = str(node.get("name") or url)
                host = re.sub(r"^https?://(www\.)?", "", url).split("/")[0]
                self.add(url, title, "site", folder, 1, 0, desc=host, extra_terms=host.replace(".", " ") + " אתר סימניה")
            for ch in node.get("children", []) or []:
                walk(ch, node.get("name", folder) if node.get("type") == "folder" else folder)

        for f in files:
            try:
                data = json.loads(f.read_text(encoding="utf-8"))
                for root in (data.get("roots") or {}).values():
                    if isinstance(root, dict):
                        walk(root, "סימניות")
            except Exception:
                continue


_build_lock = threading.Lock()


def build(verbose: bool = False) -> dict[str, Any]:
    """Rebuild the whole map into a fresh file and swap it in atomically (searches keep working meanwhile)."""
    if not _build_lock.acquire(blocking=False):
        return {"ok": False, "error": "בנייה כבר רצה"}
    t0 = time.time()
    tmp = DB_PATH.with_suffix(".building")
    try:
        if tmp.exists():
            tmp.unlink()
        con = sqlite3.connect(str(tmp))
        con.executescript("PRAGMA journal_mode=OFF; PRAGMA synchronous=OFF;" + SCHEMA)
        b = _Builder(con, _load_json(ALIASES_PATH, {}))
        b.add(str(HOME), "בית", "folder", "", 0, time.time(), extra_terms="home ~")
        b.walk_home()
        b.apps()
        b.bookmarks()
        b.flush()
        con.execute("INSERT INTO fts(rowid, name, terms, phon) SELECT id, name, terms, phon FROM nodes")
        stats = dict(con.execute("SELECT kind, COUNT(*) FROM nodes GROUP BY kind").fetchall())
        con.execute("INSERT INTO meta VALUES ('built_at', ?), ('stats', ?)", (str(time.time()), json.dumps(stats)))
        con.commit()
        con.execute("VACUUM")
        con.close()
        os.replace(tmp, DB_PATH)
        res = {"ok": True, "nodes": b.count, "kinds": stats, "seconds": round(time.time() - t0, 1),
               "size_mb": round(DB_PATH.stat().st_size / 1e6, 1)}
        if verbose:
            print(json.dumps(res, ensure_ascii=False))
        return res
    except Exception as e:
        try:
            tmp.unlink()
        except Exception:
            pass
        return {"ok": False, "error": f"בניית המפה נכשלה: {e}"}
    finally:
        _build_lock.release()


def built_at() -> float:
    try:
        con = _connect()
        row = con.execute("SELECT v FROM meta WHERE k='built_at'").fetchone()
        con.close()
        return float(row[0]) if row else 0.0
    except Exception:
        return 0.0


def ensure_fresh(background: bool = True) -> None:
    """Build when the map is missing or older than STALE_AFTER_S. Never blocks the caller when background=True."""
    if os.getenv("MIRI_ATLAS", "1") != "1":
        return
    now = time.time()
    if now - _built_at_cache[1] > 300 or not _built_at_cache[0]:
        _built_at_cache[0], _built_at_cache[1] = built_at(), now
    if DB_PATH.exists() and now - _built_at_cache[0] < STALE_AFTER_S:
        return
    _built_at_cache[0] = now  # don't start a second build while this one runs
    if background:
        threading.Thread(target=build, daemon=True, name="atlas-build").start()
    else:
        build()


# ---------------------------------------------------------------------------------------------- search

def _connect() -> sqlite3.Connection:
    con = sqlite3.connect(f"file:{DB_PATH}?mode=rw", uri=True, timeout=2, check_same_thread=False)
    return con


def _fts_quote(t: str) -> str:
    return '"' + t.replace('"', '""') + '"'


# Words that say WHAT KIND of thing is wanted: they steer ranking, they are not names to look for.
KIND_WORDS: dict[str, str] = {
    "פרויקט": "project", "פרויקטים": "project", "project": "project", "projects": "project", "ריפו": "project", "repo": "project",
    "אפליקציה": "app", "אפליקציית": "app", "תוכנה": "app", "תוכנת": "app", "app": "app", "application": "app",
    "אתר": "site", "האתר": "site", "סימנייה": "site", "סימניה": "site", "website": "site", "bookmark": "site",
    "תיקייה": "folder", "תיקיה": "folder", "תיקיית": "folder", "folder": "folder", "directory": "folder",
    "קובץ": "file", "file": "file", "מסמך": "file", "document": "file",
}
RECENT_WORDS = {"אחרון", "אחרונה", "אחרונים", "אחרונות", "האחרון", "האחרונה", "האחרונים", "החדש", "החדשה", "latest", "last", "recent", "newest"}
TYPE_WORDS: dict[str, set[str]] = {  # file-type words → extensions they mean
    "סרטון": {".mp4", ".mov", ".mkv", ".webm", ".avi", ".m4v"}, "סרטונים": {".mp4", ".mov", ".mkv", ".webm"}, "וידאו": {".mp4", ".mov", ".webm"},
    "video": {".mp4", ".mov", ".mkv", ".webm"}, "תמונה": {".jpg", ".jpeg", ".png", ".webp", ".heic", ".avif"}, "תמונות": {".jpg", ".jpeg", ".png", ".webp", ".heic"},
    "צילום": {".jpg", ".jpeg", ".png", ".heic"}, "image": {".jpg", ".jpeg", ".png", ".webp"}, "photo": {".jpg", ".jpeg", ".png", ".heic"},
    "שיר": {".mp3", ".wav", ".m4a", ".flac", ".aac"}, "הקלטה": {".m4a", ".wav", ".mp3", ".ogg", ".aac"}, "אודיו": {".mp3", ".wav", ".m4a"},
    "song": {".mp3", ".wav", ".m4a"}, "pdf": {".pdf"}, "פידיאף": {".pdf"}, "מצגת": {".pptx", ".key", ".pdf"}, "אקסל": {".xlsx", ".xls", ".csv"},
    "טבלה": {".xlsx", ".xls", ".csv"}, "וורד": {".docx", ".doc"}, "כתוביות": {".srt", ".vtt"}, "zip": {".zip"}, "ארכיון": {".zip", ".rar", ".7z", ".tar", ".gz"},
}


def _stem_variants(w: str) -> list[str]:
    out = [w]
    if re.fullmatch(r"[a-z]{4,}", w):
        out += [w[:-1]] if w.endswith("s") else [w + "s"]
    return out


def query_groups(text: str) -> tuple[list[dict[str, Any]], set[str], set[str]]:  # noqa: C901
    """Split a free-form Hebrew/English request into concept groups.

    Each group is one thing the user said, with every way it may be written on disk:
    {"word": "כיסאות", "variants": {"כיסאות", "chairs", "chair", ...}, "keys": {"kssot"...}}.
    Returns (groups, wanted kinds, wanted extensions).
    """
    low = text.lower()
    groups: list[dict[str, Any]] = []
    for he, en in HE_PHRASES.items():
        if he in low:
            groups.append({"word": he, "variants": set(_stem_variants(en)) | {he.replace(" ", "")}, "keys": set()})
            low = low.replace(he, " ")
    kinds: set[str] = set()
    exts: set[str] = set()
    tokens = [w.strip("'\"") for w in _WORD.findall(low)]
    for tok in tokens:
        if not tok or tok in STOPWORDS:
            continue
        bases = strip_prefix(tok)
        if any(b in RECENT_WORDS for b in bases):
            kinds.add("_recent")
            continue
        kind = next((KIND_WORDS[b] for b in bases if b in KIND_WORDS), None)
        if kind:
            kinds.add(kind)
            continue
        typ = next((TYPE_WORDS[b] for b in bases if b in TYPE_WORDS), None)
        if typ:
            exts |= typ
            continue
        if len(tok) == 1 and not tok.isdigit():
            continue
        variants: set[str] = set()
        for b in bases:
            if b in STOPWORDS:
                continue
            variants.add(b)
            for en in HE_EN.get(b, []):
                variants |= set(_stem_variants(en))
        for v in _stem_variants(tok):
            variants.add(v)
            if v in EN_HE:
                variants |= set(EN_HE[v].split())
        variants = {v for v in variants if v and v not in STOPWORDS}
        if not variants:
            continue
        # sound-alike keys only for words the dictionary doesn't know: a known Hebrew word ("קבלות") is a word,
        # not a transliteration of an English name, and its skeleton would only cause false hits (kblt ~ copilot)
        known = any(b in HE_EN or b in EN_HE for b in bases)
        keys = set() if known else {phon(b) for b in bases if len(phon(b)) >= 3}
        groups.append({"word": tok, "variants": variants, "keys": keys})
    # names are often two spoken words glued together: "build si" / "בילד סי" → buildsi
    plain = [g for g in groups if not g.get("whole")]
    for a, b in zip(plain, plain[1:]):
        if len(a["word"]) + len(b["word"]) <= 14:
            for w1 in strip_prefix(a["word"])[:2]:
                glued = w1 + b["word"]
                a["variants"].add(glued)
                b["variants"].add(glued)
                if len(phon(glued)) >= 4:
                    a["keys"].add(phon(glued))
                    b["keys"].add(phon(glued))
    # "chair-ivr" typed as one token is also worth a whole-name try
    for m in re.findall(r"[a-z0-9]+(?:[-_][a-z0-9]+)+", text.lower()):
        groups.append({"word": m, "variants": {m}, "keys": set(), "whole": True})
    return groups, kinds, exts


def query_terms(text: str) -> tuple[list[str], list[str]]:
    """Flat view of query_groups (for debugging): (all variants, all phonetic keys)."""
    groups, _, _ = query_groups(text)
    return _uniq(v for g in groups for v in sorted(g["variants"])), _uniq(k for g in groups for k in sorted(g["keys"]))


KIND_BONUS = {"project": 3.0, "app": 2.5, "folder": 1.2, "site": 1.0, "package": 0.6, "file": 0.0}
KIND_HE = {"project": "פרויקט", "app": "אפליקציה", "folder": "תיקייה", "site": "אתר", "package": "חבילה", "file": "קובץ"}
_COLS = "id, path, name, kind, parent, depth, mtime, size, n_items, ext, desc, tags, family, aliases, terms, phon"


def _group_score(g: dict[str, Any], lname: str, name_words: set[str], term_set: set[str], terms: str, ph_set: set[str],
                 alias_words: set[str]) -> float:
    best = 0.0
    for v in g["variants"]:
        if v in alias_words:
            s = 12.0
        elif v == lname or v in name_words:
            s = 10.0
        elif len(v) >= 3 and v in lname:
            s = 6.0
        elif v in term_set:
            s = 4.0
        elif len(v) >= 4 and v in terms:
            s = 1.5
        else:
            continue
        best = max(best, s)
    if best < 8.0 and g["keys"]:
        name_keys = {phon(w) for w in name_words}
        for k in g["keys"]:  # same sound in the other script: "רימושן" ~ remotion
            if k in name_keys:
                best = max(best, 8.0 if len(k) >= 4 else 5.0)
            elif len(k) >= 4 and any(len(p) >= 4 and (p.startswith(k) or k.startswith(p)) for p in name_keys):
                best = max(best, 6.0)
            elif k in ph_set:
                best = max(best, 4.0 if len(k) >= 4 else 3.0)
    return best


def search(query: str, kinds: list[str] | None = None, limit: int = 10, within: str = "") -> list[dict[str, Any]]:
    if not DB_PATH.exists():
        return []
    groups, want_kinds, want_exts = query_groups(query)
    if not groups and not want_exts and "_recent" not in want_kinds:
        return []
    clauses = []
    for g in groups:
        clauses += [f"{{name terms}} : {_fts_quote(v)}" for v in g["variants"] if len(v) >= 3]
        clauses += [f"phon : {_fts_quote(k)}" for k in g["keys"]]
        clauses += [f"phon : {_fts_quote(k[:max(4, len(k) - 2)])}" for k in g["keys"] if len(k) >= 5]
    try:
        con = _connect()
    except Exception:
        return []
    try:
        cand: dict[int, tuple] = {}
        if clauses:
            sql = f"SELECT {_COLS} FROM nodes WHERE id IN (SELECT rowid FROM fts WHERE fts MATCH ? LIMIT 5000)"
            for r in con.execute(sql, (" OR ".join(_uniq(clauses)),)):
                cand[r[0]] = r
        for g in groups:  # trigram can't see 1–2 char words: exact name instead
            for v in g["variants"]:
                if len(v) < 3:
                    for r in con.execute(f"SELECT {_COLS} FROM nodes WHERE lower(name)=? LIMIT 50", (v,)):
                        cand[r[0]] = r
        recent = "_recent" in want_kinds
        want_kinds = {k for k in want_kinds if k != "_recent"}
        if not groups and want_exts:  # "the last video" — newest files of that type
            marks = ",".join("?" * len(want_exts))
            for r in con.execute(f"SELECT {_COLS} FROM nodes WHERE ext IN ({marks}) ORDER BY mtime DESC LIMIT 200", tuple(want_exts)):
                cand[r[0]] = r
        elif not groups and recent:  # "the latest project" / "what did I download last"
            ks = list(want_kinds or {"file", "folder", "project"})
            marks = ",".join("?" * len(ks))
            for r in con.execute(f"SELECT {_COLS} FROM nodes WHERE kind IN ({marks}) ORDER BY mtime DESC LIMIT 200", tuple(ks)):
                cand[r[0]] = r
        u = usage()
        now = time.time()
        within_c = _canon(within) if within else ""
        scored = []
        for r in cand.values():
            (_id, path, name, kind, parent, depth, mtime, size, n_items, ext, desc, tags, family, aliases, terms, ph) = r
            if kinds and kind not in kinds:
                continue
            if within_c and not path.startswith(within_c):
                continue
            lname = name.lower()
            name_words = set(split_name(name))
            term_set = set(terms.split())
            ph_set = set(ph.split())
            alias_words = set(split_name(aliases)) | {a.strip().lower() for a in aliases.split("|")} if aliases else set()
            score, covered, strength = 0.0, 0, 0.0
            for g in groups:
                s = _group_score(g, lname, name_words, term_set, terms, ph_set, alias_words)
                if s:
                    covered += 1
                    score += s
                    strength = max(strength, s)
            if groups and score <= 0:
                continue
            stem = os.path.splitext(lname)[0] if kind in ("file", "package") else lname
            whole = phon(stem.replace("-", "").replace("_", "").replace(" ", ""))
            exact = any(v in (lname, stem) for g in groups for v in g["variants"]) or \
                any(len(k) >= 3 and k == whole for g in groups for k in g["keys"])
            if exact:  # the request says the thing's whole name (or its sound): strong evidence
                score += 3.0
            if want_exts:
                if ext in want_exts:
                    score += 6.0
                    covered += 1
                elif kind == "file":
                    score -= 3.0
            if want_kinds:
                if kind in want_kinds or (kind == "project" and want_kinds & {"folder", "site"}):
                    score += 5.0
                elif not (kind == "folder" and "project" in want_kinds):
                    score -= 2.0
            score += KIND_BONUS.get(kind, 0)
            score -= 0.25 * max(0, (depth or 0) - 2)
            if depth == 1 and kind in ("folder", "project"):  # ~/Downloads, ~/remotion-assistant: the places people mean
                score += 2.0
            if mtime and now - mtime < 14 * 86400:
                score += 1.5
            elif mtime and now - mtime < 90 * 86400:
                score += 0.6
            n, last = u.get(path, [0, 0])
            if n:
                score += min(4.0, 1.5 * math.log2(1 + n)) + (1.5 if now - last < 7 * 86400 else 0)
            if recent and mtime:  # "the latest ...": age dominates
                score += max(0.0, 8.0 - 2.0 * math.log2(1 + (now - mtime) / 86400))
            scored.append((covered, score, r, (strength, exact)))
        if not scored:
            return []
        scored.sort(key=lambda x: (x[0], x[1]), reverse=True)
        strength_of = {x[2][0]: x[3][0] for x in scored}
        exact_of = {x[2][0]: x[3][1] for x in scored}
        need = len(groups) + (1 if want_exts else 0)
        out = []
        firsts: dict[tuple[str, str], dict[str, Any]] = {}
        picked = []
        for covered, score, r, _st in scored:  # worktrees/backups repeat the same thing: show it once, list the copies
            key = (r[2].lower(), r[3])
            if key in firsts:
                firsts[key].setdefault("_copies", []).append(r[1])
                continue
            firsts[key] = {"_copies": []}
            picked.append((covered, score, r, firsts[key]))
            if len(picked) >= limit:
                break
        for covered, score, r, extra in picked:
            (_id, path, name, kind, parent, depth, mtime, size, n_items, ext, desc, tags, family, aliases, terms, ph) = r
            item: dict[str, Any] = {"path": path if kind == "site" else _pretty(path), "name": name, "kind": kind,
                                    "kind_he": KIND_HE.get(kind, kind), "score": round(score, 1),
                                    "match": f"{covered}/{need}", "strength": strength_of.get(r[0], 0.0),
                                    "exact": exact_of.get(r[0], False)}
            if desc:
                item["desc"] = desc
            if tags:
                item["tags"] = tags
            if aliases:
                item["aliases"] = aliases
            if mtime:
                item["modified"] = time.strftime("%Y-%m-%d", time.localtime(mtime))
            if kind == "file" and size:
                item["size_kb"] = round(size / 1024)
            if kind in ("folder", "project"):
                item["items"] = n_items
            if extra["_copies"]:
                item["copies"] = [_pretty(c) for c in extra["_copies"][:5]]
            out.append(item)
        # graph: where to go next from the top folder/project hits, and sibling copies of projects
        for item in out[:3]:
            if item["kind"] in ("folder", "project"):
                full = _canon(item["path"])
                kids = con.execute("SELECT name, kind FROM nodes WHERE parent=? ORDER BY (kind='project') DESC, "
                                   "(kind='folder') DESC, mtime DESC LIMIT 10", (full,)).fetchall()
                if kids:
                    item["contains"] = [k[0] + ("/" if k[1] in ("folder", "project") else "") for k in kids]
            if item["kind"] == "project":
                sib = con.execute("SELECT path FROM nodes WHERE family=? AND kind='project' AND path!=? ORDER BY mtime DESC LIMIT 6",
                                  (_family(item["name"]), _canon(item["path"]))).fetchall()
                if sib:
                    item["related"] = [_pretty(s[0]) for s in sib]
        return out
    finally:
        con.close()


SAFE_OPEN_EXTS = {".pdf", ".doc", ".docx", ".txt", ".md", ".rtf", ".xlsx", ".xls", ".csv", ".pptx", ".key", ".pages",
                  ".numbers", ".mp4", ".mov", ".mkv", ".webm", ".m4v", ".gif", ".jpg", ".jpeg", ".png", ".webp", ".heic",
                  ".avif", ".svg", ".mp3", ".wav", ".m4a", ".aac", ".flac", ".srt", ".epub", ".html", ".blend", ".psd"}


def resolve_open(target: str) -> dict[str, Any] | None:
    """For the Tier-0 fast path: 'תפתחי את <X>' → one confident app/folder/project/document, or None (let the agent think).

    Confident = the top hit covers every word, scores well, and clearly beats the next different thing.
    Never returns something that runs code when opened (scripts, installers): those go through the agent and the policy.
    """
    try:
        hits = search(target, limit=4)
    except Exception:
        return None
    if not hits:
        return None
    top = hits[0]
    covered, need = (int(x) for x in top["match"].split("/"))
    floor = {"app": 9.5, "file": 13.0}.get(top["kind"], 11.0)
    if covered < need or top["score"] < floor:
        return None
    margin = 1.0 if top["kind"] == "app" else 3.0  # "open X" where X is an app name means the app
    rivals = [h for h in hits[1:] if h["score"] > top["score"] - margin]
    if rivals and not (top.get("exact") and not any(h.get("exact") for h in rivals)):
        return None  # close call: let the agent look and ask
    if top["kind"] == "file" and os.path.splitext(top["name"])[1].lower() not in SAFE_OPEN_EXTS:
        return None
    if top["kind"] not in ("app", "folder", "project", "file"):
        return None
    return {"kind": top["kind"], "name": top["name"], "path": top["path"]}


_built_at_cache: list[float] = [0.0, 0.0]  # [built_at, checked_at]


def recent_projects(limit: int = 8) -> list[dict[str, Any]]:
    if not DB_PATH.exists():
        return []
    try:
        con = _connect()
        rows = con.execute("SELECT path, name, desc, mtime FROM nodes WHERE kind='project' ORDER BY mtime DESC LIMIT ?",
                           (limit * 3,)).fetchall()
        con.close()
    except Exception:
        return []
    u = usage()
    rows = sorted(rows, key=lambda r: max(r[3] or 0, (u.get(r[0], [0, 0])[1] or 0)), reverse=True)[:limit]
    return [{"path": _pretty(r[0]), "name": r[1], "desc": r[2], "modified": time.strftime("%Y-%m-%d", time.localtime(r[3] or 0))}
            for r in rows]


def _fmt(item: dict[str, Any]) -> str:
    s = f"- [{item['kind_he']}] {item['name']} → {item['path']}"
    if item.get("aliases"):
        s += f" (המשתמש קורא לזה: {item['aliases']})"
    if item.get("desc"):
        s += f" — {item['desc'][:110]}"
    if item.get("tags"):
        s += f" [{item['tags'][:60]}]"
    if item.get("modified"):
        s += f" · עודכן {item['modified']}"
    if item.get("contains"):
        s += f"\n    בפנים: {', '.join(item['contains'][:8])}"
    if item.get("copies"):
        s += f"\n    עותקים נוספים באותו שם: {', '.join(item['copies'][:4])}"
    if item.get("related"):
        s += f"\n    פרויקטים קרובים: {', '.join(item['related'][:4])}"
    return s


def context_for(text: str, limit: int = 6, min_score: float = 9.0) -> str:
    """The retrieval half of the RAG: a compact Hebrew map block for the system prompt. Empty when nothing fits."""
    try:
        # only things the request names (a name/alias/translation hit), not loose description matches
        hits = [h for h in search(text, limit=limit + 4) if h.get("strength", 0) >= 8.0][:limit]
        if hits:
            top = hits[0]["score"]
            full = hits[0]["match"].split("/")
            hits = [h for h in hits if h["score"] >= max(min_score, top * 0.45) and int(h["match"].split("/")[0]) >= int(full[0])
                    or h["score"] >= top * 0.8]
    except Exception:
        return ""
    if not hits:
        return ""
    return "\n".join(_fmt(h) for h in hits)


def overview() -> str:
    """Always-on short orientation: main areas and the projects that are active lately."""
    if not DB_PATH.exists():
        return "(המפה עדיין נבנית)"
    projs = recent_projects(6)
    lines = ["אזורים עיקריים: ~/Downloads (רוב הפרויקטים והקבצים), ~/Documents, ~/Desktop, ~/Movies, ~/Pictures, ~/GDrive"]
    if projs:
        lines.append("פרויקטים פעילים לאחרונה: " + ", ".join(f"{p['name']} ({p['path']})" for p in projs))
    return "\n".join(lines)


# ---------------------------------------------------------------------------------------------- CLI

def _main(argv: list[str]) -> None:
    if not argv or argv[0] in ("-h", "--help"):
        print(__doc__)
        return
    if argv[0] == "build":
        build(verbose=True)
        return
    if argv[0] == "--context":
        t0 = time.perf_counter()
        out = context_for(" ".join(argv[1:]))
        print(out or "(אין התאמה)")
        print(f"\n[{(time.perf_counter() - t0) * 1000:.1f} ms]")
        return
    q = " ".join(argv)
    t0 = time.perf_counter()
    res = search(q, limit=10)
    dt = (time.perf_counter() - t0) * 1000
    print("terms:", query_terms(q))
    for r in res:
        print(r["score"], _fmt(r))
    print(f"[{dt:.1f} ms, {len(res)} results]")


if __name__ == "__main__":
    _main(sys.argv[1:])
