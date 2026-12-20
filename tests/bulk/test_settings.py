"""Settings validation (core/settings_store.py update/load/save). Writes only to a temp file under tests/bulk."""

from __future__ import annotations

import copy
import json
import unittest
from pathlib import Path

import _env  # noqa: F401
from config import settings
from core import settings_store as S

TMP_DIR = _env.HERE / "_settings_tmp"
TMP_DIR.mkdir(exist_ok=True)


class SettingsTestBase(unittest.TestCase):
    def setUp(self) -> None:
        self._snap = {k: copy.deepcopy(getattr(settings, k)) for k in S.PERSISTED}
        self._orig_file = S.SETTINGS_FILE
        self.path = TMP_DIR / f"{self.id().rsplit('.', 1)[-1]}.json"
        if self.path.exists():
            self.path.unlink()
        S.SETTINGS_FILE = self.path

    def tearDown(self) -> None:
        for k, v in self._snap.items():
            setattr(settings, k, v)
        S.SETTINGS_FILE = self._orig_file
        if self.path.exists():
            self.path.unlink()


class HarnessAndSttTests(SettingsTestBase):
    def test_valid_harness_values_are_accepted(self):
        for h in S.HARNESSES:
            with self.subTest(harness=h):
                settings.harness = "codex" if h != "codex" else "claude"
                changed = S.update({"harness": h})
                self.assertIn("harness", changed)
                self.assertEqual(settings.harness, h)

    def test_invalid_harness_values_are_rejected(self):
        before = settings.harness
        for h in ("gpt", "", None, 5, "Claude", "claude ", ["claude"], "openai"):
            with self.subTest(harness=h):
                changed = S.update({"harness": h})
                self.assertNotIn("harness", changed)
                self.assertEqual(settings.harness, before)

    def test_stt_mode_valid_and_live_stt_follows(self):
        expect = {"local": False, "gemini": True, "off": False}
        for mode, live in expect.items():
            with self.subTest(stt_mode=mode):
                settings.stt_mode = "gemini" if mode != "gemini" else "local"
                changed = S.update({"stt_mode": mode})
                self.assertIn("stt_mode", changed)
                self.assertEqual(settings.stt_mode, mode)
                self.assertEqual(settings.live_stt, live)

    def test_stt_mode_invalid_rejected(self):
        before = settings.stt_mode
        for mode in ("cloud", "LOCAL", None, "", 1):
            with self.subTest(stt_mode=mode):
                S.update({"stt_mode": mode})
                self.assertEqual(settings.stt_mode, before)


class BooleanAndEnumTests(SettingsTestBase):
    BOOLS = ("wake_word_enabled", "auto_listen_replies", "eyes_enabled", "skydive", "live_stt",
             "full_access", "desktop_enabled", "updates_enabled", "onboarded")

    def test_booleans_flip(self):
        for k in self.BOOLS:
            with self.subTest(key=k):
                cur = bool(getattr(settings, k))
                changed = S.update({k: not cur})
                self.assertIn(k, changed)
                self.assertEqual(getattr(settings, k), (not cur))

    def test_non_boolean_values_ignored(self):
        for k in ("wake_word_enabled", "eyes_enabled", "full_access"):
            for v in ("yes", 1, 0, None, "true"):
                with self.subTest(key=k, value=v):
                    before = getattr(settings, k)
                    S.update({k: v})
                    self.assertEqual(getattr(settings, k), before)

    def test_autonomy_values(self):
        for v in ("cautious", "balanced", "autonomous"):
            with self.subTest(autonomy=v):
                settings.autonomy = "balanced" if v != "balanced" else "cautious"
                self.assertIn("autonomy", S.update({"autonomy": v}))
                self.assertEqual(settings.autonomy, v)
        for bad in ("chaos", "CAUTIOUS", None, ""):
            with self.subTest(bad=bad):
                before = settings.autonomy
                S.update({"autonomy": bad})
                self.assertEqual(settings.autonomy, before)

    def test_action_speed_values(self):
        for v in ("deliberate", "balanced", "fast"):
            with self.subTest(speed=v):
                settings.action_speed = "balanced" if v != "balanced" else "fast"
                self.assertIn("action_speed", S.update({"action_speed": v}))
        for bad in ("turbo", "", None):
            with self.subTest(bad=bad):
                before = settings.action_speed
                S.update({"action_speed": bad})
                self.assertEqual(settings.action_speed, before)

    def test_ui_language_values(self):
        for v in ("he", "en", "auto"):
            with self.subTest(lang=v):
                settings.ui_language = "he" if v != "he" else "en"
                self.assertIn("ui_language", S.update({"ui_language": v}))
        for bad in ("fr", "HE", None):
            with self.subTest(bad=bad):
                before = settings.ui_language
                S.update({"ui_language": bad})
                self.assertEqual(settings.ui_language, before)


