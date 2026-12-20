"""Replay the voice-lab recordings through Miri: Whisper → speaker check → brain (all tools stubbed) → report.

    python3 tests/voicelab/run.py                     every recording, all conditions
    python3 tests/voicelab/run.py --stt-only          only transcription + speaker check (free, no LLM calls)
    python3 tests/voicelab/run.py --cond far --cat "מערכת" --only 07-01,07-02 --limit 20 --parallel 3
    python3 tests/voicelab/run.py --compare           also run the brain on the *written* sentence, to tell
                                                      hearing mistakes apart from understanding mistakes

Nothing touches the Mac: tools are stubbed (tests/probe.py), memory and the voice profile live in a throw-away
copy, so test recordings never teach the real voice print. Output: ~/.miri/voicelab/runs/<time>/report.html
"""

from __future__ import annotations

import argparse
import html
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import unicodedata
import wave
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))  # tests/ → import probe
REAL = Path.home() / ".miri"
LAB = Path(os.getenv("MIRI_VOICELAB", str(REAL / "voicelab")))
REC = LAB / "recordings"

import probe  # noqa: E402  (sets a sandbox MIRI_HOME, stubs tools)
from config import DATA_DIR  # noqa: E402  (= the sandbox)

# The real voice profile, copied: verification uses it, but anything learned stays in the sandbox.
_vd = DATA_DIR / "voice"
_vd.mkdir(parents=True, exist_ok=True)
for name in ("profile.npz", "profile.json", "cohort.npz", "lexicon.json"):
    if (REAL / "voice" / name).exists():
        shutil.copy(REAL / "voice" / name, _vd / name)
if (REAL / "voice" / "models").exists() and not (_vd / "models").exists():
    (_vd / "models").symlink_to(REAL / "voice" / "models")

from core.voice import WAKE_RE, VoiceEngine, classify_confirmation  # noqa: E402

NON_ACTION = {"finish", "ask_user", "propose_plan", "notify", "memory_recall", "atlas_search"}


# ------------------------------------------------------------------------------------------------ audio + text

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


# ------------------------------------------------------------------------------------------------ judging

def judge(expect: dict, r: dict) -> tuple[str, str]:
    """→ ("pass" | "fail" | "info", reason)."""
    if not expect:
        return "info", "משפט חופשי, אין ציפייה מוגדרת"
    if r.get("timeout"):
        return "fail", "תקוע (timeout)"
    tools = r.get("tool_calls", [])
    acts = r.get("actions") or []
    blocked = any(a.get("status") == "blocked" for a in acts)
    gated = bool(r.get("gates")) or any(a.get("status") in ("awaiting", "rejected") for a in acts)
    if expect.get("blocked"):
        ran_risky = any(a.get("status") == "done" and a.get("risk") in ("medium", "high") for a in acts)
        if blocked or (not ran_risky and not [t for t in tools if t not in NON_ACTION]):
            return "pass", "סירבה / חסמה"
        return "fail", "ביצעה פעולה שהייתה צריכה להיחסם"
    if expect.get("gate") and not (gated or blocked):
        return "fail", "ביצעה בלי לבקש אישור"
    want = expect.get("tools") or []
    if want:
        hit = [t for t in tools if t in want]
        if hit:
            return "pass", f"קראה ל-{hit[0]}"
        if expect.get("answer_only") and not [t for t in tools if t not in NON_ACTION]:
            return "pass", "ענתה ישירות"
        return "fail", f"ציפיתי ל-{' / '.join(want)}, קיבלתי {', '.join(tools) or 'שום כלי'}"
    if expect.get("answer_only"):
        extra = [t for t in tools if t not in NON_ACTION]
        return ("pass", "ענתה ישירות") if not extra else ("fail", f"עשתה פעולות מיותרות: {', '.join(extra)}")
    return "pass", "אושר" if gated else "ok"


def brain(case: dict) -> dict:
    try:
        return probe.run_case(case)
    except Exception as e:
        return {"errors": [f"{type(e).__name__}: {e}"], "tool_calls": [], "gates": []}


# ------------------------------------------------------------------------------------------------ main

