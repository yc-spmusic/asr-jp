"""Shared helpers: SRT writing + objective quality metrics for ASR output."""
import re
from collections import Counter


def ts(seconds: float) -> str:
    if seconds is None or seconds < 0:
        seconds = 0.0
    ms = int(round(seconds * 1000))
    h, ms = divmod(ms, 3600000)
    m, ms = divmod(ms, 60000)
    s, ms = divmod(ms, 1000)
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"


def write_srt(segments, path):
    """segments: list of (start, end, text)."""
    with open(path, "w", encoding="utf-8") as f:
        for i, (start, end, text) in enumerate(segments, 1):
            f.write(f"{i}\n{ts(start)} --> {ts(end)}\n{text.strip()}\n\n")


# --- known Whisper hallucination boilerplate for Japanese audio ---
HALLUCINATION_PATTERNS = [
    "ご視聴ありがとうございました", "ご清聴ありがとうございました",
    "チャンネル登録", "高評価", "字幕", "サブタイトル",
    "おわり", "END", "Thanks for watching", "Amara.org",
]


def metrics(segments, audio_dur):
    """Objective signals for comparing ASR configs without reading content."""
    n = len(segments)
    texts = [t.strip() for _, _, t in segments]
    total_chars = sum(len(t) for t in texts)

    # 1. exact duplicate lines -> repetition-loop hallucination
    counts = Counter(texts)
    dup_lines = sum(c - 1 for c in counts.values() if c > 1)
    worst_line, worst_n = (counts.most_common(1)[0] if counts else ("", 0))

    # 2. consecutive identical lines (the classic stuck-decoder signature)
    max_run, run = 0, 0
    for a, b in zip(texts, texts[1:]):
        run = run + 1 if a == b else 0
        max_run = max(max_run, run)

    # 3. intra-line character repetition (e.g. "あああああ...")
    long_char_runs = sum(1 for t in texts if re.search(r"(.)\1{9,}", t))

    # 4. boilerplate hallucinations
    boiler = sum(1 for t in texts if any(p in t for p in HALLUCINATION_PATTERNS))

    # 5. timestamp sanity
    bad_ts = sum(1 for s, e, _ in segments if e <= s)
    overlaps = sum(1 for (_, e1, _), (s2, _, _) in zip(segments, segments[1:]) if s2 < e1 - 0.01)
    covered = sum(min(e, audio_dur) - max(s, 0) for s, e, _ in segments if e > s)

    # 6. non-verbal capture (breathing/moans) - domain-specific signal
    nonverbal = sum(1 for t in texts if re.search(r"[んっはあぁァはぁふぅ…♡]", t))

    return {
        "segments": n,
        "total_chars": total_chars,
        "chars_per_sec": round(total_chars / audio_dur, 2) if audio_dur else 0,
        "speech_coverage_%": round(100 * covered / audio_dur, 1) if audio_dur else 0,
        "dup_lines": dup_lines,
        "max_consecutive_dup": max_run,
        "most_repeated_x": worst_n,
        "long_char_runs": long_char_runs,
        "boilerplate_hallucinations": boiler,
        "bad_timestamps": bad_ts,
        "overlapping_segments": overlaps,
        "lines_with_nonverbal": nonverbal,
    }


def report(name, segments, audio_dur):
    m = metrics(segments, audio_dur)
    print(f"\n=== {name} ===")
    for k, v in m.items():
        print(f"  {k:<28} {v}")
    return m
