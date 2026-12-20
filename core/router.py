"""Two-tier decision router.

Tier 0 — regex fast path (<1 ms, no model) for everyday one-shot commands.
Tier 1 — a small fast model that decides: chat or act, how complex (which model tier works on it),
         and whether Miri should look at the screen first.
"""

from __future__ import annotations

import os
import re
import sys
import time
from typing import Any

from config import settings
from core import atlas, decision, llm
from core.schemas import FastAction, RouteDecision

APP_ALIASES: dict[str, str] = {
    "כרום": "Google Chrome", "גוגל כרום": "Google Chrome", "chrome": "Google Chrome", "קרום": "Google Chrome", "גוגל קרום": "Google Chrome", "גוגלכרום": "Google Chrome",
    "ספארי": "Safari", "safari": "Safari",
    "טרמינל": "Terminal", "terminal": "Terminal",
    "פתקים": "Notes", "הערות": "Notes", "notes": "Notes",
    "פיינדר": "Finder", "finder": "Finder",
    "הגדרות": "System Settings", "הגדרות מערכת": "System Settings", "settings": "System Settings",
    "מחשבון": "Calculator", "calculator": "Calculator",
    "ווטסאפ": "WhatsApp", "וואטסאפ": "WhatsApp", "וואצאפ": "WhatsApp", "whatsapp": "WhatsApp",
    "ספוטיפיי": "Spotify", "spotify": "Spotify",
    "סלאק": "Slack", "slack": "Slack",
    "הודעות": "Messages", "messages": "Messages",
    "מייל": "Mail", "דואר": "Mail", "mail": "Mail",
    "לוח שנה": "Calendar", "יומן": "Calendar", "calendar": "Calendar",
    "תזכורות": "Reminders", "reminders": "Reminders",
    "מוזיקה": "Music", "music": "Music",
    "תמונות": "Photos", "photos": "Photos",
    "וורד": "Microsoft Word", "word": "Microsoft Word",
    "אקסל": "Microsoft Excel", "excel": "Microsoft Excel",
    "פאוורפוינט": "Microsoft PowerPoint", "powerpoint": "Microsoft PowerPoint",
    "זום": "zoom.us", "zoom": "zoom.us",
    "טלגרם": "Telegram", "telegram": "Telegram",
    "vs code": "Visual Studio Code", "vscode": "Visual Studio Code", "וי אס קוד": "Visual Studio Code",
    "app store": "App Store", "אפ סטור": "App Store",
}

# Hebrew imperatives in masculine and feminine forms (users talk to Miri both ways).
OPEN = r"(?:פתח|תפתח|פתחי|תפתחי|עבור ל|תעבור ל|עברי ל|תעברי ל|open|launch)"
# "מירי, תוכלי בבקשה לפתוח…" / "את יכולה לפתוח…" / "אני רוצה שתפתחי…" — the polite wrapper around a plain command
_FILLER = r"(?:(?:יופי|אוקיי|אוקי|טוב|מעולה|סבבה|מדהים|עכשיו|רגע|יאללה|אז|ועכשיו)[,\s]+)*"
_POLITE = (r"(?:היי\s+)?(?:מירי[,\s]*)?" + _FILLER + r"(?:מירי[,\s]*)?(?:האם\s+)?(?:בבקשה\s+)?"
           r"(?:(?:את\s+)?(?:תוכלי|תוכל|יכולה|יכול|אפשר)\s+(?:בבקשה\s+)?(?:לי\s+)?|אני\s+רוצה\s+ש|בואי\s+|תעשי\s+לי\s+טובה\s+(?:ו)?)?(?:בבקשה\s+)?")
