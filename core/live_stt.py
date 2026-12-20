"""Live transcription while the user is still talking (Gemini Live, gemini-transcribe-live-1).

Why: on the user's own 220 recordings it is as accurate as the local ivrit-ai Whisper (CER 12.3% vs 12.0%,
109 vs 103 perfect) but the words arrive ~0.26 s after he stops instead of ~1.6 s — so Miri can start
working almost the moment the request is complete (Skydive / Freefall "acts while you talk").

Only used for push-to-talk, replies and the command after "היי מירי" — never for the always-on wake-word
listening, which stays on the Mac. Paid Google key (no training on the audio). Any failure → the caller
falls back to local Whisper on the same audio, so nothing is lost.

Usage:
    s = LiveSession.start()        # None when there's no key / the SDK is missing / turned off
    s.feed(float32_chunk_16k)      # as audio arrives
    s.text                         # what has been heard so far
    s.finish(timeout=1.5)          # end of speech → final text ("" on failure)

Self-test: python3 -m core.live_stt   (says a sentence with `say`, streams it, prints the text and timings)
"""

from __future__ import annotations

import asyncio
import os
import queue
import re
import threading
import time
from typing import Any

import numpy as np

from config import settings

DEFAULT_MODEL = "gemini-transcribe-live-1"
LANG = "he-IL"
# words that usually mean the sentence goes on ("תפתחי את", "תשלחי ל…")
_DANGLING = {"את", "של", "עם", "על", "אל", "ל", "ב", "מ", "ו", "ש", "גם", "אז", "או", "כי", "אבל", "לי", "שם", "זה", "רק", "עוד",
             "and", "the", "to", "a", "an", "of", "with", "for", "or", "but", "my", "in", "on", "at"}
_ONE_WORD_DONE = {"עצרי", "עצור", "די", "כן", "לא", "תודה", "שוב", "עוד", "בטלי", "הבא", "לחצתי", "עשיתי", "תמשיכי", "השתיקי", "השתק",
                  "stop", "yes", "no", "again", "next"}


def enabled() -> bool:
    return bool(getattr(settings, "live_stt", True)) and bool(os.getenv("GEMINI_API_KEY"))


def looks_complete(text: str) -> bool:
    """Is this a whole request already (so a short pause means he's done)?"""
    t = re.sub(r"[\s.,!?…\"'״]+$", "", (text or "").strip().lower())
    if not t or t.endswith(("...", "…", "-")):
        return False
    words = t.split()
    if len(words) == 1:
        return re.sub(r"^(מירי|היי)\W*", "", words[0]) in _ONE_WORD_DONE
    last = words[-1]
    if last in _DANGLING or (len(last) == 1 and last in "ולבהמש"):
        return False
    return len(words) >= 2


def warm() -> None:
    """Load the Google library ahead of time (~1–2 s on first import), so the first command isn't slow."""
    if not enabled():
        return

    def _go() -> None:
        try:
            from google import genai  # noqa: F401
            from google.genai import types  # noqa: F401
        except Exception:
            pass

    threading.Thread(target=_go, daemon=True, name="live-stt-warm").start()


