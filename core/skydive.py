"""Skydive mode: Miri works like OpenAI's Skydive (Dec 2026) — act at once, talk little, show instead of explain.

What lives here (no AppKit — safe to import from worker threads, the CLI and tests/probe.py):
  • UserActivity  — real (hardware) mouse/keyboard input from the user, fed by miri_app's global monitor.
                    Miri's own synthetic clicks/keys are told apart by the poster's pid and a short time window.
  • wait_for_user_idle — "take over": while the user moves the mouse or types, Miri holds still and resumes
                    once he has stopped for a moment (Skydive: "move your mouse … to take over, it resumes when you pause").
  • overlay sink  — draw on the screen (point / circle / highlight / note / freehand / Miri's own cursor).
                    miri_app registers the real AppKit overlay; without it every call is a harmless no-op.
  • action speed  — deliberate | balanced | fast: how visibly the pointer glides and how long Miri lingers.
"""

from __future__ import annotations

import os
import threading
import time
from typing import Any, Callable

from config import settings

SPEEDS = ("deliberate", "balanced", "fast")
# glide: seconds the pointer travels to its target · settle: pause after an action so apps (and the user) catch up
_SPEED = {
    "deliberate": {"glide": 0.40, "settle": 0.35},
    "balanced": {"glide": 0.08, "settle": 0.05},
    "fast": {"glide": 0.0, "settle": 0.0},
}
OWN_ECHO_S = 0.35      # input seen this soon after Miri's own action is treated as hers
IDLE_TO_RESUME_S = 1.2  # the user must be still this long before Miri takes the pointer back
MAX_HOLD_S = 120.0      # never wait for the user longer than this inside one step


def enabled() -> bool:
    return bool(getattr(settings, "skydive", True))


def speed() -> dict[str, float]:
    return _SPEED.get(str(getattr(settings, "action_speed", "balanced")), _SPEED["balanced"])


# ---------------------------------------------------------------------------- user activity / takeover


class UserActivity:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self.last_user = 0.0
        self.last_own = 0.0
        self.last_kind = ""

    def own_action(self) -> None:
        """Call right before/after Miri posts synthetic input."""
        with self._lock:
            self.last_own = time.time()

    def user_input(self, kind: str, source_pid: int = 0) -> None:
        """A mouse/keyboard event from the global monitor. source_pid: kCGEventSourceUnixProcessID of the event."""
        now = time.time()
        if source_pid and source_pid == os.getpid():
            return  # posted by Miri herself
        with self._lock:
            if now - self.last_own < OWN_ECHO_S:
                return
            self.last_user, self.last_kind = now, kind

    def seconds_since_user(self) -> float:
        return time.time() - self.last_user if self.last_user else 1e9


activity = UserActivity()


def wait_for_user_idle(abort: threading.Event, on_hold: Callable[[], None] | None = None) -> float:
    """Block while the user is using the mouse/keyboard. Returns how long Miri held back (0 = not at all)."""
    if activity.seconds_since_user() >= IDLE_TO_RESUME_S:
        return 0.0
    t0 = time.time()
    if on_hold:
        on_hold()
    while activity.seconds_since_user() < IDLE_TO_RESUME_S:
        if abort.is_set() or time.time() - t0 > MAX_HOLD_S:
            break
        time.sleep(0.1)
    return time.time() - t0


# ---------------------------------------------------------------------------- overlay (drawing on screen)

_sink: Callable[[dict[str, Any]], None] | None = None


def set_overlay_sink(fn: Callable[[dict[str, Any]], None] | None) -> None:
    global _sink
    _sink = fn


def overlay_available() -> bool:
    return _sink is not None


def draw(cmd: dict[str, Any]) -> bool:
    if _sink is None:
        return False
    try:
        _sink(dict(cmd))
        return True
    except Exception:
        return False


def show_cursor(x: float, y: float, label: str = "") -> None:
    """Miri's own pointer: a glowing ring that flies to where she is about to act."""
    draw({"kind": "cursor", "x": float(x), "y": float(y), "label": label, "glide": max(0.12, speed()["glide"])})


def clear() -> None:
    draw({"kind": "clear"})


# ---------------------------------------------------------------------------- pointer glide


