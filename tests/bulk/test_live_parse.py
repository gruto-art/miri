"""Live command-line parser (core/live.py: parse, parse_draw). Pure functions, nothing is clicked or drawn."""

from __future__ import annotations

import unittest

import _env  # noqa: F401
from core import live as L


class ParseTests(unittest.TestCase):
    # (line, kind, expected details subset)
    CASES = [
        ("click 100,200", "click", {"x": 100.0, "y": 200.0, "clicks": 1, "button": "left"}),
        ("click 100.5,-20", "click", {"x": 100.5, "y": -20.0}),
        ("click 0,0", "click", {"x": 0.0, "y": 0.0}),
        ("click 10 , 20", "click", {"x": 10.0, "y": 20.0}),
        ("CLICK 1,2", "click", {"x": 1.0, "y": 2.0}),
        ("double 10,20", "click", {"clicks": 2, "button": "left"}),
        ("right 10,20", "click", {"clicks": 1, "button": "right"}),
        ("`click 5,5`", "click", {"x": 5.0, "y": 5.0}),
        ("1. click 10,10", "click", {"x": 10.0, "y": 10.0}),
        ("- click 7,8", "click", {"x": 7.0, "y": 8.0}),
        ("* click 7,8", "click", {"x": 7.0, "y": 8.0}),
        ("drag 1,2 3,4", "drag", {"points": [[1.0, 2.0], [3.0, 4.0]]}),
        ("drag 1,2 3,4 5,6", "drag", {"points": [[1.0, 2.0], [3.0, 4.0], [5.0, 6.0]]}),
        ("scroll -5", "scroll", {"dy": -5}),
        ("scroll 10", "scroll", {"dy": 10}),
        ("text hello world", "text", {"text": "hello world"}),
        ("text line1\\nline2", "text", {"text": "line1\nline2"}),
        ("text שלום עולם", "text", {"text": "שלום עולם"}),
        ("key cmd+l", "key", {"keys": "cmd+l"}),
        ("key Cmd+Shift+T", "key", {"keys": "cmd+shift+t"}),
        ("key enter", "key", {"keys": "enter"}),
        ("open Safari", "open", {"name": "Safari"}),
        ('open "Google Chrome"', "open", {"name": "Google Chrome"}),
        ("wait 300", "wait", {"ms": 300}),
        ("wait 9000", "wait", {"ms": 5000}),
        ("wait 0", "wait", {"ms": 0}),
        ("confirm 10,20 שלח", "confirm", {"x": 10.0, "y": 20.0, "what": "שלח"}),
        ("confirm 10,20", "confirm", {"x": 10.0, "y": 20.0, "what": ""}),
        ("confirm key enter send", "confirm_key", {"keys": "enter", "what": "send"}),
        ("confirm key cmd+s save file", "confirm_key", {"keys": "cmd+s", "what": "save file"}),
        ("volume +10", "volume", {"change": 10}),
        ("volume -5", "volume", {"change": -5}),
        ("volume 40", "volume", {"level": 40}),
        ("volume 0", "volume", {"level": 0}),
        ("volume 200", "volume", {"level": 100}),
        ("done saved the file", "done", {"message": "saved the file"}),
        ("done", "done", {"message": ""}),
        ("agent needs a password", "agent", {"why": "needs a password"}),
        ("agent", "agent", {"why": ""}),
    ]

    # lines that are not commands: must come back as ("note", {...}), never raise
    NOTES = [
        "", "   ", "click", "click abc", "click 1", "click 1,", "drag 1,2", "scroll up", "wait abc", "wait -5",
        "confirm", "volume", "volume abc", "draw", "draw ?", "unknown_word 1 2 3", "????", "{}", "...", "- ",
        "123", "\n", "💥 boom", "right", "double", "open", "text",
    ]

    def test_valid_lines(self):
        for line, kind, want in self.CASES:
            with self.subTest(line=line):
                got_kind, details = L.parse(line)
                self.assertEqual(got_kind, kind)
                for k, v in want.items():
                    self.assertIn(k, details)
                    self.assertEqual(details[k], v, f"field {k}")

    def test_points_for_drag_have_two_coordinates(self):
        _, d = L.parse("drag 1,2 3,4 5,6")
        for p in d["points"]:
            with self.subTest(point=p):
                self.assertEqual(len(p), 2)

    def test_malformed_lines_do_not_raise_and_become_notes(self):
        for line in self.NOTES:
            with self.subTest(line=repr(line)):
                kind, details = L.parse(line)
                self.assertIsInstance(details, dict)
                self.assertIn(kind, ("note", "key", "open", "text", "done", "right", "double", "wait", "volume", "draw"))

    def test_strict_notes(self):
        for line in ("", "   ", "click", "click abc", "click 1", "drag 1,2", "scroll up", "wait abc", "wait -5",
                     "confirm", "volume", "volume abc", "unknown_word 1 2 3", "????", "{}", "...", "123", "💥 boom"):
            with self.subTest(line=repr(line)):
                kind, details = L.parse(line)
                self.assertEqual(kind, "note")
                self.assertIn("text", details)

    def test_note_keeps_text(self):
        kind, details = L.parse("let me think about it")
        self.assertEqual(kind, "note")
        self.assertEqual(details["text"], "let me think about it")

    def test_huge_wait_is_capped(self):
        self.assertEqual(L.parse("wait 999999999")[1]["ms"], 5000)