class ModelAndEffortDictTests(SettingsTestBase):
    def test_harness_models_accepts_known_harness(self):
        changed = S.update({"harness_models": {"claude": "opus"}})
        self.assertIn("harness_models", changed)
        self.assertEqual(settings.harness_models["claude"], "opus")

    def test_harness_models_strips_whitespace(self):
        S.update({"harness_models": {"claude": "  opus  "}})
        self.assertEqual(settings.harness_models["claude"], "opus")

    def test_harness_models_unknown_harness_key_ignored(self):
        S.update({"harness_models": {"foo": "x"}})
        self.assertNotIn("foo", settings.harness_models)

    def test_harness_models_bad_value_types_ignored(self):
        for v in (5, None, ["opus"]):
            with self.subTest(value=v):
                before = dict(settings.harness_models)
                S.update({"harness_models": {"claude": v}})
                self.assertEqual(settings.harness_models, before)

    def test_harness_models_value_length_limit(self):
        before = dict(settings.harness_models)
        S.update({"harness_models": {"claude": "x" * 80}})
        self.assertEqual(settings.harness_models, before)
        S.update({"harness_models": {"claude": "x" * 79}})
        self.assertEqual(settings.harness_models["claude"], "x" * 79)

    def test_harness_models_not_a_dict_ignored(self):
        before = dict(settings.harness_models)
        S.update({"harness_models": "opus"})
        self.assertEqual(settings.harness_models, before)

    def test_harness_efforts(self):
        S.update({"harness_efforts": {"claude": "high"}})
        self.assertEqual(settings.harness_efforts["claude"], "high")
        before = dict(settings.harness_efforts)
        S.update({"harness_efforts": {"nope": "high", "claude": 3}})
        self.assertEqual(settings.harness_efforts, before)

    def test_available_models_gets_new_llm_model(self):
        S.update({"llm_model": "brand-new-model-xyz"})
        self.assertEqual(settings.llm_model, "brand-new-model-xyz")
        self.assertIn("brand-new-model-xyz", settings.available_models)

    def test_whisper_model_not_added_to_available(self):
        S.update({"whisper_model": "whisper-test-xyz"})
        self.assertNotIn("whisper-test-xyz", settings.available_models)