class LiveSession:
    def __init__(self, model: str) -> None:
        self.model = model
        self._q: queue.Queue[bytes | None] = queue.Queue()
        self._parts: list[str] = []
        self.last_text_t = 0.0
        self.first_text_t = 0.0
        self.ended_t = 0.0
        self.connected_t = 0.0
        self.error = ""
        self._done = threading.Event()
        self.t0 = time.time()
        threading.Thread(target=self._thread, daemon=True, name="live-stt").start()

    @classmethod
    def start(cls) -> "LiveSession | None":
        if not enabled():
            return None
        try:
            import google.genai  # noqa: F401
        except Exception:
            return None
        return cls(str(getattr(settings, "live_stt_model", "") or DEFAULT_MODEL))

    # ---- audio in

    def feed(self, chunk: np.ndarray) -> None:
        if self._done.is_set():
            return
        pcm = (np.clip(np.asarray(chunk, dtype=np.float32).flatten(), -1, 1) * 32767).astype("<i2").tobytes()
        self._q.put(pcm)

    @property
    def text(self) -> str:
        return " ".join(p.strip() for p in self._parts if p.strip()).strip()

    def end(self) -> None:
        """Short pause: tell Gemini this stretch of speech is over (it only sends the words after this)."""
        if not self.ended_t:
            self.ended_t = time.time()
            self._q.put(None)

    @property
    def settled(self) -> bool:
        """Ended and its words are in (or it failed / timed out)."""
        if not self.ended_t:
            return False
        now = time.time()
        if self.text and now - self.last_text_t > 0.15:
            return True
        return self._done.is_set() or now - self.ended_t > 1.5

    def finish(self, timeout: float = 1.6) -> str:
        """Speech is over: flush and wait briefly for the last words."""
        if not self.ended_t:
            self.ended_t = time.time()
            self._q.put(None)
        deadline = self.ended_t + timeout
        while time.time() < deadline and not self._done.is_set():
            # words that belong to the end of the sentence land ~0.2–0.6 s after the stream ends
            if self.text and time.time() - self.ended_t > 0.3 and time.time() - self.last_text_t > 0.25:
                break
            time.sleep(0.03)
        self.close()
        return "" if self.error and not self.text else self.text

    def close(self) -> None:
        if not self.ended_t:
            self.ended_t = time.time()
        self._q.put(None)
        self._done.set()

    # ---- network

    def _thread(self) -> None:
        try:
            asyncio.run(self._run())
        except Exception as e:  # never raise into the recorder
            self.error = str(e)[:200]
        finally:
            self._done.set()

    async def _run(self) -> None:
        from google import genai
        from google.genai import types

        client = genai.Client(api_key=os.environ["GEMINI_API_KEY"], http_options={"api_version": "v1beta"})
        tc = types.AudioTranscriptionConfig(language_hints=types.LanguageHints(language_codes=[LANG]))
        cfg = types.LiveConnectConfig(response_modalities=["TEXT"], input_audio_transcription=tc)
        loop = asyncio.get_running_loop()
        async with client.aio.live.connect(model=self.model, config=cfg) as s:
            self.connected_t = time.time()

            async def send() -> None:
                while True:
                    item = await loop.run_in_executor(None, self._q.get)
                    if item is None or self._done.is_set():
                        break
                    await s.send_realtime_input(audio=types.Blob(data=item, mime_type="audio/pcm;rate=16000"))
                try:
                    await s.send_realtime_input(audio_stream_end=True)
                except Exception:
                    pass

            sender = asyncio.create_task(send())

            async def recv() -> None:
                async for m in s.receive():
                    sc = m.server_content
                    if sc and sc.input_transcription and sc.input_transcription.text:
                        now = time.time()
                        self._parts.append(sc.input_transcription.text)
                        self.last_text_t = now
                        self.first_text_t = self.first_text_t or now
                    if self._done.is_set():
                        break

            async def watchdog() -> None:
                while not self._done.is_set():
                    await asyncio.sleep(0.05)
                    if self.ended_t and time.time() - self.ended_t > 4:
                        break

            rt = asyncio.create_task(recv())
            wd = asyncio.create_task(watchdog())
            await asyncio.wait({rt, wd}, return_when=asyncio.FIRST_COMPLETED)
            for t in (rt, wd, sender):
                t.cancel()


def transcribe_array(audio: np.ndarray, sr: int = 16000, timeout: float = 2.5, session: "LiveSession | None" = None) -> str | None:
    """One finished stretch of speech → text, through Gemini Live. None when live STT is off or failed.
    session: one opened in advance (saves the ~0.5 s connect)."""
    sess = session or LiveSession.start()
    if sess is None:
        return None
    a = np.asarray(audio, dtype=np.float32).flatten()
    step = int(sr * 0.1)
    for i in range(0, len(a), step):
        sess.feed(a[i:i + step])
    text = sess.finish(timeout=timeout)
    return text or (None if sess.error else "")


def _selftest() -> None:
    import subprocess
    import tempfile
    import wave

    sentence = "מירי, תפתחי את כרום ותחפשי מזג אוויר בתל אביב"
    with tempfile.TemporaryDirectory() as d:
        aiff, wav = f"{d}/a.aiff", f"{d}/a.wav"
        subprocess.run(["say", "-v", "Carmit", "-o", aiff, sentence], check=True)
        subprocess.run(["afconvert", aiff, "-o", wav, "-f", "WAVE", "-d", "LEI16@16000", "-c", "1"], check=True)
        with wave.open(wav) as w:
            audio = np.frombuffer(w.readframes(w.getnframes()), np.int16).astype(np.float32) / 32768.0
    s = LiveSession.start()
    if s is None:
        print("live STT not available (no GEMINI_API_KEY / google-genai, or live_stt off)")
        return
    step = 1600
    for i in range(0, len(audio), step):  # real time: 100 ms of audio every 100 ms
        s.feed(audio[i:i + step])
        time.sleep(0.1)
    for _ in range(5):
        s.feed(np.zeros(step, np.float32))
        time.sleep(0.1)
    spoke_end = s.t0 + len(audio) / 16000
    text = s.finish()
    print(f"said : {sentence}\nheard: {text}\nerror: {s.error or '-'}")
    print(f"connect {s.connected_t - s.t0:.2f}s · first words {s.first_text_t - s.t0 if s.first_text_t else -1:.2f}s · "
          f"last words {s.last_text_t - spoke_end if s.last_text_t else -1:+.2f}s after speech ended · complete={looks_complete(text)}")


if __name__ == "__main__":
    _selftest()