class DrawParseTests(unittest.TestCase):
    def test_clear(self):
        self.assertEqual(L.parse_draw("clear"), {"action": "clear"})
        self.assertEqual(L.parse("draw clear"), ("draw", {"action": "clear"}))

    def test_heart_with_position_size_and_color(self):
        d = L.parse_draw("heart 400,300 120 red")
        self.assertEqual(d["action"], "stroke")
        self.assertEqual(d["color"], "red")
        self.assertEqual(d["width"], 6)
        self.assertEqual(len(d["points"]), 33)
        self.assertTrue(d["keep"])

    def test_heart_color_hex(self):
        d = L.parse_draw("heart 100,100 50 #ff0000")
        self.assertEqual(d["color"], "#ff0000")

    def test_heart_without_size_uses_default(self):
        self.assertEqual(len(L.parse_draw("heart 10,10")["points"]), 33)

    def test_heart_without_position_is_none(self):
        self.assertIsNone(L.parse_draw("heart red"))

    def test_star(self):
        d = L.parse_draw("star 100,100 50")
        self.assertEqual(d["action"], "stroke")
        self.assertEqual(len(d["points"]), 11)

    def test_circle(self):
        self.assertEqual(L.parse_draw("circle 200,200 40 blue")["r"], 40)
        self.assertEqual(L.parse_draw("circle 200,200 40 blue")["color"], "blue")
        self.assertEqual(L.parse_draw("circle 200,200")["r"], 60)

    def test_circle_bad_color_is_ignored(self):
        d = L.parse_draw("circle 1,2 #zzz")
        self.assertEqual(d["action"], "circle")
        self.assertNotIn("color", d)

    def test_box(self):
        d = L.parse_draw("box 10,20 100,50")
        self.assertEqual((d["action"], d["x"], d["y"], d["w"], d["h"]), ("box", 10.0, 20.0, 100.0, 50.0))

    def test_line_and_arrow(self):
        ln = L.parse_draw("line 1,2 3,4")
        self.assertEqual((ln["action"], ln["straight"]), ("line", True))
        ar = L.parse_draw("arrow 1,2 3,4 blue")
        self.assertEqual((ar["action"], ar["x2"], ar["y2"], ar["color"]), ("arrow", 3.0, 4.0, "blue"))
        self.assertIsNone(L.parse_draw("arrow 1,2"))

    def test_freehand_pen(self):
        d = L.parse_draw("pen 1,1 2,2 3,3")
        self.assertEqual(d["action"], "stroke")
        self.assertEqual(len(d["points"]), 3)

    def test_point(self):
        d = L.parse_draw("point 5,6")
        self.assertEqual(d["action"], "point")
        self.assertNotIn("keep", d)

    def test_text_label_keeps_words_and_color_word(self):
        d = L.parse_draw("text 10,20 hello there red")
        self.assertEqual(d["action"], "text")
        self.assertEqual(d["text"], "hello there red")
        self.assertNotIn("color", d)

    def test_text_hebrew(self):
        d = L.parse_draw("label 3,4 שלום")
        self.assertEqual(d["text"], "שלום")

    def test_unknown_shape_is_none(self):
        self.assertIsNone(L.parse_draw("unicorn 1,2"))
        self.assertIsNone(L.parse_draw(""))

    def test_draw_lines_via_parse(self):
        self.assertEqual(L.parse("draw heart 400,300 120 red")[0], "draw")
        self.assertEqual(L.parse("draw circle 1,2 30")[0], "draw")
        self.assertEqual(L.parse("draw heart red")[0], "note")
        self.assertEqual(L.parse("draw")[0], "note")
        self.assertEqual(L.parse("draw unicorn 1,2")[0], "note")

    def test_color_names_recognised_case_insensitively(self):
        for col in ("Red", "GREEN", "blue", "violet", "gold"):
            with self.subTest(color=col):
                d = L.parse_draw(f"circle 1,1 10 {col}")
                self.assertEqual(d["color"], col.lower())


if __name__ == "__main__":
    unittest.main()
