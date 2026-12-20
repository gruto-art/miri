"""core/harness.py (list_harnesses, resolve, agent_command, quota_or_login) and core/recorder.py (password redaction,
key names, step text, privacy scrub). Every subprocess / file lookup is mocked; no CLI is started, no input is tapped."""

from __future__ import annotations

import json
import unittest
from unittest import mock

import _env  # noqa: F401
from config import settings
from core import harness as H
from core import privacy
from core import recorder as RC

NO_MODELS = {
    "_asked_models": lambda hid, static, background=True: list(static),
    "_codex_models": lambda: [],
    "_grok_models": lambda: [{"id": "grok-test", "name": "Grok test", "efforts": ["low"], "vision": True}],
    "_codex_default": lambda: "codex-test",
    "_read_json": lambda path: {},
    "signed_in": lambda hid: False,
}


def patched(**overrides):
    kw = dict(NO_MODELS)
    kw.update(overrides)
    return mock.patch.multiple(H, **kw)


class ListHarnessTests(unittest.TestCase):
    def test_no_cli_installed(self):
        with patched(find_tool=lambda cmd: ""):
            rows = H.list_harnesses()
        self.assertEqual([r["id"] for r in rows], list(H.ORDER))
        for r in rows:
            with self.subTest(harness=r["id"]):
                self.assertFalse(r["installed"])
                self.assertFalse(r["signed_in"])
                self.assertIsInstance(r["models"], list)
                self.assertIsInstance(r["name"], str)
                self.assertIn("sign_in_hint", r)
                self.assertIn("default_effort", r)

    def test_row_keys_shape(self):
        want = {"id", "name", "installed", "signed_in", "models", "default_model", "default_effort", "sign_in_hint", "live"}
        with patched(find_tool=lambda cmd: ""):
            for r in H.list_harnesses():
                with self.subTest(harness=r["id"]):
                    self.assertEqual(set(r), want)

    def test_claude_installed_and_signed_in(self):
        with patched(find_tool=lambda cmd: "/fake/bin/" + cmd, signed_in=lambda hid: True):
            rows = {r["id"]: r for r in H.list_harnesses()}
        self.assertTrue(rows["claude"]["installed"])
        self.assertTrue(rows["claude"]["signed_in"])
        self.assertTrue(rows["claude"]["live"])
        self.assertIn("sonnet", [m["id"] for m in rows["claude"]["models"]])

    def test_claude_model_list_has_efforts(self):
        with patched(find_tool=lambda cmd: ""):
            rows = {r["id"]: r for r in H.list_harnesses()}
        for m in rows["claude"]["models"]:
            with self.subTest(model=m["id"]):
                self.assertTrue(m["efforts"])

    def test_unknown_harness_has_no_models(self):
        self.assertEqual(H.models("does-not-exist"), [])
        self.assertFalse(H.installed("does-not-exist"))


class ResolveTests(unittest.TestCase):
    def setUp(self):
        self._snap = (dict(settings.harness_models), dict(settings.harness_efforts), settings.harness)

    def tearDown(self):
        settings.harness_models, settings.harness_efforts, settings.harness = self._snap[0], self._snap[1], self._snap[2]

    def test_unknown_harness_falls_back_to_claude(self):
        with patched():
            h, model, effort = H.resolve("bogus")
        self.assertEqual(h, "claude")
        self.assertTrue(model)

    def test_default_harness_comes_from_settings(self):
        settings.harness = "claude"
        with patched():
            self.assertEqual(H.resolve()[0], "claude")

    def test_model_and_effort_from_settings(self):
        settings.harness_models = {"claude": "opus"}
        settings.harness_efforts = {"claude": "high"}
        with patched():
            self.assertEqual(H.resolve("claude"), ("claude", "opus", "high"))

    def test_unsupported_effort_falls_back_to_default(self):
        settings.harness_models = {"claude": "opus"}
        settings.harness_efforts = {"claude": "turbo-ultra"}
        with patched():
            h, model, effort = H.resolve("claude")
        self.assertEqual(model, "opus")
        self.assertIn(effort, H.CLAUDE_EFFORTS + [""])
        self.assertNotEqual(effort, "turbo-ultra")

    def test_unknown_model_id_is_passed_through(self):
        settings.harness_models = {"gemini": "xyz-custom-model"}
        settings.harness_efforts = {}
        with patched():
            self.assertEqual(H.resolve("gemini")[1], "xyz-custom-model")

    def test_empty_model_uses_harness_default(self):
        settings.harness_models = {"claude": ""}
        settings.harness_efforts = {}
        with patched():
            model = H.resolve("claude")[1]
        self.assertEqual(model, H.default_model("claude"))

    def test_default_effort_for_claude_is_low(self):
        self.assertEqual(H.default_effort("claude"), "low")


