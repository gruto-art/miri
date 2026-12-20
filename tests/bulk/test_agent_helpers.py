"""Agent helpers (core/agent.py): AGAIN_RE, PRAISE_RE, _fragment, _try_repeat.

MiriAgent is built with object.__new__ so its constructor (memory, voice, live prewarm, atlas) never runs.
"""

from __future__ import annotations

import time
import unittest

import _env  # noqa: F401
from core import agent as A
from core.agent import AGAIN_RE, PRAISE_RE, MiriAgent


def bare_agent() -> MiriAgent:
    ag = object.__new__(MiriAgent)
    ag.conversation = []
    ag._last_finish_t = 0.0
    ag._last_repeatable = None
    return ag


class AgainRegexTests(unittest.TestCase):
    YES = [
        "עוד פעם", "שוב", "עוד", "עוד קצת", "קצת יותר", "עוד טיפה", "פעם נוספת", "עוד אחד", "עוד אחת",
        "again", "once more", "more", "a little more", "a bit more", "מירי, שוב", "יופי עוד פעם",
        "היי מירי עוד קצת", "שוב, תוסיפי", "עוד פעם בבקשה", "עוד!", "שוב.",
    ]
    NO = ["לא שוב", "תשלח שוב", "מה שלומך", "עוד משהו אחר", "", "once again please", "שוב ושוב ושוב פעם"]

    def test_positive(self):
        for t in self.YES:
            with self.subTest(text=t):
                self.assertIsNotNone(AGAIN_RE.match(t))

    def test_negative(self):
        for t in self.NO:
            with self.subTest(text=t):
                self.assertIsNone(AGAIN_RE.match(t))

    def test_group_captures_the_repeat_word(self):
        self.assertEqual(AGAIN_RE.match("עוד קצת").group(1), "עוד קצת")
        self.assertEqual(AGAIN_RE.match("שוב").group(1), "שוב")
        self.assertEqual(AGAIN_RE.match("a little more").group(1).lower(), "a little more")


class PraiseRegexTests(unittest.TestCase):
    YES = ["מדהים", "יופי", "מעולה", "תודה", "אחלה", "סבבה", "וואו", "נהדר", "אוקיי", "אוקי", "טוב", "מושלם",
           "יפה", "כל הכבוד", "thanks", "cool", "great", "ok"]
    NO = ["תודה רבה", "לא יפה לגמרי", "שלום", "okay", "yes", "מדהים מאוד מאוד", "תגבירי"]

    def test_fullmatch_positive(self):
        for t in self.YES:
            with self.subTest(text=t):
                self.assertIsNotNone(PRAISE_RE.fullmatch(t))

    def test_fullmatch_negative(self):
        for t in self.NO:
            with self.subTest(text=t):
                self.assertIsNone(PRAISE_RE.fullmatch(t))


class FragmentTests(unittest.TestCase):
    def test_single_word_is_fragment_without_history(self):
        ag = bare_agent()
        for w in ("שלום", "דנה", "כן", "hello", "  ok  ", "תגבירי"):
            with self.subTest(word=w):
                self.assertTrue(ag._fragment(w))

    def test_multi_word_is_not_fragment(self):
        ag = bare_agent()
        for t in ("שלום לך", "תגבירי את הווליום", "two words", "a b c"):
            with self.subTest(text=t):
                self.assertFalse(ag._fragment(t))

    def test_empty_or_punctuation_is_not_fragment(self):
        ag = bare_agent()
        for t in ("", "!!!", "...", "   "):
            with self.subTest(text=repr(t)):
                self.assertFalse(ag._fragment(t))

    def test_single_word_is_answer_when_last_message_asked_a_question(self):
        ag = bare_agent()
        ag.conversation = [{"role": "assistant", "content": "מה השם שלך?"}]
        ag._last_finish_t = time.time()
        for w in ("דנה", "יוסי", "כן"):
            with self.subTest(word=w):
                self.assertFalse(ag._fragment(w))

    def test_question_answer_window_expires_after_120s(self):
        ag = bare_agent()
        ag.conversation = [{"role": "assistant", "content": "מה השם שלך?"}]
        ag._last_finish_t = time.time() - 300
        self.assertTrue(ag._fragment("דנה"))

    def test_question_with_trailing_space_still_counts(self):
        ag = bare_agent()
        ag.conversation = [{"role": "assistant", "content": "נמשיך?   "}]
        ag._last_finish_t = time.time()
        self.assertFalse(ag._fragment("כן"))

    def test_last_message_without_question_mark_gives_fragment(self):
        ag = bare_agent()
        ag.conversation = [{"role": "assistant", "content": "בוצע."}]
        ag._last_finish_t = time.time()
        self.assertTrue(ag._fragment("דנה"))

    def test_window_boundary_just_inside(self):
        ag = bare_agent()
        ag.conversation = [{"role": "assistant", "content": "מה?"}]
        ag._last_finish_t = time.time() - 100
        self.assertFalse(ag._fragment("כן"))

    def test_multi_word_answer_to_question_is_still_not_fragment(self):
        ag = bare_agent()
        ag.conversation = [{"role": "assistant", "content": "מה?"}]
        ag._last_finish_t = time.time()
        self.assertFalse(ag._fragment("כן בבקשה תמשיכי"))


class RepeatTests(unittest.TestCase):
    def test_repeat_scroll_same_amount(self):
        ag = bare_agent()
        ag._last_repeatable = (time.time(), "gui_scroll", {"dy": -8}, "גלילה למטה")
        a = ag._try_repeat("עוד פעם")
        self.assertIsNotNone(a)
        self.assertEqual((a.tool, a.args), ("gui_scroll", {"dy": -8}))

    def test_repeat_little_more_halves_scroll(self):
        ag = bare_agent()
        ag._last_repeatable = (time.time(), "gui_scroll", {"dy": -8}, "גלילה למטה")
        a = ag._try_repeat("עוד קצת")
        self.assertEqual(a.args, {"dy": -4})

    def test_repeat_little_more_halves_volume(self):
        ag = bare_agent()
        ag._last_repeatable = (time.time(), "system_volume", {"change": 15}, "הגברת הקול")
        a = ag._try_repeat("עוד קצת")
        self.assertEqual(a.args, {"change": 7})

    def test_no_previous_action_returns_none(self):
        self.assertIsNone(bare_agent()._try_repeat("עוד פעם"))

    def test_expired_window_returns_none(self):
        ag = bare_agent()
        ag._last_repeatable = (time.time() - (A.REPEAT_WINDOW_S + 5), "gui_scroll", {"dy": -8}, "x")
        self.assertIsNone(ag._try_repeat("עוד פעם"))

    def test_non_repeat_text_returns_none(self):
        ag = bare_agent()
        ag._last_repeatable = (time.time(), "gui_scroll", {"dy": -8}, "x")
        self.assertIsNone(ag._try_repeat("תגללי למטה"))

    def test_repeatable_predicate(self):
        cases = [
            ("gui_scroll", {"dy": 3}, True), ("system_volume", {"change": 15}, True), ("system_volume", {"level": 30}, False),
            ("media_control", {"action": "next"}, True), ("media_control", {"action": "play"}, False),
            ("browser_navigate", {"action": "back"}, True), ("browser_navigate", {"action": "reload"}, False),
        ]
        for name, args, want in cases:
            with self.subTest(name=name, args=args):
                self.assertEqual(MiriAgent._repeatable(name, args), want)


if __name__ == "__main__":
    unittest.main()