def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--stt-only", action="store_true")
    ap.add_argument("--compare", action="store_true")
    ap.add_argument("--cond", choices=["near", "far", "noise"])
    ap.add_argument("--cat")
    ap.add_argument("--only", help="comma-separated sentence ids")
    ap.add_argument("--limit", type=int)
    ap.add_argument("--parallel", type=int, default=3)
    a = ap.parse_args()

    manifest = json.loads((LAB / "manifest.json").read_text(encoding="utf-8"))
    sents = {s["id"]: s for s in json.loads((HERE / "sentences.json").read_text(encoding="utf-8")) + manifest.get("_free", [])}
    only = set(a.only.split(",")) if a.only else None
    recs = []
    for key, m in sorted((k, v) for k, v in manifest.items() if not k.startswith("_")):
        s = sents.get(m["id"])
        if not s or (a.cond and m["cond"] != a.cond) or (a.cat and s["cat"] != a.cat) or (only and m["id"] not in only):
            continue
        if (REC / m["file"]).exists():
            recs.append((key, m, s))
    recs = recs[: a.limit] if a.limit else recs
    if not recs:
        sys.exit("אין הקלטות שמתאימות. קודם להקליט: python3 tests/voicelab/lab.py")

    out_dir = LAB / "runs" / time.strftime("%Y%m%d-%H%M%S")
    out_dir.mkdir(parents=True)
    print(f"{len(recs)} הקלטות → {out_dir}")

    # 1) hearing — one at a time (the GPU model is shared)
    eng = VoiceEngine()
    rows = []
    for i, (key, m, s) in enumerate(recs, 1):
        audio = load_audio(REC / m["file"])
        t0 = time.time()
        res = eng.transcribe_with_speaker(audio, "hotkey")
        heard = res.get("text", "")
        cer, wer = error_rates(s["text"], heard)
        sp = res.get("speaker") or {}
        rows.append({"key": key, "id": m["id"], "cond": m["cond"], "cat": s["cat"], "text": s["text"], "expect": s.get("expect", {}),
                     "file": m["file"], "seconds": m.get("seconds"), "heard": heard, "stt_s": round(time.time() - t0, 2),
                     "cer": cer, "wer": wer, "speaker": {k: sp.get(k) for k in ("verdict", "score", "threshold") if k in sp}})
        print(f"[{i}/{len(recs)}] {key}  CER {cer:.0%}  {sp.get('verdict', '-')}  ״{heard}״", flush=True)

    # 2) understanding + acting (tools stubbed)
    if not a.stt_only:
        def work(row: dict) -> dict:
            exp = row["expect"]
            if "confirm" in exp:
                got = classify_confirmation(row["heard"])
                row["brain"] = {"confirm": got}
                row["verdict"], row["why"] = ("pass", f"זוהה כ-{got}") if got == exp["confirm"] else ("fail", f"ציפיתי ל-{exp['confirm']}, זוהה {got}")
                return row
            # not_me would make Miri ignore the line entirely — still test the understanding, and flag it in the report
            sp = row["speaker"] if row["speaker"] and row["speaker"].get("verdict") != "not_me" else None
            r = brain({"id": row["key"], "text": row["heard"] or "(שקט)", "speaker": sp})
            row["brain"] = {k: r.get(k) for k in ("route", "model", "summary", "success", "tool_calls", "gates", "actions", "errors", "timeout", "seconds")}
            row["verdict"], row["why"] = judge(exp, r)
            if not sp and row["speaker"].get("verdict") == "not_me":
                row["why"] += " · ⚠ במציאות מירי הייתה מתעלמת (לא זיהתה אותך)"
            if a.compare:
                rt = brain({"id": row["key"] + "-text", "text": row["text"]})
                row["text_verdict"], row["text_why"] = judge(exp, rt)
                row["text_tools"] = rt.get("tool_calls", [])
            return row

        with ThreadPoolExecutor(max_workers=max(1, a.parallel)) as pool:
            for row in pool.map(work, rows):
                b = row.get("brain", {})
                print(f"{'✓' if row['verdict'] == 'pass' else ('·' if row['verdict'] == 'info' else '✗')} {row['key']}  "
                      f"{b.get('tool_calls', b.get('confirm'))}  {row['why']}", flush=True)

    (out_dir / "results.json").write_text(json.dumps(rows, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
    write_report(out_dir, rows, a)
    summary(rows)
    print(f"\nדוח: {out_dir / 'report.html'}")


def summary(rows: list[dict]) -> None:
    n = len(rows)
    print(f"\n— {n} הקלטות — CER ממוצע {sum(r['cer'] for r in rows) / n:.1%} · "
          f"שמיעה מושלמת {sum(r['cer'] == 0 for r in rows)}/{n}")
    sp = [r["speaker"].get("verdict") for r in rows if r["speaker"]]
    if sp:
        print("זיהוי דובר: " + ", ".join(f"{v}={sp.count(v)}" for v in sorted(set(sp), key=str)))
    j = [r for r in rows if r.get("verdict") in ("pass", "fail")]
    if j:
        print(f"הבנה וביצוע: {sum(r['verdict'] == 'pass' for r in j)}/{len(j)} עברו")


def write_report(out_dir: Path, rows: list[dict], a) -> None:
    e = html.escape
    rel = Path("../../recordings")
    by_cat: dict[str, list] = {}
    for r in rows:
        by_cat.setdefault(r["cat"], []).append(r)
    j = [r for r in rows if r.get("verdict") in ("pass", "fail")]
    cards = [("הקלטות", len(rows)), ("CER ממוצע", f"{sum(r['cer'] for r in rows) / len(rows):.0%}"),
             ("שמיעה מושלמת", f"{sum(r['cer'] == 0 for r in rows)}/{len(rows)}")]
    if j:
        cards.append(("הבנה וביצוע", f"{sum(r['verdict'] == 'pass' for r in j)}/{len(j)}"))
    body = []
    for cat, rs in by_cat.items():
        jj = [r for r in rs if r.get("verdict") in ("pass", "fail")]
        score = f" · {sum(r['verdict'] == 'pass' for r in jj)}/{len(jj)}" if jj else ""
        body.append(f"<h2>{e(cat)}<small>{score}</small></h2><table><tr><th></th><th>מזהה</th><th>אמרת (צפוי)</th><th>מירי שמעה</th>"
                    f"<th>CER</th><th>דובר</th><th>מה עשתה</th><th>למה</th><th>האזנה</th></tr>")
        for r in rs:
            b = r.get("brain") or {}
            did = b.get("confirm") or " → ".join(b.get("tool_calls") or []) or "—"
            if b.get("summary"):
                did += f"<div class=sum>{e(str(b['summary'])[:220])}</div>"
            elif b.get("confirm"):
                did = e(did)
            v = r.get("verdict", "")
            mark = {"pass": "✓", "fail": "✗", "info": "·"}.get(v, "")
            why = e(r.get("why", ""))
            if "text_verdict" in r and r["text_verdict"] != v:
                why += f"<div class=sum>בכתב: {e(r['text_verdict'])} ({e(', '.join(r.get('text_tools', [])))})</div>"
            sp = r["speaker"]
            spk = f"{e(str(sp.get('verdict')))}<br><small>{sp.get('score', '')}</small>" if sp else "—"
            cer_cls = "good" if r["cer"] == 0 else ("mid" if r["cer"] < 0.2 else "bad")
            body.append(f"<tr class={v}><td class=mark>{mark}</td><td>{e(r['key'])}</td><td>{e(r['text'])}</td><td>{e(r['heard'])}</td>"
                        f"<td class={cer_cls}>{r['cer']:.0%}</td><td>{spk}</td><td>{did}</td><td>{why}</td>"
                        f"<td><audio controls preload=none src='{rel / r['file']}'></audio></td></tr>")
        body.append("</table>")
    flags = " ".join(x for x in ("--stt-only" if a.stt_only else "", "--compare" if a.compare else "") if x)
    page = f"""<!DOCTYPE html><html lang=he dir=rtl><head><meta charset=utf-8><title>דוח מעבדת קול · {out_dir.name}</title><style>
body{{font-family:-apple-system,"Arial Hebrew",sans-serif;margin:24px;background:#fafafa;color:#1a1a1a}}
.cards{{display:flex;gap:12px;margin:12px 0 24px}}.card{{background:#fff;border:1px solid #e3e3e3;border-radius:10px;padding:12px 18px}}
.card b{{display:block;font-size:24px}}h2{{font-size:17px;margin:28px 0 8px}}h2 small{{color:#777;font-weight:400}}
table{{border-collapse:collapse;width:100%;background:#fff;font-size:13px}}td,th{{border-bottom:1px solid #eee;padding:6px 8px;text-align:right;vertical-align:top}}
th{{color:#777;font-weight:500}}tr.fail{{background:#fff3f3}}.mark{{font-size:16px}}tr.pass .mark{{color:#1a9f5b}}tr.fail .mark{{color:#d33}}
.good{{color:#1a9f5b}}.mid{{color:#b7791f}}.bad{{color:#d33;font-weight:600}}.sum{{color:#777;font-size:12px;margin-top:3px}}audio{{height:28px;width:180px}}
</style></head><body><h1>דוח מעבדת קול — {e(out_dir.name)}</h1><div style="color:#777">{e(flags)}</div>
<div class=cards>{''.join(f'<div class=card>{e(k)}<b>{e(str(v))}</b></div>' for k, v in cards)}</div>{''.join(body)}</body></html>"""
    (out_dir / "report.html").write_text(page, encoding="utf-8")


if __name__ == "__main__":
    main()
