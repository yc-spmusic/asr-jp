"""ASR v2: anime-whisper for text, large-v3 as a speech-onset detector.

Why two models: anime-whisper transcribes the breathy/non-verbal material that
large-v3 drops, but it is built on a distil model whose word alignment crashes
CTranslate2 (access violation in find_alignment), so it cannot tell us *when*
inside a cue the real dialogue starts. large-v3 ignores non-verbal sound - which
is exactly what makes it a usable speech-onset detector. It is only run on the
cues that actually begin with onomatopoeia, so the extra pass is cheap.
"""
import os, re, sys, time, argparse
import numpy as np
from faster_whisper import WhisperModel
from faster_whisper.audio import decode_audio
from energyseg import segment
from common import metrics

SR = 16000
SHIFT = 0.220
MIN_ONSET = 0.60      # only split if the dialogue starts this far into the cue
ONOMA_CH = r"ぁ-んァ-ヴー…♡♥、。！？!?\s゙゚"
ONOMA_FULL = re.compile(rf"^[{ONOMA_CH}]+$")
ONOMA_PREFIX = re.compile(rf"^([{ONOMA_CH}]{{1,12}}?)(?=[一-鿿0-9])")

ap = argparse.ArgumentParser()
ap.add_argument("--src", required=True)
ap.add_argument("--out", required=True)
ap.add_argument("--ext", default=".wav")
ap.add_argument("--only", default=None, help="process just this basename")
a = ap.parse_args()
EXTS = tuple(e.strip().lower() for e in a.ext.split(","))
os.makedirs(a.out, exist_ok=True)

files = sorted(f for f in os.listdir(a.src) if f.lower().endswith(EXTS))
if a.only:
    files = [f for f in files if os.path.splitext(f)[0] == a.only]
print(f"{len(files)} source files", flush=True)

txt_model = WhisperModel("models/anime-whisper-ct2-int8", device="cuda", compute_type="int8_float16")
onset_model = None     # loaded lazily, only if a file actually needs it

def srt_ts(s):
    s = max(s, 0.0); ms = int(round(s*1000)); h, ms = divmod(ms, 3600000)
    m, ms = divmod(ms, 60000); sec, ms = divmod(ms, 1000)
    return f"{h:02d}:{m:02d}:{sec:02d},{ms:03d}"

def lrc_ts(s):
    s = max(s, 0.0); cs = int(round(s*100)); m, cs = divmod(cs, 6000); sec, cs = divmod(cs, 100)
    return f"[{m:02d}:{sec:02d}.{cs:02d}]"

