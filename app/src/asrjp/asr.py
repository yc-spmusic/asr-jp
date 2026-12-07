"""Transcription: anime-whisper for text, large-v3 for word-level timing.

anime-whisper is built on a distil model whose timestamp tokens are unusable
(it emits a start but no end) and whose word alignment crashes CTranslate2, so
timing never comes from it. Segment boundaries come from the energy gate, and
the two places that need sub-cue timing borrow large-v3, which ignores
non-verbal sound and therefore marks where real dialogue begins.
"""
import os
import time

from . import paths
from .energyseg import segment
from .subs import (ONOMA_PREFIX, NUMERAL, count_positions, drop_hallucinations,
                   metrics, write_srt, write_lrc)

SR = 16000
SHIFT = 0.220        # cancels the systematic onset offset the 200 ms pad introduces
MIN_ONSET = 0.60     # only split when dialogue starts this far into the cue
GATE_DB = 6.0

_asr = None
_onset = None


def _load(path, device):
    from faster_whisper import WhisperModel
    ct = "int8_float16" if device == "cuda" else "int8"
    return WhisperModel(path, device=device, compute_type=ct)


def load_models(device="cuda", need_onset=True, log=print):
    global _asr, _onset
    if _asr is None:
        log("載入轉寫模型…")
        _asr = _load_making_room(paths.ASR_MODEL(), device, "onset", log)
    if need_onset and _onset is None:
        log("載入起點偵測模型…")
        _onset = _load_making_room(paths.ONSET_MODEL(), device, "asr", log)
    return _asr, _onset


def release():
    _drop("asr")
    _drop("onset")


def transcribe(audio_path, out_dir, device="cuda", log=print, step=None):
    """Produce <stem>.srt and <stem>.lrc next to out_dir. Returns a metrics dict.
    `step(j, m, unit)` reports progress inside the file."""
    step = step or (lambda j, m, unit: None)
    from faster_whisper.audio import decode_audio

    stem = os.path.splitext(os.path.basename(audio_path))[0]
    srt_p = os.path.join(out_dir, stem + ".srt")
    if os.path.exists(srt_p) and os.path.getsize(srt_p) > 0:
        log(f"  跳過(已存在): {stem}")
        return None

    step(0, 0, "解碼音訊")
    audio = decode_audio(audio_path, sampling_rate=SR)
    dur = len(audio) / SR
    regions = segment(audio, SR, gate_db=GATE_DB)

    if _asr is None:
        step(0, 0, "載入轉寫模型")
    asr, _ = load_models(device, need_onset=False, log=log)
    t0 = time.time()
    # One clip at a time on purpose: every clip is padded to Whisper's 30 s
    # window, so the encoder is ~95% of the cost and already saturates the GPU.
    # Batching clips gave identical text and no speed-up on a GTX 1660 Ti
    # (37.5 s vs 36.8 s for 37 clips), so it was not kept.
    raw = []
    for j, r in enumerate(regions, 1):
        step(j - 1, len(regions), "段落")
        clip = audio[r["start"]:r["end"]]
        if len(clip) < SR * 0.15:
            continue
        text = _transcribe_one(asr, clip)
        if text:
            raw.append((r["start"], r["end"], text))
    del asr     # a local reference would keep the model alive when it is unloaded for large-v3

    step(len(regions), len(regions), "時間校正")
    onset_splits = _split_onsets(audio, raw, device, log)
    countdown_splits = _split_countdowns(audio, raw, device, log)
    raw.sort(key=lambda x: x[0])

    segments = [(s / SR + SHIFT, e / SR + SHIFT, t) for s, e, t in raw]
    segments, dropped = drop_hallucinations(segments)
    el = time.time() - t0

    write_srt(segments, srt_p)
    write_lrc(segments, os.path.join(out_dir, stem + ".lrc"))

    m = metrics(segments, dur)
    m.update(minutes=dur / 60, elapsed=el / 60, rtf=dur / el if el else 0,
             onset_splits=onset_splits, countdown_splits=countdown_splits,
             dropped=dropped)
    log(f"  {m['minutes']:.1f}分 / {m['elapsed']:.1f}分 (x{m['rtf']:.1f}) | "
        f"{m['cues']} 條 | 覆蓋 {m['coverage']}% | 切點 {onset_splits} | "
        f"倒數 {countdown_splits} | 超長 {m['over_12s']} | "
        f"幻聽 刪除 {dropped}、待確認 {m['hallucinations']}")
    return m


def _transcribe_one(model, clip):
    segs, _i = model.transcribe(
        clip, language="ja", beam_size=5, vad_filter=False,
        without_timestamps=True, condition_on_previous_text=False,
        temperature=[0.0, 0.2, 0.4, 0.6, 0.8, 1.0],
        compression_ratio_threshold=2.4)
    return "".join(x.text for x in segs).strip()


LOW_VRAM_MIB = 5000     # below this the two Whisper models take turns on the GPU
_low_vram = None