class StringAndNumberTests(SettingsTestBase):
    def test_tts_rate_clamped(self):
        cases = [(50, 120), (999, 320), (200.7, 200), (120, 120), (320, 320), (250, 250)]
        for raw, want in cases:
            with self.subTest(raw=raw):
                S.update({"tts_rate": raw})
                self.assertEqual(settings.tts_rate, want)

    def test_tts_rate_string_ignored(self):
        before = settings.tts_rate
        S.update({"tts_rate": "fast"})
        self.assertEqual(settings.tts_rate, before)

    def test_tts_rate_bool_rejected(self):
        # bool is an int subclass in Python; a True/False "rate" should not silently become 120.
        before = settings.tts_rate
        S.update({"tts_rate": True})
        self.assertEqual(settings.tts_rate, before)

    def test_default_browser_stripped_and_empty_ignored(self):
        S.update({"default_browser": "  Firefox  "})
        self.assertEqual(settings.default_browser, "Firefox")
        S.update({"default_browser": "   "})
        self.assertEqual(settings.default_browser, "Firefox")

    def test_tts_voice_stripped(self):
        S.update({"tts_voice": "  Rachel  "})
        self.assertEqual(settings.tts_voice, "Rachel")

    def test_model_empty_or_whitespace_ignored(self):
        before = settings.router_model
        S.update({"router_model": "   "})
        self.assertEqual(settings.router_model, before)
        S.update({"router_model": ""})
        self.assertEqual(settings.router_model, before)

    def test_talk_key_length_limit(self):
        S.update({"talk_key": "k" * 119})
        self.assertEqual(settings.talk_key, "k" * 119)
        before = settings.talk_key
        S.update({"talk_key": "k" * 120})
        self.assertEqual(settings.talk_key, before)

    def test_custom_instructions_truncated_and_stripped(self):
        S.update({"custom_instructions": "  hi  "})
        self.assertEqual(settings.custom_instructions, "hi")
        S.update({"custom_instructions": "x" * 2500})
        self.assertEqual(len(settings.custom_instructions), 2000)

    def test_update_repo_limit(self):
        S.update({"update_repo": "owner/repo"})
        self.assertEqual(settings.update_repo, "owner/repo")


class CategoryPolicyTests(SettingsTestBase):
    def test_valid_category_and_policy(self):
        for cat in S.CATEGORIES:
            with self.subTest(category=cat):
                S.update({"category_policy": {cat: "ask"}})
                self.assertEqual(settings.category_policy[cat], "ask")

    def test_invalid_policy_value_rejected(self):
        before = settings.category_policy.get("apps")
        S.update({"category_policy": {"apps": "bogus"}})
        self.assertEqual(settings.category_policy.get("apps"), before)

    def test_unknown_category_rejected(self):
        S.update({"category_policy": {"nope": "ask"}})
        self.assertNotIn("nope", settings.category_policy)

    def test_all_policy_values_accepted(self):
        for val in S.POLICY_VALUES:
            with self.subTest(policy=val):
                S.update({"category_policy": {"files": val}})
                self.assertEqual(settings.category_policy["files"], val)


class PersistenceTests(SettingsTestBase):
    def test_unknown_keys_are_ignored_and_nothing_is_written(self):
        changed = S.update({"not_a_setting": 1, "password": "x"})
        self.assertEqual(changed, [])
        self.assertFalse(self.path.exists())

    def test_no_change_does_not_write(self):
        changed = S.update({"autonomy": settings.autonomy})
        self.assertEqual(changed, [])
        self.assertFalse(self.path.exists())

    def test_change_writes_only_persisted_keys(self):
        S.update({"autonomy": "autonomous", "tts_rate": 250})
        data = json.loads(self.path.read_text(encoding="utf-8"))
        self.assertEqual(data["autonomy"], "autonomous")
        self.assertEqual(data["tts_rate"], 250)
        self.assertTrue(set(data) <= set(S.PERSISTED))

    def test_round_trip_load(self):
        S.update({"autonomy": "autonomous", "default_browser": "Firefox"})
        settings.autonomy = "balanced"
        settings.default_browser = "Google Chrome"
        S.load()
        self.assertEqual(settings.autonomy, "autonomous")
        self.assertEqual(settings.default_browser, "Firefox")

    def test_load_missing_or_corrupt_file_is_harmless(self):
        S.load()  # no file yet
        self.path.write_text("{not json", encoding="utf-8")
        before = settings.autonomy
        S.load()
        self.assertEqual(settings.autonomy, before)

    def test_category_policy_not_reported_when_all_values_invalid(self):
        # Product code appends "category_policy" to `changed` for any dict, even when no value was valid.
        changed = S.update({"category_policy": {"apps": "bogus"}})
        self.assertNotIn("category_policy", changed)


if __name__ == "__main__":
    unittest.main()