for idx, name in enumerate(files, 1):
    stem = os.path.splitext(name)[0]
    srt_p = os.path.join(a.out, stem + ".srt")
    if os.path.exists(srt_p) and os.path.getsize(srt_p) > 0:
        print(f"[{idx}/{len(files)}] skip (done): {stem}", flush=True); continue
    print(f"[{idx}/{len(files)}] {stem}", flush=True)

    audio = decode_audio(os.path.join(a.src, name), sampling_rate=SR)
    dur = len(audio) / SR
    regions = segment(audio, SR, gate_db=6.0)

    t0 = time.time()
    raw = []
    for r in regions:
        clip = audio[r["start"]:r["end"]]
        if len(clip) < SR*0.15: continue
        segs, _ = txt_model.transcribe(clip, language="ja", beam_size=5, vad_filter=False,
                                       without_timestamps=True, condition_on_previous_text=False,
                                       temperature=[0.0,0.2,0.4,0.6,0.8,1.0],
                                       compression_ratio_threshold=2.4)
        text = "".join(x.text for x in segs).strip()
        if text: raw.append((r["start"], r["end"], text))

    # cues that open with onomatopoeia and then carry real dialogue
    todo = [i for i,(s,e,t) in enumerate(raw)
            if ONOMA_PREFIX.match(t) and (e-s)/SR > MIN_ONSET + 0.3]
    split_count = 0
    if todo:
        if onset_model is None:
            onset_model = WhisperModel("large-v3", device="cuda", compute_type="int8_float16")
        for i in todo:
            s, e, t = raw[i]
            clip = audio[s:e]
            segs, _ = onset_model.transcribe(clip, language="ja", beam_size=5, vad_filter=False,
                                             word_timestamps=True, condition_on_previous_text=False)
            words = [w for sg in segs for w in (sg.words or [])]
            if not words: continue
            onset = words[0].start
            if onset < MIN_ONSET or onset > (e-s)/SR - 0.2: continue
            m = ONOMA_PREFIX.match(t)
            head, tail = m.group(1).strip(), t[m.end(1):].strip()
            if not head or not tail: continue
            cut = s + int(onset*SR)
            raw[i] = (s, cut, head)
            raw.append((cut, e, tail))
            split_count += 1
        raw.sort(key=lambda x: x[0])

    # --- countdowns: one number per cue, timed to when it is actually spoken ---
    NUMERAL = re.compile(r"[0-9０-９一二三四五六七八九十]")
    cd_idx = [i for i, (s, e, t) in enumerate(raw)
              if len(NUMERAL.findall(t)) >= 3 and (e - s) / SR > 1.5]
    cd_split = 0
    if cd_idx:
        if onset_model is None:
            onset_model = WhisperModel("large-v3", device="cuda", compute_type="int8_float16")
        add, drop = [], set()
        for i in cd_idx:
            s, e, t = raw[i]
            segs, _ = onset_model.transcribe(audio[s:e], language="ja", beam_size=5,
                                             vad_filter=False, word_timestamps=True,
                                             condition_on_previous_text=False)
            words = [w for sg in segs for w in (sg.words or []) if NUMERAL.search(w.word)]
            # split the source text into [numeral + following text] chunks
            pos = [m.start() for m in NUMERAL.finditer(t)]
            chunks = [t[p0:p1].strip() for p0, p1 in zip(pos, pos[1:] + [len(t)])]
            if pos and pos[0] > 0:
                chunks[0] = t[:pos[0]].strip() + chunks[0]
            if len(chunks) < 3:
                continue
            if len(words) == len(chunks):
                starts = [s + int(w.start * SR) for w in words]
            else:
                # large-v3 heard a different number of numerals than the text has.
                # A countdown is evenly paced, so spread the chunks across the cue
                # rather than leaving all of them stacked on one timestamp.
                span = e - s
                starts = [s + int(span * k / len(chunks)) for k in range(len(chunks))]
            if any(t1 <= t0 for t0, t1 in zip(starts, starts[1:])):
                continue
            ends = starts[1:] + [e]
            drop.add(i)
            for c0, c1, txt in zip(starts, ends, chunks):
                if txt and c1 > c0:
                    add.append((c0, c1, txt))
            cd_split += 1
        if add:
            raw = [r for j, r in enumerate(raw) if j not in drop] + add
            raw.sort(key=lambda x: x[0])

    segments = [(s/SR + SHIFT, e/SR + SHIFT, t) for s, e, t in raw]
    el = time.time() - t0

    with open(srt_p, "w", encoding="utf-8-sig", newline="\r\n") as f:
        for i,(s,e,t) in enumerate(segments,1):
            f.write(f"{i}\n{srt_ts(s)} --> {srt_ts(e)}\n{t}\n\n")
    with open(os.path.join(a.out, stem + ".lrc"), "w", encoding="utf-8-sig", newline="\r\n") as f:
        for s,e,t in segments: f.write(f"{lrc_ts(s)}{t}\n")
        if segments: f.write(f"{lrc_ts(segments[-1][1])}\n")

    mm = metrics(segments, dur)
    over = sum(1 for s,e,_ in segments if e-s > 12.4)
    print(f"    {dur/60:.1f}min in {el/60:.1f}min (x{dur/el:.1f}) | {mm['segments']} cues | "
          f"{mm['total_chars']} chars | cov {mm['speech_coverage_%']}% | onset-splits {split_count} | "
          f"countdown-splits {cd_split} | over12s {over} | halluc {mm['boilerplate_hallucinations']} | badts {mm['bad_timestamps']}", flush=True)
print("DONE", flush=True)