def _vram_total_mib():
    import subprocess
    try:
        out = subprocess.run(
            ["nvidia-smi", "--query-gpu=memory.total", "--format=csv,noheader,nounits"],
            capture_output=True, text=True, timeout=15,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)).stdout
        return min(int(x) for x in out.split())
    except Exception:
        return None


def low_vram(device):
    """A 4 GB laptop GPU holds either model but, after an hour of audio, not
    both: anime-whisper's allocator keeps what the long pass grew to, and
    loading large-v3 next to it ran out of memory (RTX 3050 Laptop, 70 min)."""
    global _low_vram
    if device != "cuda":
        return False
    if _low_vram is None:
        total = _vram_total_mib()
        _low_vram = total is None or total < LOW_VRAM_MIB
    return _low_vram


def is_oom(e):
    return "out of memory" in str(e).lower()


def _drop(which):
    global _asr, _onset
    import gc
    m = _asr if which == "asr" else _onset
    if m is None:
        return False
    try:
        m.model.unload_model()
    except Exception:
        pass
    if which == "asr":
        _asr = None
    else:
        _onset = None
    gc.collect()
    return True


def _load_making_room(path, device, other, log):
    """Load a model; if the GPU is full, unload the other one and try once more."""
    if low_vram(device):
        _drop(other)
    try:
        return _load(path, device)
    except RuntimeError as e:
        if not is_oom(e) or not _drop(other):
            raise
        log("  顯示記憶體不足,先卸載另一個模型再載入")
        return _load(path, device)


def _onset_model(device, log):
    global _onset
    if _onset is None:
        log("  載入起點偵測模型…")
        _onset = _load_making_room(paths.ONSET_MODEL(), device, "asr", log)
    return _onset


def _onset_or_none(device, log):
    """Timing refinement is an improvement, not a requirement: if large-v3
    cannot be placed, keep the cue timing the energy gate gave rather than
    losing a transcription that may have taken half an hour."""
    try:
        return _onset_model(device, log)
    except RuntimeError as e:
        if not is_oom(e):
            raise
        log("  ⚠ 顯示記憶體不足,略過起點與倒數的時間校正(字幕仍會產出)")
        return None


def _words(model, clip, only_numerals=False):
    segs, _ = model.transcribe(clip, language="ja", beam_size=5, vad_filter=False,
                               word_timestamps=True, condition_on_previous_text=False)
    ws = [w for s in segs for w in (s.words or [])]
    return [w for w in ws if count_positions(w.word.strip())] if only_numerals else ws


def _split_onsets(audio, raw, device, log):
    """Cue opens with onomatopoeia then real dialogue: cut at the dialogue onset
    so the line is not readable before it is spoken."""
    todo = [i for i, (s, e, t) in enumerate(raw)
            if ONOMA_PREFIX.match(t) and (e - s) / SR > MIN_ONSET + 0.3]
    if not todo:
        return 0
    model = _onset_or_none(device, log)
    if model is None:
        return 0
    added, n = [], 0
    for i in todo:
        s, e, t = raw[i]
        try:
            ws = _words(model, audio[s:e])
        except RuntimeError as err:
            if not is_oom(err):
                raise
            log("  ⚠ 顯示記憶體不足,其餘起點校正略過")
            break
        if not ws:
            continue
        onset = ws[0].start
        if onset < MIN_ONSET or onset > (e - s) / SR - 0.2:
            continue
        m = ONOMA_PREFIX.match(t)
        head, tail = m.group(1).strip(), t[m.end(1):].strip()
        if not head or not tail:
            continue
        cut = s + int(onset * SR)
        raw[i] = (s, cut, head)
        added.append((cut, e, tail))
        n += 1
    raw.extend(added)
    return n


def _split_countdowns(audio, raw, device, log):
    """One number per cue, timed to when it is spoken."""
    idx = [i for i, (s, e, t) in enumerate(raw)
           if len(count_positions(t)) >= 3 and (e - s) / SR > 1.5]
    if not idx:
        return 0
    model = _onset_or_none(device, log)
    if model is None:
        return 0
    added, drop, n = [], set(), 0
    for i in idx:
        s, e, t = raw[i]
        pos = count_positions(t)
        chunks = [t[a:b].strip() for a, b in zip(pos, pos[1:] + [len(t)])]
        if pos and pos[0] > 0:
            chunks[0] = t[:pos[0]].strip() + chunks[0]
        if len(chunks) < 3:
            continue
        try:
            ws = _words(model, audio[s:e], only_numerals=True)
        except RuntimeError as err:
            if not is_oom(err):
                raise
            ws = []           # fall back to even spacing below
        if len(ws) == len(chunks):
            starts = [s + int(w.start * SR) for w in ws]
        else:
            span = e - s          # a countdown is evenly paced; spread them
            starts = [s + int(span * k / len(chunks)) for k in range(len(chunks))]
        if any(b <= a for a, b in zip(starts, starts[1:])):
            continue
        drop.add(i)
        for a, b, txt in zip(starts, starts[1:] + [e], chunks):
            if txt and b > a:
                added.append((a, b, txt))
        n += 1
    if added:
        raw[:] = [r for j, r in enumerate(raw) if j not in drop] + added
    return n