class CommandBuilderTests(unittest.TestCase):
    def test_claude_safe_mode(self):
        with patched(find_tool=lambda cmd: "/fake/claude"):
            cmd = H.agent_command("claude", "opus", "high", "list files", False)
        self.assertEqual(cmd[0], "/fake/claude")
        self.assertIn("-p", cmd)
        self.assertIn("list files", cmd)
        self.assertEqual(cmd[cmd.index("--permission-mode") + 1], "default")
        self.assertIn("--disallowedTools", cmd)
        self.assertEqual(cmd[cmd.index("--model") + 1], "opus")

    def test_claude_full_access_bypasses_permissions(self):
        with patched(find_tool=lambda cmd: "/fake/claude"):
            cmd = H.agent_command("claude", "opus", "high", "do it", True)
        self.assertEqual(cmd[cmd.index("--permission-mode") + 1], "bypassPermissions")
        self.assertNotIn("--disallowedTools", cmd)

    def test_claude_prompt_is_one_argument(self):
        with patched(find_tool=lambda cmd: "/fake/claude"):
            cmd = H.agent_command("claude", "", "", "a b c", False)
        self.assertEqual(cmd.count("a b c"), 1)
        self.assertNotIn("--model", cmd)

    def test_codex_modes(self):
        with patched(find_tool=lambda cmd: "/fake/codex"):
            safe = H.agent_command("codex", "", "", "p", False)
            full = H.agent_command("codex", "", "", "p", True)
        self.assertIn("--sandbox", safe)
        self.assertIn("read-only", safe)
        self.assertIn("--dangerously-bypass-approvals-and-sandbox", full)
        self.assertEqual(full[-1], "p")

    def test_command_is_list_of_strings(self):
        with patched(find_tool=lambda cmd: "/fake/claude"):
            cmd = H.agent_command("claude", "sonnet", "low", "x", False)
        self.assertIsInstance(cmd, list)
        for part in cmd:
            with self.subTest(part=part):
                self.assertIsInstance(part, str)


class QuotaTests(unittest.TestCase):
    def test_quota_or_login_detection(self):
        cases = [("Rate limit exceeded", True), ("quota reached", True), ("please log in", True),
                 ("You are not logged in", True), ("unauthorized", True), ("billing issue", True),
                 ("syntax error on line 3", False), ("", False), (None, False)]
        for text, want in cases:
            with self.subTest(error=text):
                self.assertEqual(H.quota_or_login(text), want)


