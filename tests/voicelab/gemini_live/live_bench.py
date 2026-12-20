"""Benchmark Gemini live transcription on the voicelab recordings. Usage: live_bench.py MODEL OUT.json [--limit N] [--lang he-IL]"""
import asyncio, json, os, sys, time, argparse
from pathlib import Path
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
for _l in open(os.path.expanduser("~/.env")):
    if _l.startswith("GEMINI_API_KEY="): os.environ["GEMINI_API_KEY"] = _l.split("=",1)[1].strip()
from benchutil import load_audio, error_rates
from google import genai
from google.genai import types
import numpy as np

ap = argparse.ArgumentParser(); ap.add_argument("model"); ap.add_argument("out"); ap.add_argument("--limit", type=int)
ap.add_argument("--lang", default="he-IL"); ap.add_argument("--parallel", type=int, default=4); ap.add_argument("--vocab", action="store_true")
a = ap.parse_args()
REC = Path.home() / ".miri/voicelab/recordings"
man = json.load(open(Path.home() / ".miri/voicelab/manifest.json"))
items = sorted(man.values(), key=lambda r: r["file"])[: a.limit or None]
client = genai.Client(api_key=os.environ["GEMINI_API_KEY"], http_options={"api_version": "v1beta"})
tc = dict(language_hints=types.LanguageHints(language_codes=[a.lang])) if a.lang else {}
if a.vocab: tc["adaptation_phrases"] = ["מירי", "היי מירי", "תפתחי", "תסגרי", "תשלחי", "ווטסאפ", "כרום", "ספוטיפיי", "טרמינל", "גרוק בוט", "עברית", "תודה", "בבקשה", "הודעה", "תזכורת", "מחר", "היום", "שעה", "קובץ", "תיקייה"]
cfg = types.LiveConnectConfig(response_modalities=["TEXT"], input_audio_transcription=types.AudioTranscriptionConfig(**tc))

async def one(r):
    pcm = (np.clip(load_audio(REC / r["file"]), -1, 1) * 32767).astype("<i2").tobytes()
    pcm += b"\x00\x00" * 16000  # 1 s of silence so the turn ends naturally
    finals, err = [], ""
    t0 = time.time(); t_end = None; t_last = None
    try:
        async with client.aio.live.connect(model=a.model, config=cfg) as s:
            async def send():
                nonlocal t_end
                step = 3200  # 100 ms
                for i in range(0, len(pcm), step):
                    await s.send_realtime_input(audio=types.Blob(data=pcm[i:i+step], mime_type="audio/pcm;rate=16000"))
                    await asyncio.sleep(float(os.getenv("PACE", "0.025")))
                await s.send_realtime_input(audio_stream_end=True); t_end = time.time()
            st = asyncio.create_task(send())
            async def recv():
                nonlocal t_last
                async for m in s.receive():
                    sc = m.server_content
                    if sc and sc.input_transcription and sc.input_transcription.text:
                        finals.append(sc.input_transcription.text); t_last = time.time()
                    if st.done() and finals and t_last and time.time() - t_last > 1.5: break
            try: await asyncio.wait_for(recv(), timeout=25)
            except asyncio.TimeoutError: pass
            st.cancel()
    except Exception as e:
        err = str(e)[:200]
    heard = " ".join(f.strip() for f in finals).strip()
    cer, wer = error_rates(r["text"], heard)
    return {"key": r["file"].rsplit(".", 1)[0], "text": r["text"], "heard": heard, "cer": cer, "wer": wer,
            "after_end_s": round((t_last - t_end), 2) if (t_last and t_end) else None, "err": err}

async def main():
    sem = asyncio.Semaphore(a.parallel); rows = []
    async def guarded(r):
        async with sem:
            x = await one(r); rows.append(x); print(f"{len(rows):3d} cer={x['cer']:.2f} lag={x['after_end_s']} {x['err'][:60]} | {x['text']} → {x['heard']}", flush=True)
    await asyncio.gather(*(guarded(r) for r in items))
    json.dump(rows, open(a.out, "w"), ensure_ascii=False, indent=1)
    ok = [r for r in rows if not r["err"]]
    print(f"\n{a.model}: n={len(rows)} errors={len(rows)-len(ok)} CER={sum(r['cer'] for r in ok)/max(1,len(ok)):.3f} perfect={sum(r['cer']==0 for r in ok)}")
asyncio.run(main())
