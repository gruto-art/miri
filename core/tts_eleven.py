"""Miri's natural voice: ElevenLabs v3 (the only ElevenLabs model that speaks Hebrew), streamed and played as it arrives.

Run as its own process by VoiceEngine.speak, so stopping Miri mid-sentence is just killing the process:

    python3 -m core.tts_eleven "טקסט"          speaks; falls back to macOS `say` on any failure

Sentences are cached in ~/.miri/tts_cache (raw PCM): repeated phrases play instantly and cost nothing.
Env: ELEVENLABS_API_KEY, MIRI_EL_VOICE (voice id), MIRI_TTS_SAY_VOICE / MIRI_TTS_SAY_RATE for the fallback.
"""

from __future__ import annotations

import hashlib
import os
import subprocess
import sys
from pathlib import Path

SR = 22050
MODEL = "eleven_v3"
DEFAULT_VOICE = "cgSgspJ2msm6clMCkdW9"  # "Jessica" — premade, warm female voice
CACHE = Path(os.getenv("MIRI_HOME", str(Path.home() / ".miri"))).expanduser() / "tts_cache"
CACHE_MAX_CHARS = 120  # only short, likely-repeated lines are cached


def _key() -> str:
    k = os.getenv("ELEVENLABS_API_KEY", "")
    if k:
        return k
    for env in (Path(__file__).resolve().parent.parent / ".env", Path.home() / ".env"):
        try:
            for line in env.read_text().splitlines():
                if line.strip().startswith("ELEVENLABS_API_KEY="):
                    return line.split("=", 1)[1].strip().strip('"').strip("'")
        except OSError:
            pass
    return ""


def available() -> bool:
    return bool(_key())


def _say(text: str) -> None:
    subprocess.run(["say", "-v", os.getenv("MIRI_TTS_SAY_VOICE", "Carmit"), "-r", os.getenv("MIRI_TTS_SAY_RATE", "200"), text])


def speak(text: str) -> None:
    import numpy as np
    import sounddevice as sd

    voice = os.getenv("MIRI_EL_VOICE", DEFAULT_VOICE)
    cache_file = CACHE / (hashlib.sha1(f"{voice}|{MODEL}|{text}".encode()).hexdigest() + ".pcm")
    if cache_file.exists():
        pcm = np.frombuffer(cache_file.read_bytes(), np.int16)
        sd.play(pcm, SR, blocking=True)
        return

    import httpx

    out = sd.OutputStream(samplerate=SR, channels=1, dtype="int16")
    got = bytearray()
    rest = b""
    with httpx.stream(
        "POST", f"https://api.elevenlabs.io/v1/text-to-speech/{voice}/stream?output_format=pcm_{SR}",
        headers={"xi-api-key": _key()}, json={"text": text, "model_id": MODEL}, timeout=httpx.Timeout(20, read=30),
    ) as r:
        if r.status_code != 200:
            raise RuntimeError(f"ElevenLabs {r.status_code}: {r.read()[:160]!r}")
        out.start()
        for chunk in r.iter_bytes():
            chunk = rest + chunk
            cut = len(chunk) - (len(chunk) % 2)  # whole 16-bit samples only
            rest = chunk[cut:]
            if cut:
                out.write(np.frombuffer(chunk[:cut], np.int16))
                got += chunk[:cut]
    out.stop()
    out.close()
    if got and len(text) <= CACHE_MAX_CHARS:
        CACHE.mkdir(parents=True, exist_ok=True)
        cache_file.write_bytes(bytes(got))


def main() -> None:
    text = " ".join(sys.argv[1:]).strip()
    if not text:
        return
    try:
        if not available():
            raise RuntimeError("no key")
        speak(text)
    except Exception as e:
        print(f"[tts] ElevenLabs failed, using macOS voice: {str(e)[:160]}", file=sys.stderr)
        _say(text)


if __name__ == "__main__":
    main()
