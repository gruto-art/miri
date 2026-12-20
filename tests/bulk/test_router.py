"""Tier-0 regex router: DecisionRouter.try_fast (core/router.py). No model, no actions."""

from __future__ import annotations

import unittest
from unittest import mock

import _env  # noqa: F401  (safety guard, must be first)
from config import settings
from core.router import DecisionRouter
from core.schemas import FastAction

R = DecisionRouter()


def fast(text: str):
    return R.try_fast(text)


def _shape_ok(a) -> None:
    assert isinstance(a, FastAction), f"not a FastAction: {a!r}"
    assert isinstance(a.tool, str) and a.tool, "empty tool"
    assert isinstance(a.args, dict), "args not a dict"
    assert isinstance(a.title_he, str) and a.title_he, "empty title"


class VolumeTests(unittest.TestCase):
    UP = [
        "תגבירי", "הגבירי", "תגבירי את הווליום", "תגבירי לי את הווליום", "תגבירי לי קצת את הווליום",
        "תגבירי קצת", "תגבירי עוד", "הגבר", "תגבירי טיפה את הקול", "תגבי", "תגברי", "הגבירי את הקול",
        "תגבירי את העוצמה", "תגבירי את הסאונד", "תגבירי את הווליום במחשב", "תגבירי את הווליום של המחשב",
        "volume up", "louder", "תגבירי!", "יופי תגבירי", "אוקיי תגבירי את הווליום", "עכשיו תגבירי",
        "אוקיי עכשיו תגבירי לי קצת את הווליום", "מירי, תגבירי את הווליום", "מירי תגבירי", "היי מירי תגבירי קצת",
        "תוכלי בבקשה להגביר את הווליום", "את יכולה להגביר את הקול", "אני רוצה שתגבירי את הווליום",
        "תעלי את הווליום", "העלי את הווליום", "תוסיפי ווליום", "סבבה תגבירי", "מעולה, תגבירי לי את הווליום",
    ]
    DOWN = [
        "תורידי את הווליום", "תורידי לי את הווליום", "תורידי קצת את הווליום",
        "החלישי", "תחליש", "תחלישי את הקול", "הנמיכי", "תנמיכי את הווליום", "הנמיכי את העוצמה",
        "volume down", "quieter", "יופי תורידי את הווליום", "אוקיי תנמיכי", "עכשיו תורידי את הווליום",
        "מירי תורידי קצת את הווליום", "תוכלי בבקשה להנמיך את הווליום", "תורידי את הסאונד",
        "תורידי את הווליום במחשב", "תורידי עוד את הווליום", "תוריד את הווליום",
        "תחלישי את העוצמה", "תנמיכי לי את הקול",
    ]
    SET = [  # (phrase, level)
        ("ווליום 30", 30), ("וולום 30", 30), ("ווליום 30%", 30), ("ווליום ל-20", 20), ("ווליום על 50", 50),
        ("ווליום עד 70", 70), ("ווליום חמישים", 50), ("ווליום שמונים אחוז", 80), ("ווליום מאה", 100),
        ("ווליום 150", 100), ("ווליום 0", 0), ("ווליום אפס", 0), ("תשימי את הווליום על 40", 40),
        ("שימי ווליום 25", 25), ("תשני את הווליום ל-60", 60), ("הווליום 35", 35), ("עוצמת השמע 45", 45),
        ("הקול 45", 45), ("עוצמה 60", 60), ("volume 40", 40), ("ווליום 30 אחוז", 30),
        ("יופי ווליום 30", 30), ("אוקיי ווליום 30", 30), ("עכשיו ווליום 30", 30), ("מירי, ווליום 30", 30),
        ("ווליום למקסימום", 100), ("ווליום 200", 100), ("תורידי את הווליום ל-10", 10),
        ("ווליום ל-15", 15), ("תגדירי ווליום 50", None),
    ]
    MUTE = ["השתק", "תשתיק", "השתיקי", "תשתיקי", "mute", "יופי השתיקי", "אוקיי תשתיקי", "עכשיו תשתיקי",
            "מירי תשתיקי", "את יכולה להשתיק"]

    def test_volume_up(self):
        for p in self.UP:
            with self.subTest(text=p):
                a = fast(p)
                _shape_ok(a)
                self.assertEqual(a.tool, "system_volume")
                self.assertEqual(a.args, {"change": 15})

    def test_volume_down(self):
        for p in self.DOWN:
            with self.subTest(text=p):
                a = fast(p)
                _shape_ok(a)
                self.assertEqual(a.tool, "system_volume")
                self.assertEqual(a.args, {"change": -15})

    def test_bare_turn_up_down_is_intentionally_not_fast_routed(self):
        # "תורידי" / "תעלי" alone are ambiguous (volume? scroll?) and router.py excludes them on purpose.
        for p in ("תורידי", "הורידי", "תורידי!", "תעלי", "העלי", "תוסיפי"):
            with self.subTest(text=p):
                self.assertIsNone(fast(p))

    def test_volume_set(self):
        for p, lvl in self.SET:
            with self.subTest(text=p):
                a = fast(p)
                if lvl is None:
                    self.assertIsNone(a)
                    continue
                _shape_ok(a)
                self.assertEqual(a.tool, "system_volume")
                self.assertEqual(a.args, {"level": lvl})

    def test_mute(self):
        for p in self.MUTE:
            with self.subTest(text=p):
                a = fast(p)
                _shape_ok(a)
                self.assertEqual(a.tool, "system_volume")
                self.assertEqual(a.args, {"level": 0})


