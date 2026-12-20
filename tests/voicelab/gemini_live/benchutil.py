import re, subprocess, tempfile, unicodedata, wave
from pathlib import Path
import numpy as np
WAKE_RE = re.compile(r"^\s*(?:היי|הי|הַי|hey|hi)?[\s,]*(?:מירי|מירה|מיר|מרי|מראי|מירהי|מיירי|miri|mary|meery)[\s,.!?]*", re.IGNORECASE)

def load_audio(path: Path) -> np.ndarray:
    with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as f:
        wav = f.name
    try:
        subprocess.run(["afconvert", str(path), "-o", wav, "-f", "WAVE", "-d", "LEI16@16000", "-c", "1"], check=True, capture_output=True)
        with wave.open(wav) as w:
            return np.frombuffer(w.readframes(w.getnframes()), np.int16).astype(np.float32) / 32768.0
    finally:
        Path(wav).unlink(missing_ok=True)


def norm(t: str) -> str:
    t = unicodedata.normalize("NFD", t)
    t = "".join(c for c in t if not ("֑" <= c <= "ׇ"))  # niqqud / cantillation
    t = WAKE_RE.sub("", t.strip())
    t = re.sub(r"[^\w\s]", " ", t.lower().replace("'", "").replace("״", "").replace("׳", ""))
    return " ".join(t.translate(str.maketrans("ךםןףץ", "כמנפצ")).split())


def _lev(a: list | str, b: list | str) -> int:
    prev = list(range(len(b) + 1))
    for i, x in enumerate(a, 1):
        cur = [i]
        for j, y in enumerate(b, 1):
            cur.append(min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (x != y)))
        prev = cur
    return prev[-1]


def error_rates(expected: str, heard: str) -> tuple[float, float]:
    e, h = norm(expected), norm(heard)
    cer = _lev(e, h) / max(1, len(e))
    wer = _lev(e.split(), h.split()) / max(1, len(e.split()))
    return round(cer, 3), round(wer, 3)


