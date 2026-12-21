"""Configuration for Miri (מירי) — a personal voice assistant that runs the whole Mac, end to end."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
TMP_DIR = BASE_DIR / ".tmp"
TMP_DIR.mkdir(exist_ok=True)

# Persistent per-user data: memory, routines, audit journal, undo backups.
DATA_DIR = Path(os.getenv("MIRI_HOME", str(Path.home() / ".miri"))).expanduser()
DATA_DIR.mkdir(parents=True, exist_ok=True)
(DATA_DIR / "backups").mkdir(exist_ok=True)


def _load_dotenv() -> None:
    """Load optional .env files without overriding existing environment variables."""
    for env_path in (BASE_DIR / ".env", Path.home() / ".env"):
        if not env_path.is_file():
            continue
        try:
            for raw in env_path.read_text(encoding="utf-8").splitlines():
                line = raw.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                key, val = line.split("=", 1)
                key = key.strip().removeprefix("export ").strip()
                val = val.strip().strip('"').strip("'")
                if key and key not in os.environ:
                    os.environ[key] = val
        except Exception:
            pass


_load_dotenv()


def _env(name: str, legacy: str, default: str) -> str:
    return os.getenv(name) or os.getenv(legacy) or default


@dataclass
class Settings:
    assistant_name: str = "מירי"

    # ---- LLM provider (OpenRouter by default, OpenAI as fallback) ----
    openrouter_api_key: str = field(default_factory=lambda: os.getenv("OPENROUTER_API_KEY", ""))
    openai_api_key: str = field(default_factory=lambda: os.getenv("OPENAI_API_KEY", ""))

    # Decision models, by job:
    #   router_model — fast, cheap classifier: chat vs. act, complexity, needs-screen
    #   llm_model    — the main worker that drives the agent loop
    #   pro_model    — escalation for complex tasks or after repeated failures
    router_model: str = field(default_factory=lambda: _env("MIRI_ROUTER_MODEL", "MACVOICE_ROUTER_MODEL", "anthropic/claude-haiku-5.5"))
    llm_model: str = field(default_factory=lambda: _env("MIRI_MODEL", "MACVOICE_MODEL", "anthropic/claude-haiku-5.5"))
    pro_model: str = field(default_factory=lambda: _env("MIRI_PRO_MODEL", "MACVOICE_PRO_MODEL", "google/gemini-3.8-flash"))
    available_models: list[str] = field(
        default_factory=lambda: [
            "anthropic/claude-haiku-5.5",
            "google/gemini-3.8-flash",
            "deepseek/deepseek-v4-pro",
            "openai/gpt-5.6-luna",
            "google/gemini-3.5-flash",
        ]
    )

    # ---- Voice ----
    whisper_model: str = field(default_factory=lambda: _env("MIRI_WHISPER_MODEL", "MACVOICE_WHISPER_MODEL", "small"))
    wake_whisper_model: str = field(default_factory=lambda: os.getenv("MIRI_WAKE_MODEL", "base"))
    whisper_language: str = field(default_factory=lambda: _env("MIRI_LANG", "MACVOICE_LANG", "he"))
    tts_voice: str = field(default_factory=lambda: _env("MIRI_TTS_VOICE", "MACVOICE_TTS_VOICE", "Carmit"))
    tts_rate: int = field(default_factory=lambda: int(_env("MIRI_TTS_RATE", "MACVOICE_TTS_RATE", "200")))
    # Archived 2026-12-16: Miri does not speak. Answers are text on the screen (like Skydive / Freefall).
    # The speech code (core/tts_eleven.py, VoiceEngine.speak) is kept; MIRI_TTS=1 brings it back.
    tts_enabled: bool = field(default_factory=lambda: os.getenv("MIRI_TTS", "0") == "1")
    # Hands-free "היי מירי" listening (local Whisper only — no audio leaves the Mac).
    wake_word_enabled: bool = field(default_factory=lambda: os.getenv("MIRI_WAKE_WORD", "1") == "1")
    # After Miri asks a question / for approval, open the mic automatically for the answer.
    auto_listen_replies: bool = True
    # After an answer, keep listening this many seconds so the conversation can go on without "היי מירי" (0 = off).
    follow_up_seconds: int = field(default_factory=lambda: int(os.getenv("MIRI_FOLLOW_UP", "45")))
    # Miri's face: floating 3D glass eyes at the top of the screen while she's awake.
    eyes_enabled: bool = field(default_factory=lambda: os.getenv("MIRI_EYES", "1") == "1")
    # Skydive mode (like OpenAI Skydive): act at once without announcing plans, short answers, point/draw on the
    # screen, auto-look after every screen action, pause while the user grabs the mouse, Esc twice = stop.
    skydive: bool = field(default_factory=lambda: os.getenv("MIRI_SKYDIVE", "1") == "1")
    # How visibly the pointer moves: deliberate | balanced | fast
    action_speed: str = field(default_factory=lambda: os.getenv("MIRI_ACTION_SPEED", "balanced"))
    # Seconds a medium-risk action is shown before it runs in Skydive mode (cancel with Esc×2 / "עצרי" / ✕).
    review_seconds: float = field(default_factory=lambda: float(os.getenv("MIRI_REVIEW_SECONDS", "2.5")))
    # Live screen engine: "claude" = the local `claude` CLI on the user's subscription (core/live.py); "off" = the regular loop
    live_engine: str = field(default_factory=lambda: os.getenv("MIRI_LIVE", "claude"))
    live_model: str = field(default_factory=lambda: os.getenv("MIRI_LIVE_MODEL", "sonnet"))

    # ---- Agents (George-style "bring your own agent") ----
    # Which local agent CLI does the thinking: claude | codex | grok | agy | gemini | opencode  (see core/harness.py)
    harness: str = field(default_factory=lambda: os.getenv("MIRI_HARNESS", "claude"))
    # A model id per harness ("" = that agent's default), and how hard it thinks per harness ("" = default)
    harness_models: dict[str, str] = field(default_factory=lambda: {"claude": "sonnet"})
    harness_efforts: dict[str, str] = field(default_factory=lambda: {"claude": "low"})
    # Act without asking inside the agent: no sandbox and no approvals for ITS OWN work (files, terminal).
    # Miri's own high-risk confirmations (send / pay / delete) and blocked actions are NOT affected.
    full_access: bool = False
    # Let Miri work on the screen. Off = no screenshots ever leave the Mac; screen requests are refused politely.
    desktop_enabled: bool = True
    # ignore voices that come out of a speaker (Zoom, phone on speaker, video, recordings)
    replay_guard: bool = True
    replay_calibrated: bool = False   # the sound test blocks only once tuned on this Mac (it measures until then)
    # Speech to text: local (Whisper on this Mac) | gemini (Google, paid key) | off (typing only)
    stt_mode: str = field(default_factory=lambda: os.getenv("MIRI_STT", "gemini" if os.getenv("MIRI_LIVE_STT", "1") == "1" else "local"))
    # Global hold-to-talk / tap shortcut description shown in the menu ("alt+alt" = double tap Option)
    talk_key: str = "alt+alt"
    # Look for new versions on GitHub releases (update_repo = "owner/name"; empty = off)
    updates_enabled: bool = True
    update_repo: str = field(default_factory=lambda: os.getenv("MIRI_UPDATE_REPO", "gruto-art/miri"))
    # First-run setup (permissions, agent, speech model) finished
    onboarded: bool = False
    # Language of Miri's own screens: he | en | auto
    ui_language: str = "he"
    # The user's standing rules/preferences, added to every task ("save exports to Desktop/Reports"…)
    custom_instructions: str = ""
    # Live transcription with Gemini for spoken commands (not for the always-on wake word, which stays local):
    # same accuracy as local Whisper on the user's recordings, ~2 s faster. Falls back to local Whisper.
    live_stt: bool = field(default_factory=lambda: os.getenv("MIRI_LIVE_STT", "1") == "1")
    live_stt_model: str = field(default_factory=lambda: os.getenv("MIRI_LIVE_STT_MODEL", "gemini-transcribe-live-1"))

    # ---- Safety & autonomy ----
    # cautious   — anything that changes something asks first
    # balanced   — read-only and harmless actions run at once; changes need the plan approved;
    #              high-risk actions (send, delete, sudo, pay) always ask, one by one
    # autonomous — only high-risk actions ask
    # Blocked actions (wiping disks, reading keys, disabling SIP...) are refused in every mode.
    autonomy: str = field(default_factory=lambda: os.getenv("MIRI_AUTONOMY", "balanced"))
    # Per command-category override, edited on the settings page: default | ask | auto | never
    category_policy: dict[str, str] = field(default_factory=dict)
    max_agent_steps: int = 30
    default_browser: str = "Google Chrome"

    # ---- Server ----
    host: str = "127.0.0.1"
    port: int = field(default_factory=lambda: int(_env("MIRI_PORT", "MACVOICE_PORT", "8765")))

    @property
    def api_key(self) -> str:
        # The Google key is kept for transcription and the decision router; the brain prefers OpenRouter.
        return self.openrouter_api_key or self.openai_api_key or os.getenv("GEMINI_API_KEY", "")

    @property
    def api_base_url(self) -> str | None:
        if self.openrouter_api_key:
            return "https://openrouter.ai/api/v1"
        return None


settings = Settings()


def _load_persisted() -> None:
    from core import settings_store

    settings_store.load()


_load_persisted()