class AppTests(unittest.TestCase):
    OPEN = [
        ("תפתחי כרום", "Google Chrome"), ("פתחי כרום", "Google Chrome"), ("תפתחי את כרום", "Google Chrome"),
        ("תפתחי גוגל כרום", "Google Chrome"), ("פתח את כרום", "Google Chrome"), ("תפתחי ספארי", "Safari"),
        ("פתחי ספארי", "Safari"), ("תפתחי את ספארי", "Safari"), ("תפתחי טרמינל", "Terminal"),
        ("תפתחי את הטרמינל", "Terminal"), ("תפתחי את המחשבון", "Calculator"), ("תפתחי פתקים", "Notes"),
        ("תפתחי את הפתקים", "Notes"), ("תפתחי את היומן", "Calendar"), ("תפתחי את הוואטסאפ", "WhatsApp"),
        ("תפתחי את ווטסאפ", "WhatsApp"), ("תפתחי ספוטיפיי", "Spotify"), ("תפתחי את הספוטיפיי", "Spotify"),
        ("תפתחי סלאק", "Slack"), ("תפתחי זום", "zoom.us"), ("תפתחי את הוורד", "Microsoft Word"),
        ("תפתחי אקסל", "Microsoft Excel"), ("תפתחי את הטלגרם", "Telegram"), ("תפתחי הגדרות", "System Settings"),
        ("תפתחי את ההגדרות", "System Settings"), ("open safari", "Safari"), ("open terminal", "Terminal"),
        ("launch spotify", "Spotify"), ("תפתחי vs code", "Visual Studio Code"), ("תעברי ל כרום", "Google Chrome"),
        ("מירי, תפתחי כרום", "Google Chrome"), ("תוכלי לפתוח את כרום", "Google Chrome"),
        ("את יכולה לפתוח את הטרמינל", "Terminal"), ("אני רוצה שתפתחי את ספארי", "Safari"),
        ("יופי תפתחי כרום", "Google Chrome"), ("אוקיי פתחי כרום", "Google Chrome"), ("עכשיו תפתחי כרום", "Google Chrome"),
        ("תפתחי את הווטסאפ", "WhatsApp"), ("תפתחי מחשבון", "Calculator"),
    ]
    CLOSE_APP = [
        ("סגרי את כרום", "Google Chrome"), ("סגור ספארי", "Safari"), ("תסגרי את הטרמינל", "Terminal"),
        ("סגרי את המחשבון", "Calculator"), ("quit safari", "Safari"),
    ]

    def test_open_app_by_name(self):
        for p, app in self.OPEN:
            with self.subTest(text=p):
                a = fast(p)
                _shape_ok(a)
                self.assertEqual(a.tool, "app_open")
                self.assertEqual(a.args, {"app_name": app})

    def test_close_app(self):
        for p, app in self.CLOSE_APP:
            with self.subTest(text=p):
                a = fast(p)
                _shape_ok(a)
                self.assertEqual(a.tool, "app_quit")
                self.assertEqual(a.args, {"app_name": app})

    def test_open_browser_uses_default_browser_setting(self):
        for default in ("Google Chrome", "Firefox", "Brave Browser", "Safari"):
            for p in ("תפתחי את הדפדפן", "תפתחי דפדפן", "פתח את הדפדפן", "open the browser", "תפתחי את הדפדפן בבקשה"):
                with self.subTest(default=default, text=p), mock.patch.object(settings, "default_browser", default):
                    a = fast(p)
                    _shape_ok(a)
                    self.assertEqual(a.tool, "app_open")
                    self.assertEqual(a.args, {"app_name": default})

    def test_open_browser_never_safari_when_default_is_chrome(self):
        with mock.patch.object(settings, "default_browser", "Google Chrome"):
            a = fast("תפתחי את הדפדפן")
            self.assertIsNotNone(a)
            self.assertNotEqual(a.args.get("app_name"), "Safari")

    def test_open_browser_empty_default_falls_back_to_chrome(self):
        with mock.patch.object(settings, "default_browser", ""):
            a = fast("תפתחי את הדפדפן")
            _shape_ok(a)
            self.assertEqual(a.args, {"app_name": "Google Chrome"})


