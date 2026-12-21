"""Is this a voice in the room, or one coming out of a speaker (Zoom, a phone on speaker, a recording, a video)?

Two signals:
  1. The sound itself (needs the 48 kHz microphone signal). A live voice close to the Mac carries energy all the
     way up (ש/ס/צ reach 10–14 kHz) and down (a man's voice sits at ~90–160 Hz). Played-back speech is band-limited:
     a phone line stops at ~3.4 kHz, Zoom/WhatsApp codecs at ~7–8 kHz (sometimes 12), small speakers lose the lows.
  2. What the Mac is doing: a Zoom/FaceTime/Teams call is on → only a voice that is surely his counts.

Every judged utterance is logged to ~/.miri/replay_log.jsonl with its numbers, so the limits can be tuned for this
Mac and this voice. The limits below are deliberately cautious: when unsure, the voice is treated as real.
"""

from __future__ import annotations

import json
import os
import subprocess
import time
from pathlib import Path
from typing import Any

import numpy as np

from config import settings

RAW_RATE = 48000
LOG = Path(os.path.expanduser(os.getenv("MIRI_HOME", "~/.miri"))) / "replay_log.jsonl"

# Cautious limits: how many dB a band rises above the room noise while speaking.
PHONE_MID_DB = 4.0    # 3.6–7.5 kHz doesn't rise → a phone line / narrowband call
CODEC_HIGH_DB = 3.0   # 8.5–14 kHz doesn't rise while 3.6–7.5 kHz does → wideband codec (Zoom, WhatsApp, a video)
MIN_SECONDS = 0.5     # shorter than this the numbers mean little

CALL_PROCESSES = ("CptHost", "aomhost", "zoom.us", "FaceTime", "Microsoft Teams", "MSTeams", "Webex")
_call_cache: tuple[float, bool] = (0.0, False)


def enabled() -> bool:
    return bool(getattr(settings, "replay_guard", True))


def _band(power: np.ndarray, freqs: np.ndarray, lo: float, hi: float) -> float:
    m = (freqs >= lo) & (freqs < hi)
    return float(power[..., m].sum()) if m.any() else 0.0


def features(audio: np.ndarray, rate: int = RAW_RATE) -> dict[str, float]:
    """How far above the room's own noise each band rises while he speaks (dB).
    Speech frames vs the quiet frames (the pause the listener keeps at the end): through a phone the 3.6–7.5 kHz band
    never rises above the noise; through Zoom/a video the 8.5–14 kHz band doesn't. A live voice lifts both (ש/ס/צ)."""
    a = np.asarray(audio, dtype=np.float32).flatten()
    n = 1536 if rate >= 44100 else 512
    hop = n // 2
    if len(a) < n * 8:
        return {}
    frames = np.lib.stride_tricks.sliding_window_view(a, n)[::hop] * np.hanning(n).astype(np.float32)
    spec = np.abs(np.fft.rfft(frames, axis=1)) ** 2
    freqs = np.fft.rfftfreq(n, 1.0 / rate)

    def band(lo: float, hi: float) -> np.ndarray:
        m = (freqs >= lo) & (freqs < hi)
        return spec[:, m].sum(axis=1) + 1e-14

    speech = band(300, 3400)
    quiet = speech <= np.quantile(speech, 0.15)
    loud = speech >= np.quantile(speech, 0.5)
    if quiet.sum() < 3 or loud.sum() < 3:
        return {}

    def rise(b: np.ndarray, sel: np.ndarray, q: float) -> float:
        return float(10 * np.log10(np.quantile(b[sel], q) / np.median(b[quiet])))

    voiced = speech >= np.quantile(speech, 0.3)   # frames with any speech in them (fricatives are quieter than vowels)
    out: dict[str, float] = {
        "speech_db": rise(speech, loud, 0.9),
        "mid_db": rise(band(3600, 7500), voiced, 0.95),
        "low_db": rise(band(70, 200), loud, 0.9),
        "seconds": round(len(a) / rate, 2),
    }
    if rate >= 32000:
        out["high_db"] = rise(band(8500, 14000), voiced, 0.95)
    return {k: round(v, 1) if k != "seconds" else v for k, v in out.items()}


def judge(f: dict[str, float]) -> str:
    """'live', 'phone' (narrowband), 'codec' (wideband codec / video) or 'unknown' (too short or too quiet to say)."""
    if not f or f.get("seconds", 0) < MIN_SECONDS or f.get("speech_db", 0) < 15:
        return "unknown"
    if f["mid_db"] < PHONE_MID_DB:
        return "phone"
    if "high_db" in f and f["high_db"] < CODEC_HIGH_DB and f["mid_db"] >= PHONE_MID_DB + 6:
        return "codec"
    return "live"


def call_active() -> bool:
    """A call app is in a call (Zoom's meeting process, FaceTime, Teams, Webex). Cached for 3 s."""
    global _call_cache
    now = time.time()
    if now - _call_cache[0] < 3:
        return _call_cache[1]
    on = False
    try:
        out = subprocess.run(["ps", "-axco", "comm"], capture_output=True, text=True, timeout=2).stdout.splitlines()
        names = {x.strip() for x in out}
        # zoom.us alone is the app sitting idle; CptHost/aomhost exist only inside a meeting
        on = bool(names & {"CptHost", "aomhost", "FaceTime", "Webex"}) or \
            any(n in names for n in ("Microsoft Teams", "MSTeams")) and "avconferenced" in names
    except Exception:
        on = False
    _call_cache = (now, on)
    return on


def check(raw: np.ndarray | None, rate: int, who: dict[str, Any] | None, text: str = "") -> tuple[bool, str]:
    """(accept, why). Rejects played-back speech, and during a call anything not surely his voice."""
    if not enabled():
        return True, ""
    f = features(raw, rate) if raw is not None else {}
    kind = judge(f)
    call = call_active()
    verdict = (who or {}).get("verdict")
    accept, why = True, ""
    # the sound test blocks only after it was tuned on this Mac and this voice (until then it only measures)
    tuned = bool(getattr(settings, "replay_calibrated", False))
    if tuned and (kind == "phone" or (kind == "codec" and verdict != "me")):
        accept, why = False, f"נשמע כמו קול מרמקול ({'טלפון' if kind == 'phone' else 'זום/הקלטה'})"
    elif call and verdict not in ("me", None):
        accept, why = False, "יש שיחה פתוחה, והקול לא בטוח שלך"
    try:
        LOG.parent.mkdir(parents=True, exist_ok=True)
        with LOG.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps({"ts": round(time.time(), 2), "text": text[:60], "f": f, "kind": kind, "call": call,
                                 "voice": verdict, "score": (who or {}).get("score"), "accept": accept},
                                ensure_ascii=False) + "\n")
    except Exception:
        pass
    return accept, why