class RecorderPasswordTests(unittest.TestCase):
    def test_typed_password_is_never_stored(self):
        sb = RC.StepBuilder(clock=lambda: 0.0)
        for ch, code in (("s", 1), ("e", 14), ("c", 8), ("r", 15), ("e", 14), ("t", 17)):
            sb.key(code, 0, ch, app="Safari", secure=True)
        steps = sb.finish()
        self.assertEqual(len(steps), 1)
        self.assertEqual(steps[0]["text"], RC.PASSWORD_MARK)
        self.assertTrue(steps[0]["secure"])
        for ch in "secret":
            with self.subTest(letter=ch):
                self.assertNotIn(ch, steps[0]["text"])

    def test_normal_typing_is_kept(self):
        sb = RC.StepBuilder(clock=lambda: 0.0)
        sb.key(4, 0, "h", app="Notes")
        sb.key(34, 0, "i", app="Notes")
        steps = sb.finish()
        self.assertEqual(steps[0]["text"], "hi")
        self.assertNotIn("secure", steps[0])

    def test_switching_from_secure_to_plain_splits_steps(self):
        sb = RC.StepBuilder(clock=lambda: 0.0)
        sb.key(0, 0, "a", app="Safari", secure=True)
        sb.key(4, 0, "h", app="Safari", secure=False)
        steps = sb.finish()
        self.assertEqual(len(steps), 2)
        self.assertEqual(steps[0]["text"], RC.PASSWORD_MARK)
        self.assertEqual(steps[1]["text"], "h")

    def test_secure_mouse_down_is_marked_password_field(self):
        sb = RC.StepBuilder(clock=lambda: 0.0)
        step = sb.mouse_down(10, 20, app="Safari", role="AXTextField", secure=True)
        self.assertEqual(step["role"], "password field")
        self.assertTrue(step["secure"])

    def test_describe_secure_step_hides_content(self):
        line = RC.describe_step({"n": 1, "t": 2.0, "kind": "type", "text": RC.PASSWORD_MARK, "secure": True, "app": "Safari"})
        self.assertIn("לא נשמר", line)
        self.assertNotIn("hunter2", line)

    def test_mechanical_instructions_never_ask_to_type_secret(self):
        steps = [{"kind": "type", "text": RC.PASSWORD_MARK, "secure": True, "n": 1, "app": "Safari"}]
        text = RC.mechanical_instructions(steps)
        self.assertIn("לבקש ממנו", text)
        self.assertNotIn('להקליד "', text)

    def test_mechanical_instructions_plain_type(self):
        text = RC.mechanical_instructions([{"kind": "type", "text": "hi", "n": 1, "app": "Notes"}])
        self.assertIn('להקליד "hi"', text)


class RecorderKeyNameTests(unittest.TestCase):
    CASES = [
        (36, RC.CMD, "", "cmd+return"),
        (8, RC.CMD, "c", "cmd+c"),
        (0, RC.SHIFT, "A", "shift+a"),
        (48, RC.CTRL, "", "ctrl+tab"),
        (48, RC.CTRL | RC.SHIFT, "", "ctrl+shift+tab"),
        (53, 0, "", "escape"),
        (51, 0, "", "delete"),
        (126, RC.CMD, "", "cmd+up"),
        (49, 0, " ", "space"),
    ]

    def test_key_combo_names(self):
        for code, flags, text, want in self.CASES:
            with self.subTest(code=code, flags=flags, want=want):
                self.assertEqual(RC.key_combo(code, flags, text), want)

    def test_key_combo_unnamed_key_is_empty(self):
        self.assertEqual(RC.key_combo(200, 0, ""), "")


class PrivacyScrubTests(unittest.TestCase):
    def test_card_number_masked(self):
        out = privacy.scrub("הכרטיס 4111111111111111 שלי")
        self.assertNotIn("4111111111111111", out)
        self.assertIn(privacy.MASK, out)

    def test_non_luhn_number_kept(self):
        self.assertIn("4111111111111112", privacy.scrub("מספר 4111111111111112"))

    def test_plain_text_unchanged(self):
        self.assertEqual(privacy.scrub("שלום עולם"), "שלום עולם")

    def test_empty_text(self):
        self.assertEqual(privacy.scrub(""), "")

    def test_password_screen_detection(self):
        self.assertTrue(privacy.screenshot_blocked("1Password", []))
        self.assertTrue(privacy.screenshot_blocked("Safari", [{"role": "AXSecureTextField", "label": ""}]))
        self.assertFalse(privacy.screenshot_blocked("Notes", [{"role": "AXStaticText", "label": "hello"}]))


if __name__ == "__main__":
    unittest.main()