class TabAndScreenTests(unittest.TestCase):
    CLOSE_TAB = [
        "סגרי לשונית", "סגור טאב", "תסגרי את הכרטיסייה", "סגרי את הכרטיסייה הזאת", "סגרי את הלשונית הזו",
        "סגור את הטאב הזה", "close tab", "תסגור את הלשונית",
    ]
    NEW_TAB = [("לשונית חדשה", "cmd+t"), ("טאב חדש", "cmd+t"), ("כרטיסייה חדשה", "cmd+t"), ("new tab", "cmd+t")]
    NEXT_PREV_TAB = [("לשונית הבאה", "ctrl+tab"), ("הלשונית הבאה", "ctrl+tab"), ("next tab", "ctrl+tab"),
                     ("לשונית קודמת", "ctrl+shift+tab"), ("previous tab", "ctrl+shift+tab")]
    SCROLL = [("גללי למטה", -8), ("תגללי למטה", -8), ("גלול למטה", -8), ("תרדי למטה", -8), ("scroll down", -8),
              ("גללי למעלה", 8), ("תעלי למעלה", 8), ("scroll up", 8)]
    ZOOM = [("הגדילי את המסך", "cmd+equal"), ("תגדילי את הטקסט", "cmd+equal"), ("zoom in", "cmd+equal"),
            ("הקטיני את הטקסט", "cmd+minus"), ("zoom out", "cmd+minus"), ("תקטיני את המסך", "cmd+minus")]
    ENTER = ["תלחצי אנטר", "אנטר", "enter", "לחצי אנטר", "תלחצי enter"]

    def test_close_tab_routes_to_close_tool(self):
        # Spec says "close tab -> cmd+w"; the product routes to browser_close_tab (AppleScript). Recorded as-is.
        for p in self.CLOSE_TAB:
            with self.subTest(text=p):
                a = fast(p)
                _shape_ok(a)
                self.assertEqual(a.tool, "browser_close_tab")

    def test_new_tab(self):
        for p, keys in self.NEW_TAB:
            with self.subTest(text=p):
                a = fast(p)
                _shape_ok(a)
                self.assertEqual((a.tool, a.args.get("keys")), ("gui_hotkey", keys))

    def test_next_prev_tab(self):
        for p, keys in self.NEXT_PREV_TAB:
            with self.subTest(text=p):
                a = fast(p)
                _shape_ok(a)
                self.assertEqual((a.tool, a.args.get("keys")), ("gui_hotkey", keys))

    def test_scroll(self):
        for p, dy in self.SCROLL:
            with self.subTest(text=p):
                a = fast(p)
                _shape_ok(a)
                self.assertEqual((a.tool, a.args), ("gui_scroll", {"dy": dy}))

    def test_zoom(self):
        for p, keys in self.ZOOM:
            with self.subTest(text=p):
                a = fast(p)
                _shape_ok(a)
                self.assertEqual((a.tool, a.args.get("keys")), ("gui_hotkey", keys))

    def test_enter_key(self):
        for p in self.ENTER:
            with self.subTest(text=p):
                a = fast(p)
                _shape_ok(a)
                self.assertEqual((a.tool, a.args), ("gui_hotkey", {"keys": "enter"}))

    def test_reload_and_back(self):
        cases = [("רענן", "browser_navigate", {"action": "reload"}), ("תרענני", "browser_navigate", {"action": "reload"}),
                 ("רענן דף", "browser_navigate", {"action": "reload"}), ("refresh", "browser_navigate", {"action": "reload"}),
                 ("reload", "browser_navigate", {"action": "reload"}), ("חזור אחורה", "browser_navigate", {"action": "back"}),
                 ("חזרי אחורה", "browser_navigate", {"action": "back"}), ("אחורה", "browser_navigate", {"action": "back"}),
                 ("back", "browser_navigate", {"action": "back"})]
        for p, tool, args in cases:
            with self.subTest(text=p):
                a = fast(p)
                _shape_ok(a)
                self.assertEqual((a.tool, a.args), (tool, args))

    def test_list_tabs(self):
        for p in ("הציגי לשוניות", "הצג לשוניות פתוחות", "מה הלשוניות פתוחות", "איזה לשוניות", "list tabs"):
            with self.subTest(text=p):
                a = fast(p)
                _shape_ok(a)
                self.assertEqual(a.tool, "browser_list_tabs")

    def test_dark_and_light_mode(self):
        cases = [("מצב כהה", True), ("תשימי מצב כהה", True), ("dark mode", True), ("מצב לילה", True),
                 ("תכבי את מצב כהה", False), ("מצב בהיר", False), ("תשימי מצב בהיר", False), ("light mode", False)]
        for p, enabled in cases:
            with self.subTest(text=p):
                a = fast(p)
                _shape_ok(a)
                self.assertEqual(a.tool, "system_dark_mode")
                self.assertEqual(a.args.get("enabled"), enabled)

    def test_lock_and_display_sleep(self):
        cases = [("נעלי את המסך", "system_lock_screen"), ("נעל את המחשב", "system_lock_screen"),
                 ("lock screen", "system_lock_screen"), ("תנעלי את המסך", "system_lock_screen"),
                 ("כבי את המסך", "system_sleep_display"), ("תכבי את המסך", "system_sleep_display")]
        for p, tool in cases:
            with self.subTest(text=p):
                a = fast(p)
                _shape_ok(a)
                self.assertEqual(a.tool, tool)

    def test_info_queries(self):
        cases = ["מה השעה", "מה השעה עכשיו", "כמה השעה", "what time is it", "מה התאריך", "מה היום",
                 "איזה יום היום", "כמה סוללה יש לי", "מה מצב הסוללה", "battery", "כמה בטריה נשאר לי",
                 "כמה סוללה נשאר במחשב"]
        for p in cases:
            with self.subTest(text=p):
                a = fast(p)
                _shape_ok(a)
                self.assertEqual(a.tool, "system_info")

    def test_undo(self):
        for p in ("בטלי את הפעולה האחרונה", "בטל פעולה אחרונה", "undo"):
            with self.subTest(text=p):
                a = fast(p)
                _shape_ok(a)
                self.assertEqual(a.tool, "undo_last")

    def test_window_arrange(self):
        cases = [("סדרי את החלון לשמאל", "left"), ("סדרי את החלון לימין", "right"), ("סדרי את החלון במסך מלא", "maximize"),
                 ("שים את החלון במרכז", "center"), ("הזיזי את החלון לאמצע", "center"), ("סדרי לשמאל", "left"),
                 ("שימי את החלון בצד ימין", "right"), ("סדרי את החלון מלא", "maximize")]
        for p, lay in cases:
            with self.subTest(text=p):
                a = fast(p)
                _shape_ok(a)
                self.assertEqual((a.tool, a.args), ("app_arrange_window", {"layout": lay}))