_INFINITIVE = {"לפתוח": "תפתחי", "לסגור": "תסגרי", "לגלול": "תגללי", "להגביר": "תגבירי", "להחליש": "תחלישי", "להשתיק": "תשתיקי",
               "לנגן": "תנגני", "לשים": "תשימי", "לעבור": "תעברי", "לנעול": "תנעלי", "לכבות": "תכבי", "לרענן": "תרענני",
               "להגדיל": "תגדילי", "להקטין": "תקטיני", "לסדר": "תסדרי", "להעביר": "תעבירי", "להפעיל": "תפעילי", "לבטל": "תבטלי",
               "להוריד": "תורידי", "להנמיך": "תנמיכי", "להעלות": "תעלי", "לחזור": "תחזרי", "ללחוץ": "תלחצי"}

ROUTER_SYSTEM_PROMPT = """You are the decision router of Miri, a voice assistant that controls a Mac.
Classify the user's request (Hebrew or English):
- mode: "chat" when it can be answered from general knowledge or conversation alone (facts, advice, jokes, translation,
  math, writing text to read aloud). "act" when it needs the computer: apps, files, browser, web lookups of live data
  (news, weather, prices), screen, system settings, timers, notes, reminders, calendar, messages, memory about the user
  ("remember that...", "what's my..."), Miri knowing/learning the user's VOICE, or running a saved routine.
- domain: main area.
- needs_screen: true ONLY if the user refers to what is visible now ("click this", "what's on my screen", "in this window").
- complexity: simple (1–2 actions), standard (multi-step), complex (multi-app orchestration, debugging, tricky UI).
- reason_he: 3–8 Hebrew words.
Return JSON only."""


_HE_NUM = {
    "אפס": 0, "אחת": 1, "אחד": 1, "שתיים": 2, "שניים": 2, "שתי": 2, "שני": 2, "שלוש": 3, "שלושה": 3, "ארבע": 4, "ארבעה": 4,
    "חמש": 5, "חמישה": 5, "שש": 6, "שישה": 6, "שבע": 7, "שבעה": 7, "שמונה": 8, "תשע": 9, "תשעה": 9, "עשר": 10, "עשרה": 10,
    "חמש עשרה": 15, "עשרים": 20, "עשרים וחמש": 25, "שלושים": 30, "ארבעים": 40, "ארבעים וחמש": 45, "חמישים": 50,
    "שישים": 60, "שבעים": 70, "שמונים": 80, "תשעים": 90, "מאה": 100, "מקסימום": 100, "המקסימום": 100,
}
_NUM = r"(\d{1,3}|" + "|".join(sorted(map(re.escape, _HE_NUM), key=len, reverse=True)) + r")"


def _num(tok: str) -> int:
    return int(tok) if tok.isdigit() else _HE_NUM[tok]


def _app(name: str) -> str | None:
    name = name.strip()
    for cand in (name, name[1:] if name[:1] in "הל" else name):
        if cand in APP_ALIASES:
            return APP_ALIASES[cand]
    return None


def _plan(tool: str, args: dict[str, Any], title: str, spoken: str = "") -> FastAction:
    return FastAction(tool=tool, args=args, title_he=title, spoken_he=spoken or title)


