"""Miri knows her user's voice: on-device speaker verification + personal pronunciation memory.

Everything runs on the Mac. No audio or voice print leaves it.

  model   CAM++ (3D-Speaker, VoxCeleb), 29 MB ONNX via sherpa-onnx, ~65 ms per utterance on an M1 CPU,
          with Silero VAD (0.6 MB) to cut silence and noise before the voice print is taken.
  why     measured on this Mac (20 voices, near + simulated far-field, see README):
            near-only enrollment          → misses 44% of far commands at 1% false accepts
            + enrollment augmentation     → misses 3.6%   (room echo + noise added to the user's own samples)
          AS-norm and top-k scoring were tried and were worse here; ERes2NetV2 was as good but 6× slower.

How Miri learns the voice:
  1. Guided enrollment (~2 min, `voice_enroll` / `python3 -m core.speaker enroll`): sentences read near the Mac,
     then a few from across the room. Each is also augmented with simulated rooms and noise.
  2. Or by itself: before there is a profile, utterances spoken with the hotkey (the user is at the Mac) are
     collected; once 10 of them agree with each other the profile is created automatically.
  3. Keeps learning: confident, long commands join an adaptive pool (new rooms, distance, a cold...).
     Voices that are clearly not the user (TV, family, Miri herself) join a negatives pool and sharpen rejection.

Decision per utterance, with thresholds calibrated for THIS user against a local cohort of other voices
(macOS voices incl. Miri's own Carmit + learned negatives), per duration bucket (short audio is less sure):
  me      → act normally
  unsure  → harmless actions run; anything that changes something needs an explicit confirmation
  not_me  → ignored (and learned as "not him")

Pronunciation: the enrollment sentences have known text, so every mishearing of the user's way of speaking is
recorded; repeated ones become automatic corrections, and the words he uses become Whisper's prompt.
The (audio, text) pairs are kept locally as a dataset for a future on-device Whisper LoRA.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import tempfile
import threading
import time
import wave
from pathlib import Path
from typing import Any, Callable

import numpy as np

from config import DATA_DIR

SR = 16000
VOICE_DIR = DATA_DIR / "voice"
MODELS_DIR = Path(os.getenv("MIRI_VOICE_MODELS", str(Path.home() / ".miri" / "voice" / "models")))
EMB_MODEL = MODELS_DIR / "3dspeaker_speech_campplus_sv_en_voxceleb_16k.onnx"
VAD_MODEL = MODELS_DIR / "silero_vad.onnx"
PROFILE_NPZ = VOICE_DIR / "profile.npz"
PROFILE_JSON = VOICE_DIR / "profile.json"
COHORT_NPZ = VOICE_DIR / "cohort.npz"
SAMPLES_DIR = VOICE_DIR / "samples"
LEXICON_JSON = VOICE_DIR / "lexicon.json"
MODEL_URLS = {
    EMB_MODEL.name: "https://github.com/k2-fsa/sherpa-onnx/releases/download/speaker-recongition-models/" + EMB_MODEL.name,
    VAD_MODEL.name: "https://github.com/k2-fsa/sherpa-onnx/releases/download/asr-models/silero_vad.onnx",
}

POOL_CAP = 60          # adaptive "me" samples
NEG_CAP = 300          # learned "not me" samples
AUTO_ENROLL_N = 10     # agreeing hotkey utterances needed to create a profile by itself
MIN_LEARN_S = 1.5      # only learn from utterances with this much speech
BUCKETS = ((0.0, 1.2, "short"), (1.2, 2.0, "mid"), (2.0, 1e9, "long"))

ENROLL_NEAR = [
    "מירי, תפתחי לי את התיקייה של ההורדות",
    "תזכירי לי מחר בשמונה בבוקר להתקשר לבנק",
    "מה מזג האוויר היום בירושלים, ומה צפוי בסוף השבוע",
    "תשלחי הודעה שאני מאחר בעשר דקות, ותגידי שיתחילו בלעדיי",
    "תגבירי את הווליום, תשימי שיר רגוע, ואחר כך תשתיקי את ההתראות",
    "Miri, open Chrome and search for the latest news about artificial intelligence",
    "כן, אני מאשר. לא, תבטלי את זה. עצרי רגע",
    "שבע, שמונה, תשע, עשר. אחת עשרה, שתים עשרה. שלושים וחמש אחוז",
]
ENROLL_FAR = [
    "היי מירי, כמה סוללה נשארה לי במחשב",
    "מירי, תפתחי את הפרויקט האחרון שעבדתי עליו",
    "היי מירי, תעצרי את המוזיקה",
    "מירי, מה השעה עכשיו ומה יש לי ביומן היום",
]

COHORT_VOICES = ["Carmit", "Samantha", "Daniel", "Fred", "Kathy", "Ralph", "Albert", "Junior", "Majed", "Milena", "Thomas",
                 "Amélie", "Eddy", "Flo", "Grandma", "Grandpa", "Reed", "Rocko", "Sandy", "Shelley"]
COHORT_TEXT_HE = ["מירי, תפתחי לי את התיקייה של ההורדות בבקשה", "תשלחי לאבא הודעה שאני מגיע בעוד חצי שעה",
                  "היי מירי, כמה סוללה נשארה", "כן, אני מאשר"]
COHORT_TEXT_EN = ["Miri please open my downloads folder right now", "Send a message to dad that I will arrive soon",
                  "Hey Miri how much battery is left", "Yes I approve"]

_lock = threading.RLock()


# ------------------------------------------------------------------------------------------------ models

def available() -> bool:
    if not (EMB_MODEL.exists() and VAD_MODEL.exists()):
        return False
    try:
        import sherpa_onnx  # noqa: F401
        return True
    except Exception:
        return False


def install_models() -> dict[str, Any]:
    """Fetch the two small models (~30 MB) once. Needs network; nothing else is ever downloaded."""
    MODELS_DIR.mkdir(parents=True, exist_ok=True)
    for name, url in MODEL_URLS.items():
        dst = MODELS_DIR / name
        if dst.exists():
            continue
        r = subprocess.run(["curl", "-sfL", "-o", str(dst), url], timeout=300)
        if r.returncode != 0:
            return {"ok": False, "error": f"הורדת {name} נכשלה"}
    return {"ok": True}


_extractor: Any = None


def _get_extractor() -> Any:
    global _extractor
    if _extractor is None:
        import sherpa_onnx
        cfg = sherpa_onnx.SpeakerEmbeddingExtractorConfig(model=str(EMB_MODEL), num_threads=2)
        _extractor = sherpa_onnx.SpeakerEmbeddingExtractor(cfg)
    return _extractor


def speech_only(audio: np.ndarray) -> np.ndarray:
    """Keep only the speech (Silero VAD): silence and room noise blur a voice print, especially from afar."""
    import sherpa_onnx
    cfg = sherpa_onnx.VadModelConfig()
    cfg.silero_vad.model = str(VAD_MODEL)
    cfg.silero_vad.min_silence_duration = 0.2
    cfg.silero_vad.min_speech_duration = 0.1
    cfg.silero_vad.threshold = 0.4
    cfg.sample_rate = SR
    vad = sherpa_onnx.VoiceActivityDetector(cfg, buffer_size_in_seconds=60)
    win = cfg.silero_vad.window_size
    a = np.asarray(audio, dtype=np.float32).flatten()
    peak = float(np.max(np.abs(a))) if a.size else 0.0
    if 0 < peak < 0.1:  # far/quiet speech: normalise so the VAD can hear it
        a = a * (0.3 / peak)
    for i in range(0, len(a) - win + 1, win):
        vad.accept_waveform(a[i:i + win])
    vad.flush()
    parts = []
    while not vad.empty():
        parts.append(np.array(vad.front.samples, dtype=np.float32))
        vad.pop()
    out = np.concatenate(parts) if parts else np.zeros(0, dtype=np.float32)
    return out if len(out) >= int(0.3 * SR) else a  # VAD found ~nothing: fall back to the raw audio


def embed(audio: np.ndarray, trim: bool = True) -> tuple[np.ndarray, float]:
    """(unit-length voice print, seconds of speech used)."""
    a = speech_only(audio) if trim else np.asarray(audio, dtype=np.float32).flatten()
    with _lock:
        ex = _get_extractor()
        st = ex.create_stream()
        st.accept_waveform(SR, a)
        st.input_finished()
        e = np.array(ex.compute(st), dtype=np.float32)
    return e / (np.linalg.norm(e) + 1e-9), len(a) / SR


# ------------------------------------------------------------------------------------------------ augmentation

def _rir(rng: np.random.Generator, rt60: float) -> np.ndarray:
    n = int(rt60 * SR)
    t = np.arange(n) / SR
    h = rng.standard_normal(n) * np.exp(-6.9 * t / rt60)
    h[0] = 1.0
    return (h / np.abs(h).sum() * 3).astype(np.float32)


def far_field(audio: np.ndarray, snr_db: float, rt60: float, seed: int = 0) -> np.ndarray:
    """Simulate the same words said across a room: reverberation, distance loss, background noise."""
    from scipy.signal import fftconvolve
    rng = np.random.default_rng(seed)
    y = fftconvolve(audio, _rir(rng, rt60))[: len(audio)] * 0.25
    noise = np.convolve(rng.standard_normal(len(y)), np.ones(8) / 8, "same")
    p = float(np.mean(y ** 2)) + 1e-12
    noise *= np.sqrt(p / (10 ** (snr_db / 10)) / (np.mean(noise ** 2) + 1e-12))
    return (y + noise).astype(np.float32)


AUG_CONDITIONS = ((20, 0.3), (12, 0.5), (8, 0.8))  # (SNR dB, RT60 s): small room, living room, big echoey room


# ------------------------------------------------------------------------------------------------ storage

def _save_wav(path: Path, audio: np.ndarray) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    pcm = (np.clip(audio, -1, 1) * 32767).astype(np.int16)
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(SR)
        w.writeframes(pcm.tobytes())


def _load_wav(path: Path) -> np.ndarray:
    with wave.open(str(path)) as w:
        return np.frombuffer(w.readframes(w.getnframes()), np.int16).astype(np.float32) / 32768


def _bucket(dur: float) -> str:
    return next(name for lo, hi, name in BUCKETS if lo <= dur < hi)


def _EMPTY() -> np.ndarray:
    return np.zeros((0, 0), np.float32)


def _push(arr: np.ndarray, row: np.ndarray, cap: int) -> np.ndarray:
    """Append one row (any embedding size), keep the newest `cap`."""
    row = np.asarray(row, np.float32)[None, :]
    if arr.size == 0 or arr.shape[1] != row.shape[1]:
        return row
    return np.vstack([arr, row])[-cap:]


def _unit(v: np.ndarray) -> np.ndarray:
    return v / (np.linalg.norm(v) + 1e-9)


# ------------------------------------------------------------------------------------------------ cohort

def build_cohort(progress: Callable[[str], None] | None = None) -> np.ndarray:
    """Voice prints of OTHER voices, made locally with macOS `say` (incl. Miri's own voice), near and far.

    Returns an array of rows [embedding..., duration]. Cached in cohort.npz.
    """
    if COHORT_NPZ.exists():
        return np.load(COHORT_NPZ)["rows"]
    installed = subprocess.run(["say", "-v", "?"], capture_output=True, text=True).stdout
    names = []
    for v in COHORT_VOICES:
        m = re.search(r"^(" + re.escape(v) + r"(?: \([^\n]*?\)\))?)\s{2,}", installed, re.M)
        if m:
            names.append(m.group(1).strip())
    rows = []
    tmp = Path(tempfile.mkdtemp(prefix="miri-cohort-"))
    for i, name in enumerate(names):
        if progress:
            progress(f"קולות השוואה {i + 1}/{len(names)}")
        texts = COHORT_TEXT_HE if name.startswith("Carmit") else COHORT_TEXT_EN
        for j, text in enumerate(texts):
            f = tmp / f"{i}_{j}.wav"
            subprocess.run(["say", "-v", name, "-o", str(f), "--data-format=LEI16@16000", text], capture_output=True, timeout=60)
            if not f.exists():
                continue
            a = _load_wav(f)
            for variant in (a, far_field(a, 10, 0.6, seed=i * 10 + j)):
                e, d = embed(variant)
                rows.append(np.append(e, d))
                if d > 1.4:  # short versions too: "כן" is short
                    e2, d2 = embed(speech_only(variant)[: int(1.0 * SR)], trim=False)
                    rows.append(np.append(e2, d2))
    for f in tmp.glob("*.wav"):
        f.unlink()
    tmp.rmdir()
    arr = np.array(rows, dtype=np.float32)
    VOICE_DIR.mkdir(parents=True, exist_ok=True)
    np.savez_compressed(COHORT_NPZ, rows=arr)
    return arr


# ------------------------------------------------------------------------------------------------ the voice print

class VoicePrint:
    """The user's voice profile: enrollment + adaptive pool + negatives + calibrated thresholds."""

    def __init__(self) -> None:
        self.enroll = _EMPTY()    # raw + augmented enrollment prints
        self.pool = _EMPTY()      # learned from confident everyday use
        self.neg = _EMPTY()       # learned "not him" (+ duration column)
        self.pending = _EMPTY()   # pre-profile hotkey utterances (auto-enroll)
        self.meta: dict[str, Any] = {}
        self.centroid: np.ndarray | None = None
        self._load()

    # ---- persistence

    def _load(self) -> None:
        try:
            if PROFILE_NPZ.exists():
                z = np.load(PROFILE_NPZ)
                for k in ("enroll", "pool", "neg", "pending"):
                    if k in z:
                        setattr(self, k, z[k].astype(np.float32))
            if PROFILE_JSON.exists():
                self.meta = json.loads(PROFILE_JSON.read_text(encoding="utf-8"))
        except Exception as e:
            print(f"[speaker] profile unreadable, starting fresh: {e}", file=sys.stderr)
        self._recentre()

    def _save(self) -> None:
        VOICE_DIR.mkdir(parents=True, exist_ok=True)
        tmp = PROFILE_NPZ.with_name("profile.tmp.npz")
        np.savez_compressed(tmp, enroll=self.enroll, pool=self.pool, neg=self.neg, pending=self.pending)
        os.replace(tmp, PROFILE_NPZ)
        PROFILE_JSON.write_text(json.dumps(self.meta, ensure_ascii=False, indent=1), encoding="utf-8")

    def _recentre(self) -> None:
        if len(self.enroll):
            # enrollment anchors the identity; the pool can move it at most ~1/3 (resists slow drift/poisoning)
            c = self.enroll.mean(0)
            if len(self.pool):
                c = 0.67 * _unit(c) + 0.33 * _unit(self.pool.mean(0))
            self.centroid = _unit(c)
        else:
            self.centroid = None

    @property
    def enrolled(self) -> bool:
        return self.centroid is not None and bool(self.meta.get("thresholds"))

    # ---- enrollment

    def enroll_samples(self, samples: list[dict[str, Any]], progress: Callable[[str], None] | None = None) -> dict[str, Any]:
        """samples: [{"audio": np.ndarray, "cond": "near"|"far", "expected": str, "heard": str}]"""
        raw, rows = [], []
        stamp = time.strftime("%Y%m%d-%H%M%S")
        for i, s in enumerate(samples):
            a = np.asarray(s["audio"], np.float32).flatten()
            e, d = embed(a)
            if d < 0.8:
                continue
            raw.append(e)
            rows.append(e)
            if s.get("cond", "near") == "near":  # near samples also stand in for the far rooms we haven't heard yet
                for k, (snr, rt) in enumerate(AUG_CONDITIONS):
                    rows.append(embed(far_field(a, snr, rt, seed=i * 7 + k))[0])
            wav = SAMPLES_DIR / f"enroll-{stamp}-{i:02d}-{s.get('cond', 'near')}.wav"
            _save_wav(wav, a)
            if s.get("expected"):
                record_pronunciation(str(s["expected"]), str(s.get("heard", "")), wav)
        if len(raw) < 4:
            return {"ok": False, "error": "לא נקלט מספיק דיבור ברור — צריך לפחות 4 משפטים"}
        # drop samples that don't sound like the rest (someone else spoke, a cough, the TV)
        r = np.array(raw)
        c = _unit(r.mean(0))
        consistent = (r @ c) >= 0.45
        if consistent.sum() < 4:
            return {"ok": False, "error": "המשפטים לא נשמעים כמו אותו דובר — אולי היה רעש או מישהו אחר דיבר"}
        self.enroll = np.array(rows, np.float32)
        self.pool = _EMPTY()
        self.pending = _EMPTY()
        self.meta.update({"enrolled_at": time.time(), "model": EMB_MODEL.name, "n_raw": int(len(raw)),
                          "n_far": int(sum(1 for s in samples if s.get("cond") == "far"))})
        self._recentre()
        cal = self.calibrate(progress)
        self._save()
        return {"ok": True, "samples": int(len(raw)), "calibration": cal}

    def calibrate(self, progress: Callable[[str], None] | None = None) -> dict[str, Any]:
        """Per-duration thresholds for THIS user: his own held-out samples vs. other voices."""
        if self.centroid is None:
            return {}
        cohort = build_cohort(progress)
        imp_rows = np.vstack([cohort, self.neg]) if len(self.neg) else cohort
        gen: dict[str, list[float]] = {b[2]: [] for b in BUCKETS}
        imp: dict[str, list[float]] = {b[2]: [] for b in BUCKETS}
        # genuine scores: each enrollment WAV (plus a short cut and a far version) vs. a centroid built without it
        wavs = sorted(SAMPLES_DIR.glob("enroll-*.wav"))[-16:]
        for i, w in enumerate(wavs):
            a = _load_wav(w)
            sp = speech_only(a)
            for variant in (sp, sp[: int(1.0 * SR)], sp[: int(1.6 * SR)], far_field(sp, 10, 0.6, seed=99 + i)):
                e, d = embed(variant, trim=False)
                loo = _unit(self.enroll.sum(0) - e) if len(self.enroll) > 3 else self.centroid  # ~leave-one-out
                gen[_bucket(d)].append(float(loo @ e))
        for row in imp_rows:
            imp[_bucket(float(row[-1]))].append(float(self.centroid @ row[:-1]))
        thresholds = {}
        for _lo, _hi, b in BUCKETS:
            g = np.array(gen[b] or gen["long"] or [0.6])
            n = np.array(imp[b] or imp["long"] or [0.2])
            accept = float(np.clip(np.quantile(n, 0.995) + 0.02, 0.30, 0.85))
            reject = float(min(accept - 0.05, max(np.quantile(n, 0.95), 0.5 * (float(n.mean()) + float(np.quantile(g, 0.05))))))
            thresholds[b] = {"accept": round(accept, 3), "reject": round(reject, 3),
                             "frr_est": round(float((g < accept).mean()), 3), "n_gen": int(len(g)), "n_imp": int(len(n))}
        self.meta["thresholds"] = thresholds
        self.meta["calibrated_at"] = time.time()
        return thresholds

    # ---- verification

    def verify(self, audio: np.ndarray) -> dict[str, Any]:
        t0 = time.perf_counter()
        e, dur = embed(audio)
        out = self.score(e, dur)
        out["ms"] = int((time.perf_counter() - t0) * 1000)
        out["_emb"] = e
        return out

    def score(self, e: np.ndarray, dur: float) -> dict[str, Any]:
        if not self.enrolled:
            return {"verdict": "unknown", "enrolled": False, "duration": round(dur, 2)}
        s = float(self.centroid @ e)
        th = self.meta["thresholds"][_bucket(dur)]
        # known others (TV, family, Miri's own voice): sounding closer to one of them than to him counts against
        others = self._others()
        if len(others):
            closest_other = float(np.max(others @ e))
            if closest_other > s + 0.1 and s < th["accept"] + 0.1:
                return {"verdict": "not_me", "score": round(s, 3), "other": round(closest_other, 3), "duration": round(dur, 2), "enrolled": True}
        if dur < 0.8:
            # "כן" / "לא" are too short to be sure either way: never "me", "not_me" only when clearly someone else
            verdict = "not_me" if s < 0.25 else "unsure"
        else:
            verdict = "me" if s >= th["accept"] else ("not_me" if s < th["reject"] else "unsure")
        return {"verdict": verdict, "score": round(s, 3), "accept": th["accept"], "reject": th["reject"], "duration": round(dur, 2), "enrolled": True}

    def _others(self) -> np.ndarray:
        if getattr(self, "_others_cache", None) is None or self._others_n != len(self.neg):
            rows = [self.neg[:, :-1]] if len(self.neg) else []
            if COHORT_NPZ.exists():
                coh = np.load(COHORT_NPZ)["rows"]
                rows.append(coh[coh[:, -1] >= 1.2][:, :-1])  # full-length cohort prints only
            rows = [r for r in rows if r.size]
            self._others_cache = np.vstack(rows).astype(np.float32) if rows else _EMPTY()
            self._others_n = len(self.neg)
        return self._others_cache

    # ---- learning from use

    def learn(self, result: dict[str, Any], source: str) -> str:
        """Feed back one verified utterance. source: hotkey (user at the Mac) | wake | reply."""
        e = result.get("_emb")
        dur = float(result.get("duration", 0))
        if e is None or dur < MIN_LEARN_S:
            return ""
        with _lock:
            if not self.enrolled:
                if source != "hotkey":
                    return ""
                self.pending = _push(self.pending, e, 30)
                if len(self.pending) >= AUTO_ENROLL_N:
                    c = _unit(self.pending.mean(0))
                    keep = self.pending[(self.pending @ c) >= 0.5]
                    if len(keep) >= AUTO_ENROLL_N - 2:
                        self.enroll = keep.astype(np.float32)
                        self.meta.update({"enrolled_at": time.time(), "model": EMB_MODEL.name, "auto": True, "n_raw": int(len(keep))})
                        self._recentre()
                        self.pending = _EMPTY()
                        self._save()
                        self._calibrate_bg()
                        return "auto_enrolled"
                self._save()
                return "pending"
            v, s = result.get("verdict"), float(result.get("score", 0))
            th = self.meta["thresholds"][_bucket(dur)]
            if v == "me" and s >= th["accept"] + 0.05:
                self.pool = _push(self.pool, e, POOL_CAP)
                self._recentre()
                n = int(self.meta.get("learned", 0)) + 1
                self.meta["learned"] = n
                if n % 20 == 0:
                    self._calibrate_bg()
                self._save()
                return "learned_me"
            if v == "not_me" and s < th["reject"] - 0.05 and source != "hotkey":
                self.neg = _push(self.neg, np.append(e, dur), NEG_CAP)
                n = int(self.meta.get("learned_neg", 0)) + 1
                self.meta["learned_neg"] = n
                if n % 25 == 0:
                    self._calibrate_bg()
                self._save()
                return "learned_other"
        return ""

    def _calibrate_bg(self) -> None:
        """Recalibrate off the audio path: verification keeps answering in ~70 ms meanwhile."""
        def _run() -> None:
            try:
                self.calibrate()
                with _lock:
                    self._save()
            except Exception as e:
                print(f"[speaker] calibration failed: {e}", file=sys.stderr)
        threading.Thread(target=_run, daemon=True, name="voice-calibrate").start()

    def status(self) -> dict[str, Any]:
        return {"enrolled": self.enrolled, "auto": bool(self.meta.get("auto")), "enrolled_at": self.meta.get("enrolled_at"),
                "samples": int(self.meta.get("n_raw", 0)), "far_samples": int(self.meta.get("n_far", 0)),
                "learned_me": int(len(self.pool)), "learned_others": int(len(self.neg)), "pending": int(len(self.pending)),
                "thresholds": self.meta.get("thresholds", {})}

    def reset(self) -> dict[str, Any]:
        with _lock:
            for p in (PROFILE_NPZ, PROFILE_JSON):
                if p.exists():
                    p.unlink()
            for w in SAMPLES_DIR.glob("*.wav"):
                w.unlink()
            self.__init__()
        return {"ok": True, "stdout": "מחקתי את טביעת הקול והדגימות"}


_vp: VoicePrint | None = None


def voiceprint() -> VoicePrint:
    global _vp
    with _lock:
        if _vp is None:
            _vp = VoicePrint()
        return _vp


def verify(audio: np.ndarray | None) -> dict[str, Any] | None:
    """Safe wrapper for the voice pipeline: None when the feature is unavailable or the audio is unusable."""
    if audio is None or not available() or os.getenv("MIRI_SPEAKER", "1") != "1":
        return None
    try:
        a = np.asarray(audio, np.float32).flatten()
        if len(a) < int(0.3 * SR):
            return None
        return voiceprint().verify(a)
    except Exception as e:
        print(f"[speaker] verify failed: {str(e)[:200]}", file=sys.stderr)
        return None


def public(result: dict[str, Any] | None) -> dict[str, Any] | None:
    """The verdict without the raw voice print (for events, logs and the agent)."""
    return None if result is None else {k: v for k, v in result.items() if not k.startswith("_")}


# ------------------------------------------------------------------------------------------------ pronunciation

_HEB_FINALS = str.maketrans("ךםןףץ", "כמנפצ")


def _words(text: str) -> list[str]:
    return [w.translate(_HEB_FINALS) for w in re.findall(r"[֐-׿A-Za-z0-9']+", text.lower())]


def _load_lexicon() -> dict[str, Any]:
    try:
        return json.loads(LEXICON_JSON.read_text(encoding="utf-8"))
    except Exception:
        return {"pairs": [], "fix": {}, "vocab": {}}


def _save_lexicon(lx: dict[str, Any]) -> None:
    VOICE_DIR.mkdir(parents=True, exist_ok=True)
    LEXICON_JSON.write_text(json.dumps(lx, ensure_ascii=False, indent=1), encoding="utf-8")


def record_pronunciation(expected: str, heard: str, wav: Path | None = None) -> None:
    """Known text vs. what Whisper heard: learn this speaker's systematic mishearings."""
    import difflib
    lx = _load_lexicon()
    lx["pairs"] = (lx.get("pairs", []) + [{"expected": expected, "heard": heard, "wav": str(wav or ""), "ts": time.time()}])[-500:]
    exp_w, heard_w = _words(expected), _words(heard)
    sm = difflib.SequenceMatcher(a=heard_w, b=exp_w)
    for tag, i1, i2, j1, j2 in sm.get_opcodes():
        if tag == "replace" and (i2 - i1) == (j2 - j1) == 1:
            h, m = heard_w[i1], exp_w[j1]
            if difflib.SequenceMatcher(a=h, b=m).ratio() >= 0.5:  # a mishearing, not a different word
                key = f"{h}→{m}"
                lx.setdefault("counts", {})[key] = lx.get("counts", {}).get(key, 0) + 1
                if lx["counts"][key] >= 2:  # seen twice → it's how he says it, fix it from now on
                    lx.setdefault("fix", {})[h] = m
                    lx.setdefault("vocab", {})[m] = lx.get("vocab", {}).get(m, 0) + 1
    _save_lexicon(lx)
    _fix_cache.clear()


def teach_word(heard: str, meant: str) -> dict[str, Any]:
    """The user (or Miri, noticing) says: when you hear X, I mean Y."""
    heard, meant = heard.strip().lower(), meant.strip()
    if not heard or not meant:
        return {"ok": False, "error": "חסר מה נשמע ומה הכוונה"}
    lx = _load_lexicon()
    lx.setdefault("fix", {})[heard] = meant
    lx.setdefault("vocab", {})[meant.lower()] = lx.get("vocab", {}).get(meant.lower(), 0) + 3
    _save_lexicon(lx)
    _fix_cache.clear()
    return {"ok": True, "stdout": f"מעכשיו כשאשמע '{heard}' אבין '{meant}'"}


_fix_cache: dict[str, Any] = {}


def apply_corrections(text: str) -> str:
    """Rewrite known personal mishearings in a transcript (whole words / phrases only)."""
    if not text:
        return text
    if "fix" not in _fix_cache or time.time() - _fix_cache.get("t", 0) > 30:
        _fix_cache["fix"] = _load_lexicon().get("fix", {})
        _fix_cache["t"] = time.time()
    fix: dict[str, str] = _fix_cache["fix"]
    for heard, meant in sorted(fix.items(), key=lambda kv: -len(kv[0])):
        text = re.sub(r"(?<![֐-׿A-Za-z0-9])" + re.escape(heard) + r"(?![֐-׿A-Za-z0-9])", meant, text, flags=re.I)
    return text


def personal_prompt(base: str, max_chars: int = 320) -> str:
    """Whisper's initial prompt + the words this user actually uses (names, projects, his corrections)."""
    lx = _load_lexicon()
    words = [w for w, _ in sorted(lx.get("vocab", {}).items(), key=lambda kv: -kv[1]) if len(w) > 2]
    fixes = list(lx.get("fix", {}).values())
    extra = []
    for w in fixes + words:
        if w not in extra and w not in base:
            extra.append(w)
    out = base
    for w in extra:
        if len(out) + len(w) + 2 > max_chars:
            break
        out += " " + w + ","
    return out.rstrip(",")


# ------------------------------------------------------------------------------------------------ guided enrollment

def run_enrollment(speak: Callable[[str], None], record: Callable[[float], dict[str, Any]],
                   progress: Callable[[str], None] | None = None) -> dict[str, Any]:
    """~2 minutes: near sentences at the Mac, then a few from across the room.

    speak(text) must block until spoken; record(max_s) returns {"ok","text","audio"} (record_until_silence).
    """
    if not available():
        r = install_models()
        if not r.get("ok") or not available():
            return {"ok": False, "error": "מודל זיהוי הקול לא מותקן (pip install sherpa-onnx)"}
    samples: list[dict[str, Any]] = []
    speak("נלמד את הקול שלך. אגיד משפט, ואתה תחזור עליו בקול רגיל. קודם מקרוב, ליד המחשב.")

    def take(sentence: str, cond: str) -> None:
        for _attempt in range(2):
            speak(f"תגיד: {sentence}")
            rec = record(14.0)
            a = rec.get("audio")
            if a is not None and len(a) > SR:
                samples.append({"audio": a, "cond": cond, "expected": sentence, "heard": rec.get("text", "")})
                return
            speak("לא שמעתי טוב, עוד פעם.")

    for i, s in enumerate(ENROLL_NEAR):
        if progress:
            progress(f"מקרוב {i + 1}/{len(ENROLL_NEAR)}")
        take(s, "near")
    speak("מצוין. עכשיו תתרחק לצד השני של החדר, שלושה ארבעה מטרים, ותדבר כמו שאתה מדבר אליי מרחוק.")
    time.sleep(4)
    for i, s in enumerate(ENROLL_FAR):
        if progress:
            progress(f"מרחוק {i + 1}/{len(ENROLL_FAR)}")
        take(s, "far")
    speak("רגע, אני לומדת את הקול שלך.")
    res = voiceprint().enroll_samples(samples, progress)
    if res.get("ok"):
        frr = res["calibration"].get("long", {}).get("frr_est", 0)
        speak("זהו, למדתי את הקול שלך. מעכשיו אגיב רק לך, ואמשיך ללמוד אותך תוך כדי שנדבר.")
        res["stdout"] = f"נלמדו {res['samples']} משפטים; הערכת החמצה במשפט ארוך: {frr * 100:.0f}%"
    else:
        speak("לא הצלחתי ללמוד מספיק טוב. " + res.get("error", ""))
    return res


# ------------------------------------------------------------------------------------------------ CLI

def _cli() -> None:
    args = sys.argv[1:]
    cmd = args[0] if args else "status"
    if cmd == "status":
        print(json.dumps(voiceprint().status(), ensure_ascii=False, indent=1))
    elif cmd == "install":
        print(install_models())
    elif cmd == "reset":
        print(voiceprint().reset())
    elif cmd == "cohort":
        print(build_cohort(print).shape)
    elif cmd in ("enroll", "test"):
        from core.voice import VoiceEngine
        v = VoiceEngine()

        def speak(t: str) -> None:
            print("מירי:", t)
            v.speak(t, wait=True)

        def record(max_s: float) -> dict[str, Any]:
            r = v.record_until_silence(max_seconds=max_s, silence_seconds=1.0)
            print("   נשמע:", r.get("text", ""), "|", public(r.get("speaker")))
            return r

        if cmd == "enroll":
            print(json.dumps({k: v for k, v in run_enrollment(speak, record, print).items()}, ensure_ascii=False, indent=1, default=str))
        else:
            print("דבר (Ctrl+C ליציאה). כל משפט יקבל ציון: me / unsure / not_me")
            while True:
                record(10.0)
    else:
        print(__doc__)


if __name__ == "__main__":
    _cli()