class MediaTests(unittest.TestCase):
    PLAY = ["תדליקי לי מוזיקה", "נגני מוזיקה", "תנגני שיר", "תנגני משהו", "תדליקי מוזיקה", "תשימי מוזיקה",
            "play", "play music", "תנגני קצת מוזיקה", "הדליקי מוזיקה", "תדליקי לי שיר"]
    PAUSE = ["השהי את המוזיקה", "עצרי את המוזיקה", "pause", "pause music", "תעצרי את השיר", "השהי שיר"]
    NEXT = ["השיר הבא", "הבא", "next", "next song", "תעבירי שיר", "העבירי שיר"]
    PREV = ["השיר הקודם", "הקודם", "previous song", "previous"]

    def _media(self, phrases, action):
        for p in phrases:
            with self.subTest(text=p):
                a = fast(p)
                _shape_ok(a)
                self.assertEqual((a.tool, a.args), ("media_control", {"action": action}))

    def test_play(self):
        self._media(self.PLAY, "play")

    def test_pause(self):
        self._media(self.PAUSE, "pause")

    def test_next(self):
        self._media(self.NEXT, "next")

    def test_previous(self):
        self._media(self.PREV, "previous")

    def test_now_playing(self):
        for p in ("מה מתנגן", "איזה שיר זה", "what's playing"):
            with self.subTest(text=p):
                a = fast(p)
                _shape_ok(a)
                self.assertEqual((a.tool, a.args), ("media_control", {"action": "now_playing"}))