class DecisionRouter:
    def try_fast(self, text: str) -> FastAction | None:
        low = re.sub(r"[.!?,]+$", "", text.strip().lower())
        low = re.sub(r"^" + _POLITE, "", low).strip()
        low = re.sub(r"[,\s]+(?:בבקשה|תודה|please)$", "", low).strip()  # "תפתחי את הדפדפן בבקשה"
        low = re.sub(r"[?]+$", "", low).strip()
        first, _, rest = low.partition(" ")
        if first in _INFINITIVE:  # "תוכלי לפתוח את כרום" → "תפתחי את כרום"
            low = (_INFINITIVE[first] + " " + rest).strip()

        if re.fullmatch(r"(השתק|תשתיק|השתיקי|תשתיקי|mute)", low):
            return _plan("system_volume", {"level": 0}, "השתקת הקול", "משתיקה")
        m = re.fullmatch(r"(?:ת?שנה|ת?שני|כוון|ת?כווני|ת?שים|ת?שימי|ת?העבירי|תעבירי|תורידי|הורידי|תעלי|העלי|ת?הגבירי)?\s*(?:את\s+)?"
                         r"(?:ה?ו?ו?לי?ום|ה?וולום|עוצמת (?:ה)?שמע|ה?עוצמה|ה?קול|volume)\s*(?:ל-?|על\s*|עד\s*)?\s*" + _NUM + r"\s*(?:%|אחוז|אחוזים)?", low)
        if m:
            lvl = max(0, min(100, _num(m.group(1))))
            return _plan("system_volume", {"level": lvl}, f"עוצמת שמע ל-{lvl}%", f"ווליום {lvl}")

        _vol = (r"(?:\s+(?:לי|לנו))?(?:\s+(?:קצת|עוד|טיפה))?(?:\s+(?:את\s+)?(?:ה?ווליום|ה?וולום|ה?קול|ה?עוצמה|ה?סאונד|עוצמת (?:ה)?שמע|volume))?"
                r"(?:\s+(?:קצת|עוד|טיפה))?(?:\s+(?:במחשב|של המחשב|ב?מק))?")
        if re.fullmatch(r"(?:הגבר|הגבירי|תגביר|תגבירי|תגבי|תגברי|תעלי|העלי|תעלה|תוסיפי)" + _vol + r"|(?:volume up|louder)", low) and not re.fullmatch(r"(?:תעלי|העלי|תעלה|תוסיפי)", low):
            return _plan("system_volume", {"change": 15}, "הגברת הקול", "מגבירה")
        if re.fullmatch(r"(?:החלש|החלישי|תחליש|תחלישי|הנמך|הנמיכי|תנמיכי|תורידי|הורידי|תוריד)" + _vol + r"|(?:volume down|quieter)", low) and not re.fullmatch(r"(?:תורידי|הורידי|תוריד)", low):
            return _plan("system_volume", {"change": -15}, "החלשת הקול", "מחלישה")

        m = re.fullmatch(r"(?:תחליפי|החליפי|תעברי|עברי|תעבור|עבור|תקפצי|קפצי)\s*ל-?\s*([a-zA-Z\u0590-\u05FF0-9 .]+)|switch to ([a-z0-9 .]+)", low)
        if m and _app(m.group(1) or m.group(2) or ""):
            app = _app(m.group(1) or m.group(2))
            return _plan("app_open", {"app_name": app}, f"מעבר ל-{app}", f"עוברת ל{app}")
        m = re.fullmatch(r"(?:סגור|סגרי|תסגרי|תסגור|צאי מ|תצאי מ|quit)\s*(?:את\s+)?([a-zA-Z\u0590-\u05FF0-9 .]+)", low)
        if m and _app(m.group(1)):
            app = _app(m.group(1))
            return _plan("app_quit", {"app_name": app}, f"סגירת {app}", f"סוגרת את {app}")

        m = re.fullmatch(OPEN + r"\s+(?:את\s+)?([a-zA-Z\u0590-\u05FF0-9 .]+)", low)
        if m:
            target = m.group(1).strip()
            if target in ("דפדפן", "הדפדפן", "browser", "the browser"):
                app = str(getattr(settings, "default_browser", "") or "Google Chrome")
                return _plan("app_open", {"app_name": app}, f"פתיחת {app}", f"פותחת את {app}")
            if target not in APP_ALIASES and target.startswith("ה") and target[1:] in APP_ALIASES:
                target = target[1:]
            if target in APP_ALIASES:
                app = APP_ALIASES[target]
                return _plan("app_open", {"app_name": app}, f"פתיחת {app}", f"פותחת את {app}")
            hit = atlas.resolve_open(target)  # the map: apps by Hebrew name, folders, projects, documents
            if hit:
                if hit["kind"] == "app":
                    return _plan("app_open", {"app_name": hit["name"]}, f"פתיחת {hit['name']}", f"פותחת את {hit['name']}")
                return _plan("system_open_path", {"path": hit["path"]}, f"פתיחת {hit['name']}", f"פותחת את {hit['name']}")
            if re.fullmatch(r"[a-z0-9 .]+", target) and " and " not in target:
                return _plan("app_open", {"app_name": target}, f"פתיחת {target}", f"פותחת את {target}")

        if re.search(r"(ת?למדי|ללמוד|תכירי|להכיר)\s+(את\s+)?(ה)?קול שלי|(learn|recogni[sz]e) my voice", low):
            return _plan("voice_enroll", {}, "לימוד הקול שלך", "")
        if re.search(r"(את\s+)?(מכירה|מזהה|זיהית|יודעת לזהות)\s+(את\s+)?(ה)?קול שלי|(do you know|know) my voice", low):
            return _plan("voice_status", {}, "מה אני יודעת על הקול שלך", "")

        simple: list[tuple[str, str, dict[str, Any], str, str]] = [
            # instant screen commands (Freefall-style, no model): wherever the mouse / focus is
            (r"(?:ת?גללי|ת?גלגלי|גלול|תגלול|גלי|תגלי)\s*(?:ל)?מטה|(?:ת?רדי|רד)\s*(?:ל)?מטה|scroll down", "gui_scroll", {"dy": -8}, "גלילה למטה", ""),
            (r"(?:ת?גללי|ת?גלגלי|גלול|תגלול|גלי|תגלי)\s*(?:ל)?מעלה|(?:ת?עלי|עלה)\s*(?:ל)?מעלה|scroll up", "gui_scroll", {"dy": 8}, "גלילה למעלה", ""),
            (r"(?:ת?עברי ל|ת?עבירי ל)?(?:ה)?(?:לשונית|טאב|כרטיסייה|כרטיסיה) (?:ה)?(?:הבאה|הבא)|next tab", "gui_hotkey", {"keys": "ctrl+tab"}, "הלשונית הבאה", ""),
            (r"(?:ת?עברי ל|ת?חזרי ל)?(?:ה)?(?:לשונית|טאב|כרטיסייה|כרטיסיה) (?:ה)?(?:הקודמת|הקודם|קודמת|קודם)|previous tab", "gui_hotkey", {"keys": "ctrl+shift+tab"}, "הלשונית הקודמת", ""),
            (r"(?:ת?פתחי )?(?:לשונית|טאב|כרטיסייה|כרטיסיה) חדש(?:ה)?|new tab", "gui_hotkey", {"keys": "cmd+t"}, "לשונית חדשה", ""),
            (r"(?:ת?גדילי|הגדילי|תגדיל|זום אין|zoom in)(?: את)?(?: ה)?(?:מסך|טקסט|דף|כתב|אותיות)?", "gui_hotkey", {"keys": "cmd+equal"}, "הגדלה", ""),
            (r"(?:ת?קטיני|הקטיני|תקטין|זום אאוט|zoom out)(?: את)?(?: ה)?(?:מסך|טקסט|דף|כתב|אותיות)?", "gui_hotkey", {"keys": "cmd+minus"}, "הקטנה", ""),
            (r"(?:ת?לחצי |לחצי )?(?:אנטר|enter)", "gui_hotkey", {"keys": "enter"}, "Enter", ""),
            (r"(רענן|רענני|תרענני|רענן דף|רענן את הדף|reload|refresh)", "browser_navigate", {"action": "reload"}, "רענון הדף", "מרעננת"),
            (r"(חזור אחורה|חזרי אחורה|אחורה|back)", "browser_navigate", {"action": "back"}, "חזרה אחורה בדפדפן", ""),
            (r"(סגור|סגרי|תסגרי|תסגור) (את )?(ה)?(לשונית|טאב|כרטיסייה|כרטיסיה)( הזאת| הזו| הזה)?|close tab", "browser_close_tab", {}, "סגירת הלשונית", ""),
            (r"(הצג|הציגי|מה ה|איזה)\s*לשוניות( פתוחות)?|list tabs", "browser_list_tabs", {}, "רשימת לשוניות", ""),
            (r"(ת?נגני|נגן|ת?המשיכי|המשך|ת?שימי|שים|ת?דליקי|הדליקי|תדליק) (לי |לנו )?(את )?(ה)?(מוזיקה|שיר|משהו|קצת מוזיקה)|play( music)?", "media_control", {"action": "play"}, "ניגון מוזיקה", "מנגנת"),
            (r"((ת?נגני|ת?שימי|ת?עבירי ל|ת?עברי ל|תעבירי)\s*(את )?)?((ה)?שיר (ה)?הבא|הבא)", "media_control", {"action": "next"}, "השיר הבא", ""),
            (r"((ת?נגני|ת?שימי|ת?חזרי ל)\s*(את )?)?(ה)?שיר (ה)?קודם", "media_control", {"action": "previous"}, "השיר הקודם", ""),
            (r"((ת?שימי|ת?עבירי ל|ת?העבירי ל|ת?הפעילי|ת?דליקי|תדליקי)\s*(את )?)?(ל)?(ה)?(מצב כהה|מצב לילה|dark mode)", "system_dark_mode", {"enabled": True}, "מצב כהה", "מצב כהה"),
            (r"((ת?כבי|ת?בטלי)\s*(את )?(ה)?(מצב כהה|מצב לילה))|((ת?שימי|ת?עבירי ל|ת?חזרי ל)\s*)?(ל)?(ה)?(מצב בהיר|מצב יום|light mode)", "system_dark_mode", {"enabled": False}, "מצב בהיר", "מצב בהיר"),
            (r"כמה (סוללה|בטריה|בטרייה)( יש לי| נשאר(ה)?( לי)?| יש)?( במחשב)?|(מה )?(מצב|אחוז) (ה)?(סוללה|בטריה|בטרייה)|battery", "system_info", {}, "בדיקת הסוללה", ""),
            (r"(עצור|עצרי|תעצרי|השהה|השהי) (את )?(ה)?(מוזיקה|שיר)|pause( music)?", "media_control", {"action": "pause"}, "השהיית מוזיקה", ""),
            (r"((ה)?שיר (ה)?הבא|הבא|next( song)?|תעבירי שיר|העבירי שיר)", "media_control", {"action": "next"}, "השיר הבא", ""),
            (r"((ה)?שיר (ה)?קודם|הקודם|previous( song)?)", "media_control", {"action": "previous"}, "השיר הקודם", ""),
            (r"(מה מתנגן|איזה שיר זה|what'?s playing)", "media_control", {"action": "now_playing"}, "מה מתנגן עכשיו", ""),
            (r"(נעל|נעלי|תנעלי) (את )?(ה)?(מסך|מחשב)|lock( the)? screen", "system_lock_screen", {}, "נעילת המסך", "נועלת"),
            (r"(כבה|כבי|תכבי) (את )?(ה)?מסך", "system_sleep_display", {}, "כיבוי המסך", ""),
            (r"(מצב כהה|מצב לילה|dark mode)", "system_dark_mode", {}, "החלפת מצב כהה", ""),
            (r"(מה|כמה) (ה)?שעה( עכשיו)?|what time is it", "system_info", {}, "בדיקת השעה", ""),
            (r"(מה|איזה) (ה)?(תאריך|יום)( היום)?|what'?s the date", "system_info", {}, "בדיקת התאריך", ""),
            (r"(בטל|בטלי|תבטלי) (את )?(ה)?פעולה (ה)?אחרונה|undo", "undo_last", {}, "ביטול הפעולה האחרונה", ""),
        ]
        for pat, tool, args, title, spoken in simple:
            if re.fullmatch(pat, low):
                return _plan(tool, args, title, spoken)

        m = re.fullmatch(r"(?:סדר|סדרי|תסדרי|שים|שימי|הזז|הזיזי) (?:את )?(?:ה)?(?:חלון )?(?:לצד |בצד |ל|ב)?(שמאל|ימין|מסך מלא|מלא|מרכז|אמצע)", low)
        if m:
            lay = {"שמאל": "left", "ימין": "right", "מסך מלא": "maximize", "מלא": "maximize", "מרכז": "center", "אמצע": "center"}[m.group(1)]
            return _plan("app_arrange_window", {"layout": lay}, f"סידור החלון ({m.group(1)})", "")

        if re.fullmatch(r"(?:ת?שימי|ת?הפעילי|ת?כווני|ת?פעילי)?\s*טיימר\s*(?:של|ל|ל-)?\s*(?:חצי שעה|רבע שעה)", low):
            n = 30 if "חצי" in low else 15
            return _plan("timer_set", {"seconds": n * 60, "label": f"טיימר {n} דקות"}, f"טיימר ל-{n} דקות", f"טיימר ל-{n} דקות, מתחיל")
        m = re.fullmatch(r"(?:ת?שימי|ת?הפעילי|ת?כווני|ת?פעילי)?\s*טיימר\s*(?:של|ל|ל-)?\s*" + _NUM + r"\s*(דקות|דקה|שניות|שעה|שעות)", low)
        if m:
            n = _num(m.group(1))
            mult = {"דקות": 60, "דקה": 60, "שניות": 1, "שעה": 3600, "שעות": 3600}[m.group(2)]
            return _plan("timer_set", {"seconds": n * mult, "label": f"טיימר {n} {m.group(2)}"}, f"טיימר ל-{n} {m.group(2)}", f"טיימר ל-{n} {m.group(2)}, מתחיל")
        return None

    def route(self, user_text: str, context: dict[str, Any]) -> RouteDecision:
        t0 = time.perf_counter()
        visual = ("במסך", "על המסך", "כפתור", "לחץ על", "לחצי על", "תלחצי", "פה", "כאן", "בחלון הזה", "screen", "click", "this window")
        heuristic_screen = any(h in user_text.lower() for h in visual)
        # 1st choice: Google's Gemini Decision 1 — a dedicated decision model (~200 ms, no text generation).
        if decision.available() and os.getenv("MIRI_DECISION", "1") == "1":
            try:
                d = RouteDecision.model_validate(decision.route(user_text, context))
                d.needs_screen = d.needs_screen or heuristic_screen
                d.router_engine = decision.MODEL
                d.latency_ms = int((time.perf_counter() - t0) * 1000)
                return d
            except Exception as e:
                print(f"[router] {decision.MODEL} failed, falling back to LLM router: {str(e)[:200]}", file=sys.stderr)
                prompt = f"Frontmost app: {context.get('frontmost_app', '')}\nActive tab: {context.get('browser_active_tab', {}).get('title', '')}\nRequest: {user_text}"
        d = None
        for _attempt in range(2):  # a truncated/garbled JSON answer is retried once before falling back
            try:
                data = llm.json_call(settings.router_model, ROUTER_SYSTEM_PROMPT, prompt, RouteDecision.model_json_schema(),
                                     "route_decision", max_tokens=450)
                d = RouteDecision.model_validate(data)
                d.router_engine = settings.router_model
                break
            except Exception:
                d = None
        if d is None:
            d = RouteDecision(mode="act", domain="gui_navigation" if heuristic_screen else "multi_domain", needs_screen=heuristic_screen,
                              complexity="standard", confidence=0.6, reason_he="ניתוב גיבוי", router_engine="heuristic-fallback")
        d.latency_ms = int((time.perf_counter() - t0) * 1000)
        return d