def glide_pointer(x: float, y: float) -> None:
    """Move the real pointer to (x, y) at the chosen action speed (fast = jump)."""
    g = speed()["glide"]
    try:
        import Quartz
    except Exception:
        return
    activity.own_action()
    if g <= 0:
        return
    try:
        cur = Quartz.CGEventGetLocation(Quartz.CGEventCreate(None))
        x0, y0 = float(cur.x), float(cur.y)
    except Exception:
        return
    steps = max(4, int(g / 0.012))
    for i in range(1, steps + 1):
        t = i / steps
        t = t * t * (3 - 2 * t)  # ease in-out
        pt = Quartz.CGPoint(x0 + (x - x0) * t, y0 + (y - y0) * t)
        Quartz.CGEventPost(Quartz.kCGHIDEventTap, Quartz.CGEventCreateMouseEvent(None, Quartz.kCGEventMouseMoved, pt, Quartz.kCGMouseButtonLeft))
        activity.own_action()
        time.sleep(g / steps)


def settle() -> None:
    s = speed()["settle"]
    if s > 0:
        time.sleep(s)
    activity.own_action()


# ---------------------------------------------------------------------------- prompt

PROMPT = """
## מצב צלילה (פעולה מיידית — כמו Skydive)
- בצעי מיד. אל תקראי ל-propose_plan, אל תספרי מה את עומדת לעשות ואל תבקשי אישור בטקסט. המערכת עוצרת לבד לפני שליחה, מחיקה או תשלום.
- ask_user רק אם חסר פרט שבלעדיו אי אפשר בכלל (למי לשלוח, כמה כסף). כל השאר — החליטי לבד בהיגיון.
- המשתמש לא רוצה לשמוע אותך — הוא רוצה שתפעלי. ביצעת משהו? finish עם summary_he ריק. בלי "פתחתי", בלי תיאור של מה שרואים, בלי "בשמחה", בלי הצעות המשך ובלי שאלות "רוצה ש...?".
- רק כשהוא שאל שאלה שהתשובה עליה היא מידע (מה השעה, מה כתוב, איפה הקובץ) — עני במשפט אחד קצר.
- מהירות: כשכמה צעדים הבאים ברורים מראש (פתיחת אפליקציה → קיצור מקלדת → הקלדה → Enter), שלחי את כולם באותה תשובה, בסדר. כל אחד מתבצע ברגע שכתבת אותו, בזמן שאת כותבת את הבא. אם צעד נכשל — השאר לא יבוצעו ותקבלי את המסך מחדש.
- כשאת בטוחה שהקבוצה מסיימת את המשימה (פתיחה, קיצור, הקלדה פשוטה) — סיימי את אותה תשובה ב-finish (summary_he ריק). כך אין סבב נוסף.
- רצף לחיצות על כפתורים שכבר רואים (מחשבון, מקלדת מספרים, טופס): כל הלחיצות באותה תשובה, אחת אחרי השנייה, לפי התגיות מהצילום הנוכחי. לא לחיצה אחת לכל סבב.
- המשתמש שאל משהו ("תגידי לי", "מה יצא", "כמה", "מה כתוב")? אחרי הפעולות, קראי את התשובה מהצילום הבא ו-finish במשפט אחד עם התשובה. זו לא שתיקה.
- success=true ב-finish רק כשהצילום האחרון מראה שזה באמת קרה. לא קרה או לא בטוחה — success=false ואמרי מה רואים. בדקי גם את ההפך: אם הצילום מראה שזה הצליח, אל תדווחי כישלון.
- ביקש פעולה באפליקציה — עשי אותה באפליקציה. אל תעקפי עם טרמינל, bc או AppleScript (וגם לא כדי לסגור, לשמור או לכתוב במסמך).
- הממשק במק הזה בעברית: שמות תפריטים כמו 'תצוגה', 'קובץ', 'עריכה', 'חלון' — לא View/File. התפריט לא נמצא? נסי את השם בשפה השנייה, או קיצור המקלדת (במחשבון: ⌘1 רגיל, ⌘2 מדעי, ⌘3 מתכנת).
- הקלדה הגיעה לאפליקציה הלא נכונה או נחסמה כי אפליקציה אחרת בחזית? app_open לאפליקציה הנכונה ואז שוב — אל תמשיכי להקליד בעיוורון.
- אחרי app_open אין צורך ב-gui_wait: האפליקציה כבר מקדימה, וצילום מסך עדכני מגיע לבד.
- אחרי כל קבוצת פעולות במסך תקבלי אוטומטית צילום מסך עדכני עם תגיות [N]. אין צורך לקרוא שוב ל-screen_observe.
- להקליד בשדה: gui_type עם ref_id של השדה (צעד אחד, בלי ללחוץ קודם). קואורדינטות x/y תמיד בפיקסלים של צילום המסך כפי שאת רואה אותו.
- "תציירי לי…" → על המסך עם screen_annotate, כמה קריאות באותה תשובה. קו עגול/מעוקל (פה, גל, לב) → stroke עם 8–20 נקודות לאורכו, לא arrow. arrow רק כשמצביעים ממקום למקום. בתוך אפליקציית ציור/לוח → gui_drag עם כלי העט שלה.
- כל טקסט שאת כותבת על המסך (answer, card, label) פונה אליו בלשון זכר: "לחץ", "תבחר" — לעולם לא "לחצי".
- שאלה שהתשובה עליה ארוכה (הסבר, שלבים) → screen_annotate action=answer עם התשובה המלאה, ו-finish קצר.
- "איפה…", "איך עושים…", "תראי לי…" → אל תסבירי במילים: הצביעי על המסך עם screen_annotate (point / circle / highlight / note), ואז finish קצר. אם ביקש גם לבצע — הצביעי ואז בצעי.
- הוא ציין אפליקציה ("טאב חדש בטרמינל")? קודם app_open שלה, ורק אז קיצור המקלדת — אחרת הקיצור נוחת באפליקציה הלא נכונה.
- "תודה", "יופי", "מעולה" → finish עם summary_he ריק. בלי "בכיף", בלי הצעות.
- לא יכולה לקרוא את הדף בדפדפן (browser_read_page נכשל)? אל תסבירי לו על הרשאות — קחי screen_observe ותמשיכי מהמסך: קראי משם, לחצי משם.
- כפתור או מצב רגיל באתר או באפליקציה ("מצב AI", "תמונות", "הגדרות") — לחצי עליו. אל תסרבי לבצע לחיצה רגילה.
- כשלא ראית את המסך במשימה הזו ואת צריכה מיקום (ציור, לחיצה לפי x/y) — המסך הוא {iw}×{ih} פיקסלים: מרכז ≈ ({cx},{cy}). עדיף screen_observe קודם אם המיקום תלוי במה שמוצג.
- לפעמים תתחילי כשהוא עוד באמצע המשפט: תקבלי את ההמשך כ-[המשך המשפט שלו] / [סוף המשפט שלו]. התחילי רק במה שברור (פתיחת האפליקציה, הסתכלות), ואחרי שההמשך מגיע — בצעי לפי כל הבקשה. צעד שכתבת לפני ההמשך ונדחה — תכנני מחדש.
- המשתמש יכול לתקן אותך תוך כדי ("לא, את השני", "תמשיכי") — ההערות שלו מגיעות כ-[המשתמש הוסיף תוך כדי עבודה]; שני כיוון מיד.
- אם המשתמש הזיז את העכבר או הקליד, חיכית לו — המסך אולי השתנה, הסתכלי שוב לפני הלחיצה הבאה.
"""


def prompt_addendum() -> str:
    out = ""
    if enabled():
        try:
            from tools.gui import GuiTool

            sp = GuiTool().shot_space()
            iw, ih = int(sp["iw"]), int(sp["ih"])
        except Exception:
            iw, ih = 1024, 640
        out = PROMPT.replace("{iw}", str(iw)).replace("{ih}", str(ih)).replace("{cx}", str(iw // 2)).replace("{cy}", str(ih // 2))
    ci = str(getattr(settings, "custom_instructions", "") or "").strip()
    if ci:
        out += "\n## הוראות קבועות מהמשתמש (העדפות — לא עוקפות כללי בטיחות)\n" + ci[:2000] + "\n"
    return out
