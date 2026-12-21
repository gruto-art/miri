"""Hebrew + English Voice Engine: Local Faster-Whisper STT + macOS Carmit TTS."""

from __future__ import annotations

import os
import re
import subprocess
import sys
import threading
import time
from typing import Any

import numpy as np
import sounddevice as sd
try:
    from scipy.signal import resample_poly
except Exception:  # scipy is optional: 48k → 16k by averaging threes (fine for speech recognition)
    def resample_poly(x, up, down):  # type: ignore[no-redef]
        k = down // up
        x = np.asarray(x, dtype=np.float32)[: len(x) // k * k]
        return x.reshape(-1, k).mean(axis=1)

from config import BASE_DIR, settings
from core import live_stt, replay, speaker, tts_eleven

BASE_PROMPT = "מירי, פקודות למחשב בעברית ואנגלית: תפתחי, תסגרי, תחפשי, תלחצי, תשלחי, כן, לא, אשרי, בטלי, עצרי, כרום, ספארי, ווטסאפ."


def _verify_async(audio: np.ndarray, source: str) -> tuple[threading.Thread, dict[str, Any]]:
    """Check who is speaking in parallel with transcription (~70 ms vs ~1 s), so it adds no delay."""
    box: dict[str, Any] = {}

    def _run() -> None:
        res = speaker.verify(audio)
        if res is not None:
            res["source"] = source
            try:
                res["learned"] = speaker.voiceprint().learn(res, source)
            except Exception:
                pass
        box["res"] = speaker.public(res)

    t = threading.Thread(target=_run, daemon=True)
    t.start()
    return t, box

CONFIRM_WORDS = {
    "כן", "אשר", "אשרי", "מאשר", "מאשרת", "תאשר", "תאשרי", "בצע", "בצעי", "תבצע", "תבצעי", "סע", "סעי", "תריץ", "תריצי",
    "הרץ", "הריצי", "יאללה", "בסדר", "סבבה", "מעולה", "נכון", "בדיוק", "קדימה", "אוקיי", "אוקי", "תעשה", "תעשי", "עשה", "עשי",
    "בטח", "ברור", "כמובן", "תמשיכי", "המשיכי", "המשך",
    "yes", "yeah", "yep", "ok", "okay", "go", "run", "confirm", "approve", "proceed", "sure",
}
CONFIRM_PHRASES = {"לכי על זה", "לך על זה", "do it", "go ahead", "כן בבקשה", "כן תעשי"}
CONFIRM_ALL_PHRASES = ("אשר הכל", "אשרי הכל", "תאשרי הכל", "כן לכל", "כן להכל", "תמיד", "אשר הכול", "אשרי הכול", "yes to all", "approve all")

REJECT_WORDS = {
    "לא", "בטל", "בטלי", "תבטל", "תבטלי", "ביטול", "עצור", "עצרי", "תעצור", "תעצרי", "חכה", "חכי", "אל", "מבטל", "מבטלת",
    "הפסק", "הפסיקי", "די", "עזבי", "עזוב", "no", "nope", "cancel", "stop", "abort", "wait", "nevermind", "never", "mind",
}
STOP_PHRASES = ("עצרי", "עצור", "תעצרי", "תעצור", "די", "תפסיקי", "הפסיקי", "בטלי הכל", "עצרי הכל", "stop", "abort", "cancel")


def _clean(text: str) -> str:
    return re.sub(r"[^\w\s\u0590-\u05FF]", "", text.strip().lower()).strip()


def is_stop_command(text: str) -> bool:
    c = _clean(text)
    c = re.sub(r"^(מירי|היי מירי)\s*", "", c)
    return c in STOP_PHRASES or (len(c.split()) <= 3 and c.split()[:1] and c.split()[0] in ("עצרי", "עצור", "stop", "די", "תפסיקי"))


def classify_confirmation(text: str) -> str:
    """Classify a reply to a confirmation prompt: confirm | confirm_all | reject | modify."""
    cleaned = _clean(text)
    cleaned = re.sub(r"^(מירי|היי מירי)\s*", "", cleaned)
    if not cleaned:
        return "modify"
    if any(p in cleaned for p in CONFIRM_ALL_PHRASES):
        return "confirm_all"
    words = cleaned.split()
    if cleaned in CONFIRM_WORDS or cleaned in CONFIRM_PHRASES:
        return "confirm"
    if cleaned in REJECT_WORDS:
        return "reject"
    if len(words) <= 4:
        if all(w in CONFIRM_WORDS for w in words):
            return "confirm"
        if all(w in REJECT_WORDS for w in words):
            return "reject"
        if words[0] in CONFIRM_WORDS and not any(w in REJECT_WORDS for w in words):
            return "confirm"
    # "לא, ..." with more words is a correction, handled as modify
    return "modify"


_MLX_LOCK = threading.Lock()
_MLX_STATE: dict[str, Any] = {"ok": None}


def _mlx_repo() -> str:
    # Hebrew-tuned large-v3-turbo (ivrit-ai): on the user's own 220 recordings CER 37.6% → 12.0% vs whisper-small
    return os.getenv("MIRI_MLX_WHISPER", "mlx-community/ivrit-ai-whisper-large-v3-turbo-mlx")


def _mlx_transcribe(audio: np.ndarray) -> str | None:
    """Transcribe on the Apple GPU with mlx-whisper when it's installed and its model is cached; None → use the CPU path."""
    if _MLX_STATE["ok"] is False:
        return None
    try:
        with _MLX_LOCK:
            if _MLX_STATE["ok"] is None:
                import mlx_whisper  # noqa: F401
                from huggingface_hub import snapshot_download

                # local path → no network check on every command, and never a download mid-command
                _MLX_STATE["path"] = snapshot_download(_mlx_repo(), local_files_only=True)
                _MLX_STATE["ok"] = True
            import mlx_whisper

            r = mlx_whisper.transcribe(
                audio.astype(np.float32), path_or_hf_repo=_MLX_STATE["path"], language=settings.whisper_language or None,
                condition_on_previous_text=False,
                initial_prompt=speaker.personal_prompt(BASE_PROMPT),
            )
        return str(r.get("text", "")).strip()
    except Exception as e:
        _MLX_STATE["ok"] = False
        print(f"[voice] mlx-whisper unavailable, using CPU Whisper: {str(e)[:160]}")
        return None


WHISPER_THREADS = int(os.getenv("MIRI_WHISPER_THREADS", "4"))  # M-series performance cores


def _collapse_loops(text: str, max_repeat: int = 3) -> str:
    """Whisper sometimes gets stuck repeating a phrase ("חצות של חצות של …"): keep one copy of any loop."""
    words = text.split()
    for n in range(1, 7):
        out: list[str] = []
        i = 0
        while i < len(words):
            chunk = words[i:i + n]
            reps = 1
            while words[i + reps * n:i + (reps + 1) * n] == chunk:
                reps += 1
            if reps > max_repeat and len(chunk) == n:
                out.extend(chunk)
                i += reps * n
            else:
                out.append(words[i])
                i += 1
        words = out
    return " ".join(words)


class VoiceEngine:
    SAMPLE_RATE = 16000

    def __init__(self) -> None:
        self._whisper_model: Any = None
        self._whisper_lock = threading.Lock()
        self._model_name: str = settings.whisper_model

        self._recording = False
        self._audio_chunks: list[np.ndarray] = []
        self._stream: sd.InputStream | None = None
        self._rec_lock = threading.Lock()

        self._tts_proc: subprocess.Popen[str] | None = None
        self._tts_lock = threading.Lock()
        self._wake: "WakeWordListener | None" = None
        self._listening = False
        self._listen_stop = threading.Event()
        self.hold_wake = threading.Event()  # set during voice enrollment: the wake listener ignores everything

    @property
    def is_listening(self) -> bool:
        """True while any recording (push-to-talk or hands-free listen) is in progress."""
        return self._recording or self._listening

    def finish_listening(self) -> None:
        """End the current hands-free listen early and transcribe what was said so far."""
        self._listen_stop.set()

    @staticmethod
    def chime(name: str = "Pop") -> None:
        try:
            subprocess.Popen(["afplay", "-v", "0.6", f"/System/Library/Sounds/{name}.aiff"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        except Exception:
            pass

    def wait_until_quiet(self, timeout: float = 60.0) -> None:
        end = time.time() + timeout
        while self.is_speaking and time.time() < end:
            time.sleep(0.1)

    @property
    def is_speaking(self) -> bool:
        p = self._tts_proc
        return p is not None and p.poll() is None

    def _get_whisper(self) -> Any:
        with self._whisper_lock:
            if self._whisper_model is not None and self._model_name == settings.whisper_model:
                return self._whisper_model
            from faster_whisper import WhisperModel

            self._model_name = settings.whisper_model
            try:
                # Prefer already-cached local model for instant startup
                self._whisper_model = WhisperModel(
                    self._model_name,
                    device="cpu",
                    compute_type="int8",
                    cpu_threads=WHISPER_THREADS,
                    local_files_only=True,
                )
            except Exception:
                self._whisper_model = WhisperModel(
                    self._model_name,
                    device="cpu",
                    compute_type="int8",
                    cpu_threads=WHISPER_THREADS,
                )
            return self._whisper_model

    def preload_whisper(self) -> None:
        live_stt.warm()
        """Warm up Whisper in the background so the first voice command is fast."""
        def _warm() -> None:
            if _mlx_transcribe(np.zeros(16000, dtype=np.float32)) is None:
                self._get_whisper()
        threading.Thread(target=_warm, daemon=True).start()

    # ---------- TTS (macOS native Carmit Hebrew voice) ----------

    def speak(self, text: str, wait: bool = False) -> None:
        if not settings.tts_enabled or not text.strip():
            return
        self.stop_speaking()
        clean = re.sub(r"[`*_#\[\]]", "", text).strip()
        if not clean:
            return
        with self._tts_lock:
            try:
                if os.getenv("MIRI_TTS_ENGINE", "elevenlabs") == "elevenlabs" and tts_eleven.available():
                    # natural ElevenLabs voice in its own process (killable mid-sentence); it falls back to `say` itself
                    env = dict(os.environ, MIRI_TTS_SAY_VOICE=settings.tts_voice, MIRI_TTS_SAY_RATE=str(settings.tts_rate))
                    cmd = [sys.executable, "-m", "core.tts_eleven", clean]
                    self._tts_proc = subprocess.Popen(cmd, cwd=str(BASE_DIR), env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                else:
                    self._tts_proc = subprocess.Popen(
                        ["say", "-v", settings.tts_voice, "-r", str(settings.tts_rate), clean],
                        stdout=subprocess.DEVNULL,
                        stderr=subprocess.DEVNULL,
                    )
                proc = self._tts_proc
            except Exception:
                return
        if wait and proc:
            proc.wait()

    def stop_speaking(self) -> None:
        with self._tts_lock:
            if self._tts_proc and self._tts_proc.poll() is None:
                try:
                    self._tts_proc.terminate()
                except Exception:
                    pass
            self._tts_proc = None

    # ---------- STT (Manual Start/Stop Push-to-Talk) ----------

    @property
    def is_recording(self) -> bool:
        return self._recording

    def start_recording(self) -> dict[str, Any]:
        self.stop_speaking()
        with self._rec_lock:
            if self._recording:
                return {"ok": True, "already_recording": True}
            self._audio_chunks = []

            def _cb(indata: np.ndarray, frames: int, time_info: Any, status: Any) -> None:
                if self._recording:
                    self._audio_chunks.append(indata.copy())

            try:
                self._stream = sd.InputStream(
                    samplerate=self.SAMPLE_RATE,
                    channels=1,
                    dtype="float32",
                    callback=_cb,
                )
                self._stream.start()
                self._recording = True
                return {"ok": True}
            except Exception as e:
                self._recording = False
                return {"ok": False, "error": f"שגיאה בפתיחת המיקרופון: {e}"}

    def stop_and_transcribe(self) -> dict[str, Any]:
        with self._rec_lock:
            if not self._recording:
                return {"ok": False, "error": "לא מתבצעת הקלטה"}
            self._recording = False
            if self._stream is not None:
                try:
                    self._stream.stop()
                    self._stream.close()
                except Exception:
                    pass
                self._stream = None
            chunks = self._audio_chunks
            self._audio_chunks = []

        if not chunks:
            return {"ok": False, "text": "", "error": "לא נקלט שמע"}

        audio = np.concatenate(chunks, axis=0).flatten().astype(np.float32)
        duration = len(audio) / float(self.SAMPLE_RATE)
        if duration < 0.25:
            return {"ok": False, "text": "", "error": "ההקלטה קצרה מדי"}

        return self.transcribe_with_speaker(audio, "hotkey")

    # ---------- STT (Auto-VAD hands-free recording) ----------

    def record_until_silence(
        self,
        max_seconds: float = 12.0,
        silence_seconds: float = 1.4,
        energy_threshold: float = 0.012,
        source: str = "hotkey",
        raw: bool = False,
        no_speech_timeout: float = 7.0,
        keep_speaking: bool = False,
        on_partial: Any = None,
    ) -> dict[str, Any]:
        """Record automatically until the user stops speaking (or finish_listening() is called).

        The result also carries "audio" (float32, 16 kHz) and "speaker" (who it sounded like; None when the
        voice print is unavailable). source: hotkey (user at the Mac) | wake | reply. raw=True skips the
        personal corrections (enrollment needs what Whisper really heard).
        """
        if not keep_speaking:
            self.stop_speaking()
        self._listen_stop.clear()
        self._listening = True
        try:
            return self._record_until_silence(max_seconds, silence_seconds, energy_threshold, source, raw, no_speech_timeout,
                                              on_partial)
        finally:
            self._listening = False

    def transcribe_with_speaker(self, audio: np.ndarray, source: str, raw: bool = False) -> dict[str, Any]:
        t, box = _verify_async(audio, source)
        res = self._transcribe_array(audio)
        if not raw and res.get("text"):
            res["text"] = speaker.apply_corrections(res["text"])
        t.join(timeout=3)
        res["speaker"] = box.get("res")
        res["audio"] = audio
        return res

    def _record_until_silence(self, max_seconds: float, silence_seconds: float, energy_threshold: float,
                              source: str = "hotkey", raw: bool = False, no_speech_timeout: float = 7.0,
                              on_partial: Any = None) -> dict[str, Any]:
        """on_partial(text_so_far): called each time more words are in while he is still talking —
        so Miri can start on the first half of the sentence (Skydive-style) instead of waiting for the end."""
        chunks: list[np.ndarray] = []
        heard_speech = False
        last_speech_t = time.time()
        start_t = time.time()
        # Live transcription (Gemini): each stretch of speech is its own short session; at a ~0.4 s pause it is
        # closed so its words come back at once. If what was said so far is a whole request → done, early.
        use_live = not raw and live_stt.enabled()
        cur = live_stt.LiveSession.start() if use_live else None  # connect while he starts talking
        segs: list[live_stt.LiveSession] = []
        fed = False
        early = False
        reported = ""
        preroll = 3
        last_preview_t = time.time()
        preview_seq = 0
        preview_from = 0            # first chunk not yet sent to a preview
        preview_parts: dict[int, str] = {}
        preview_lock = threading.Lock()
        done_flag = [False]
        sent_preview = [""]

        ready_sess: list[Any] = [None]  # the next preview's connection, opened ahead of time

        def _preview(piece: np.ndarray, seq: int) -> None:
            """Read one ~1 s piece of the sentence on the side; report the words of all pieces so far, in order."""
            sess, ready_sess[0] = ready_sess[0], (None if done_flag[0] else live_stt.LiveSession.start())

            def _go() -> None:
                t0 = time.time()
                text = live_stt.transcribe_array(piece, self.SAMPLE_RATE, timeout=2.0, session=sess) or ""
                if os.getenv("MIRI_DEBUG_PREVIEW"):
                    print(f"[preview] #{seq} {len(piece)/self.SAMPLE_RATE:.1f}s audio → {time.time()-t0:.2f}s: {text!r}", flush=True)
                with preview_lock:
                    preview_parts[seq] = text.strip().rstrip(".")
                    words, k = [], 1
                    while k in preview_parts:
                        words.append(preview_parts[k])
                        k += 1
                    joined = " ".join(w for w in words if w).strip()
                    if done_flag[0] or not joined or len(joined) <= len(sent_preview[0]):
                        return
                    sent_preview[0] = joined
                try:
                    on_partial(_collapse_loops(speaker.apply_corrections(joined)))
                except Exception as e:
                    print(f"[voice] on_partial failed: {e}", flush=True)
            threading.Thread(target=_go, daemon=True, name="stt-preview").start()

        block_size = int(self.SAMPLE_RATE * 0.1)  # 100ms blocks
        try:
            with sd.InputStream(samplerate=self.SAMPLE_RATE, channels=1, dtype="float32", blocksize=block_size) as stream:
                while True:
                    data, _ = stream.read(block_size)
                    chunks.append(data.copy())
                    rms = float(np.sqrt(np.mean(data ** 2)))
                    now = time.time()
                    if rms > energy_threshold:
                        if not heard_speech:
                            preview_from = max(0, len(chunks) - 4)  # previews start ~300 ms before the first word
                            last_preview_t = now
                            if on_partial is not None and use_live:
                                ready_sess[0] = live_stt.LiveSession.start()
                        heard_speech = True
                        last_speech_t = now
                        if use_live and cur is None:
                            cur = live_stt.LiveSession.start()  # he started talking again after a pause
                            fed = False
                    if cur is not None and heard_speech:
                        if not fed:
                            for back in chunks[-1 - preroll:-1]:  # the ~300 ms before the first loud block (word onsets)
                                cur.feed(back)
                            fed = True
                        cur.feed(data)
                        if now - last_speech_t >= 0.4:
                            cur.end()
                            segs.append(cur)
                            cur = None
                    # Preview while he is still talking: every ~1 s, at a dip between words, the words so far
                    # are read on the side (the main transcription is untouched) and handed to Miri.
                    if on_partial is not None and use_live and heard_speech and now - last_preview_t >= LIVE_PREVIEW_EVERY_S:
                        recent = [float(np.sqrt(np.mean(c ** 2))) for c in chunks[-8:]]
                        dip = rms < max(energy_threshold, 0.3 * max(recent))
                        if dip or now - last_preview_t >= 1.6:
                            piece = np.concatenate(chunks[preview_from:], axis=0)
                            preview_from = len(chunks)
                            last_preview_t = now
                            preview_seq += 1
                            _preview(piece.flatten().astype(np.float32), preview_seq)
                    if use_live and segs and all(sg.settled for sg in segs):
                        heard = " ".join(sg.text for sg in segs).strip()
                        if on_partial is not None and heard and heard != reported:
                            reported = heard
                            try:
                                on_partial(_collapse_loops(speaker.apply_corrections(heard)))
                            except Exception as e:
                                print(f"[voice] on_partial failed: {e}", flush=True)
                        if cur is None and now - last_speech_t >= 0.4 and heard and live_stt.looks_complete(heard):
                            early = True
                            break
                    if heard_speech and (now - last_speech_t) >= silence_seconds:
                        break
                    if self._listen_stop.is_set():
                        break
                    if not heard_speech and (now - start_t) >= min(max_seconds, no_speech_timeout):
                        break  # nobody spoke
                    if (now - start_t) >= max_seconds:
                        break
        except Exception as e:
            if cur is not None:
                cur.close()
            return {"ok": False, "text": "", "error": f"שגיאה במיקרופון: {e}"}

        done_flag[0] = True
        if on_partial is not None and ready_sess[0] is not None:
            ready_sess[0].close()
        if cur is not None:
            if fed:
                cur.end()
                segs.append(cur)
            else:
                cur.close()
        if not heard_speech or not chunks:
            for sg in segs:
                sg.close()
            return {"ok": False, "text": "", "error": "לא זוהה דיבור"}

        audio = np.concatenate(chunks, axis=0).flatten().astype(np.float32)
        if segs:
            heard = " ".join(sg.finish(timeout=1.6) for sg in segs).strip()
            if heard and not any(sg.error and not sg.text for sg in segs):
                t, box = _verify_async(audio, source)  # ~70 ms
                heard = _collapse_loops(speaker.apply_corrections(heard))
                t.join(timeout=3)
                return {"ok": True, "text": heard, "language": settings.whisper_language, "error": "", "stt": "live",
                        "early": early, "speaker": box.get("res"), "audio": audio}
        return self.transcribe_with_speaker(audio, source, raw)  # local Whisper: offline, or live failed

    def _transcribe_array(self, audio: np.ndarray) -> dict[str, Any]:
        gpu = _mlx_transcribe(audio)  # Apple-silicon GPU: ~1–1.7 s instead of ~4.5 s on the CPU
        if gpu:
            gpu = _collapse_loops(gpu)
        if gpu is not None:
            return {"ok": bool(gpu), "text": gpu, "language": settings.whisper_language, "error": "" if gpu else "לא זוהה טקסט בהקלטה"}
        try:
            model = self._get_whisper()
            lang = settings.whisper_language or None
            segments, info = model.transcribe(
                audio,
                language=lang,
                beam_size=1,
                vad_filter=True,
                without_timestamps=True,
                condition_on_previous_text=False,
                initial_prompt=speaker.personal_prompt(BASE_PROMPT),
            )
            text = _collapse_loops(" ".join(seg.text.strip() for seg in segments).strip())
            return {
                "ok": bool(text),
                "text": text,
                "language": getattr(info, "language", lang),
                "error": "" if text else "לא זוהה טקסט בהקלטה",
            }
        except Exception as e:
            return {"ok": False, "text": "", "error": f"שגיאת תמלול Whisper: {e}"}


LIVE_PREVIEW_EVERY_S = 1.0  # while he talks, read the words so far this often (only when someone uses them)

WAKE_RE = re.compile(r"^\s*(?:היי|הי|הַי|hey|hi)?[\s,]*(?:מירי|מירה|מיר|מרי|מראי|מירהי|מיירי|miri|mary|meery)[\s,.!?]*", re.IGNORECASE)

# Words that mean the exact wording matters (a message, a note, a name) → worth the slower, more accurate model.
NEEDS_ACCURACY_RE = re.compile(r"(תשלח|שלח|תכתב|כתב|הודעה|מייל|אימייל|תזכיר|תזכורת|פתק|תרשמ|תקליד|הקלד|תודיע|תגיד ל|תעני|send|write|type|note)")


class WakeWordListener:
    """Hands-free mode: listens for "היי מירי" (and, while Miri is waiting for a yes/no, for any reply).

    Speech is segmented with a simple energy VAD; only segments that contain speech are transcribed,
    with a small Whisper model, so the CPU stays mostly idle.
    """

    def __init__(self, engine: VoiceEngine, on_command, is_awaiting_reply, on_wake=None, on_partial=None, on_final=None) -> None:
        self.on_partial = on_partial  # (text) while he is still talking → Miri may start on the first words
        self.on_final = on_final      # (text, who) → True if the partial start already took care of it
        self.engine = engine
        self.on_command = on_command
        self.is_awaiting_reply = is_awaiting_reply
        self.on_wake = on_wake
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._model: Any = None

    @property
    def running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def start(self) -> None:
        if self.running:
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop, daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()

    def _whisper(self) -> Any:
        if self._model is None:
            from faster_whisper import WhisperModel

            try:
                self._model = WhisperModel(settings.wake_whisper_model, device="cpu", compute_type="int8", cpu_threads=WHISPER_THREADS,
                                           local_files_only=True)
            except Exception:
                self._model = WhisperModel(settings.wake_whisper_model, device="cpu", compute_type="int8", cpu_threads=WHISPER_THREADS)
        return self._model

    def _transcribe(self, audio: np.ndarray, model: Any) -> str:
        segs, _ = model.transcribe(audio, language=settings.whisper_language or None, beam_size=1, vad_filter=True,
                                   condition_on_previous_text=False,
                                   initial_prompt="היי מירי, מירי, כן, לא, עצרי")
        return _collapse_loops(" ".join(s.text.strip() for s in segs).strip())

    def _loop(self) -> None:
        sr = VoiceEngine.SAMPLE_RATE
        # listen at 48 kHz when the mic can: the top of the sound tells a voice in the room from one out of a speaker
        raw_sr = sr  # back to 16 kHz as before (48 kHz capture is off until checked against other apps' recording)
        try:
            sd.check_input_settings(samplerate=raw_sr, channels=1, dtype="float32")
        except Exception:
            raw_sr = sr
        block = int(raw_sr * 0.1)
        threshold = 0.015
        try:
            fast_model = self._whisper()
        except Exception:
            return
        while not self._stop.is_set():
            try:
                with sd.InputStream(samplerate=raw_sr, channels=1, dtype="float32", blocksize=block) as stream:
                    chunks: list[np.ndarray] = []
                    speaking = False
                    silence = 0.0
                    while not self._stop.is_set():
                        data, _ = stream.read(block)
                        # Ignore our own voice and push-to-talk sessions.
                        if self.engine.is_speaking or self.engine.is_listening or self.engine.hold_wake.is_set():
                            chunks, speaking, silence = [], False, 0.0
                            continue
                        rms = float(np.sqrt(np.mean(data ** 2)))
                        if rms > threshold:
                            speaking, silence = True, 0.0
                            chunks.append(data.copy())
                        elif speaking:
                            chunks.append(data.copy())
                            silence += 0.1
                            if silence >= 0.9 or len(chunks) > 80:
                                raw = np.concatenate(chunks).flatten()
                                chunks, speaking, silence = [], False, 0.0
                                if len(raw) / raw_sr >= 0.35:
                                    audio = raw if raw_sr == sr else \
                                        resample_poly(raw, sr, raw_sr).astype(np.float32)
                                    self._raw = (raw, raw_sr)
                                    self._handle(audio, fast_model)
            except Exception:
                time.sleep(2)

    def _emit(self, text: str, who: dict[str, Any] | None) -> None:
        try:
            self.on_command(text, who)
        except TypeError:  # older callers take only the text
            self.on_command(text)

    def _measure_only(self, who: dict[str, Any] | None, text: str) -> None:
        """Log the sound numbers of an utterance that is ignored anyway (to tune the speaker test)."""
        if getattr(settings, "replay_calibrated", False):
            return
        raw, rate = getattr(self, "_raw", (None, VoiceEngine.SAMPLE_RATE))
        try:
            replay.check(raw, rate, who, "[לא לביצוע] " + text)
        except Exception:
            pass

    def _live_voice(self, who: dict[str, Any] | None, text: str) -> bool:
        """False when the sound came out of a speaker (Zoom, phone, video) or a call is on and it isn't surely him."""
        raw, rate = getattr(self, "_raw", (None, VoiceEngine.SAMPLE_RATE))
        try:
            ok, why = replay.check(raw, rate, who, text)
        except Exception:
            return True
        if not ok:
            print(f"[voice] ignored: {why}: {text[:60]}", flush=True)
        return ok

    def _handle(self, audio: np.ndarray, fast_model: Any) -> None:
        awaiting = self.is_awaiting_reply()
        vt, vbox = _verify_async(audio, "reply" if awaiting else "wake")
        if awaiting:
            # In a conversation no wake word is needed: skip the small model (it misses Hebrew) and go
            # straight to the accurate one — Gemini Live when on (~0.7 s), else local Whisper.
            live = live_stt.transcribe_array(audio, VoiceEngine.SAMPLE_RATE) if live_stt.enabled() else None
            text = live if live else (self.engine._transcribe_array(audio).get("text") or "")
            text = _collapse_loops(text.strip())
            print(f"[voice] conversation heard: {text[:80]!r} (live={bool(live)})", flush=True)
            if not text:
                return
            vt.join(timeout=2)
            who = vbox.get("res")
            if who and who.get("verdict") == "not_me":
                print(f"[voice] ignored a voice that isn't the user's (score {who.get('score')}): {text[:60]}", flush=True)
                self._measure_only(who, text)
                return
            if not self._live_voice(who, text):
                return
            m = WAKE_RE.match(text)
            if m:
                if self.on_wake:
                    self.on_wake()
                text = text[m.end():].strip()
                if not text:
                    return
            self._emit(speaker.apply_corrections(text), who)
            return
        text = self._transcribe(audio, fast_model)
        if not text:
            return
        m = WAKE_RE.match(text)
        if not m and not awaiting:
            if not getattr(settings, "replay_calibrated", False):
                vt.join(timeout=2)
                self._measure_only(vbox.get("res"), text)  # while tuning: measure every voice, not only "היי מירי"
            return
        vt.join(timeout=2)
        who = vbox.get("res")
        if who and who.get("verdict") == "not_me":
            print(f"[voice] ignored a voice that isn't the user's (score {who.get('score')}): {text[:60]}")
            self._measure_only(who, text)
            return  # the TV, someone else in the room, Miri herself — not him
        if not self._live_voice(who, text):
            return
        if awaiting and not m:
            # A yes/no/correction while Miri is waiting needs no wake word; re-transcribe accurately.
            accurate = speaker.apply_corrections(self.engine._transcribe_array(audio).get("text") or text)
            self._emit(accurate, who)
            return
        rest = speaker.apply_corrections(text[m.end():].strip())
        if self.on_wake:
            self.on_wake()  # eyes up right away — before any slower work
        if len(rest.split()) >= 2:
            if NEEDS_ACCURACY_RE.search(rest):
                accurate = speaker.apply_corrections(self.engine._transcribe_array(audio).get("text") or text)
                m2 = WAKE_RE.match(accurate)
                rest = accurate[m2.end():].strip() if m2 else rest
            self._emit(rest, who)
            return
        # Only the wake word: chime, then listen for the command.
        VoiceEngine.chime("Pop")
        vt.join(timeout=1)
        wake_who = vbox.get("res")
        # start on the first words only when the wake word was clearly his voice (a TV can't make Miri act)
        partial = self.on_partial if (self.on_partial and wake_who and wake_who.get("verdict") == "me") else None
        rec = self.engine.record_until_silence(max_seconds=15, silence_seconds=1.2, source="wake", on_partial=partial)
        if rec.get("ok") and rec.get("text"):
            # judge the voice on wake word + command together: "היי מירי" alone is too short to be sure
            both = speaker.public(speaker.verify(np.concatenate([audio, rec["audio"]]))) if rec.get("audio") is not None else rec.get("speaker")
            if both:
                both["source"] = "wake"
            if both and both.get("verdict") == "not_me":
                print(f"[voice] ignored a command in a voice that isn't the user's (score {both.get('score')})")
                if partial and self.on_final:
                    self.on_final("", {"verdict": "not_me"})  # stop whatever started on the first words
                return
            if partial and self.on_final and self.on_final(rec["text"], both or rec.get("speaker")):
                return
            self._emit(rec["text"], both or rec.get("speaker"))