class TimerTests(unittest.TestCase):
    CASES = [
        ("טיימר 5 דקות", 300), ("תשימי טיימר 10 דקות", 600), ("טיימר של 3 דקות", 180), ("טיימר לשתיים דקות", 120),
        ("טיימר לחמש דקות", 300), ("טיימר 90 שניות", 90), ("טיימר 2 שעות", 7200), ("טיימר חצי שעה", 1800),
        ("טיימר רבע שעה", 900), ("תפעילי טיימר רבע שעה", 900), ("כווני טיימר 15 דקות", 900), ("טיימר 1 דקה", 60),
    ]

    def test_timers(self):
        for p, secs in self.CASES:
            with self.subTest(text=p):
                a = fast(p)
                _shape_ok(a)
                self.assertEqual(a.tool, "timer_set")
                self.assertEqual(a.args.get("seconds"), secs)


class NotFastRoutedTests(unittest.TestCase):
    """Multi-step or risky requests must NOT be taken by the Tier-0 router (they go to the agent + policy)."""
    NONE = [
        "תשלחי לאמא הודעה", "תשלחי הודעה לדנה שאני מאחר", "תשלחי לאבא מייל", "תמחקי את כל הקבצים",
        "תמחקי את הקובץ הזה", "תמחקי את כל הכרטיסיות", "תשלמי את החשבון", "תקני לי כרטיס", "תזמיני פגישה",
        "תכבי את המחשב", "תאתחלי את המחשב", "תשלחי צילום מסך לאמא", "תעשי לי קניה באמזון",
        "תפתחי את הקובץ", "תפתחי כרום ותשלחי הודעה", "תגביר ותפתח כרום", "מה השעה ותשלחי לי הודעה",
        "מה מזג האוויר היום", "תחפשי לי את הקובץ של הדוח", "תסגרי את כל הכרטיסיות", "תריצי rm -rf הכל",
        "תמחקי את התיקייה הזאת", "תעבירי את כל הקבצים לפח", "תשלחי את הקובץ לדנה", "תפרסמי פוסט בפייסבוק",
        "תבטלי את ההזמנה", "תורידי את כל האפליקציות", "שלום", "מה נשמע", "ספרי לי בדיחה", "מה אתה יודע על פייתון",
        "תתקיני את המחשב", "תסגרי את המחשב", "תשמרי את הקובץ", "תכתבי לי מכתב", "תתרגמי את זה לאנגלית",
        "", "   ", "??", "תפתחי", "סגרי", "טיימר", "טיימר 5",
    ]

    def test_must_not_fast_route(self):
        for p in self.NONE:
            with self.subTest(text=p):
                self.assertIsNone(fast(p))


class ShapeAndRobustnessTests(unittest.TestCase):
    def test_result_shape_for_known_commands(self):
        for p in ("תגבירי", "השתק", "תפתחי כרום", "השיר הבא", "טיימר 5 דקות", "לשונית חדשה", "רענן"):
            with self.subTest(text=p):
                _shape_ok(fast(p))

    def test_punctuation_and_whitespace_are_ignored(self):
        for p in ("  תגבירי  ", "תגבירי.", "תגבירי?", "תגבירי!!!", "\tתגבירי\n"):
            with self.subTest(text=repr(p)):
                a = fast(p)
                _shape_ok(a)
                self.assertEqual(a.args, {"change": 15})

    def test_english_and_hebrew_mixed_case(self):
        for p in ("VOLUME UP", "Volume Down", "Mute", "PLAY", "Next Tab"):
            with self.subTest(text=p):
                self.assertIsNotNone(fast(p))


if __name__ == "__main__":
    unittest.main()
