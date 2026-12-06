"""Subtitle I/O, quality metrics, and SRT to ASS conversion."""
import math
import re
import unicodedata
from collections import Counter

TS_RE = re.compile(r"(\d\d):(\d\d):(\d\d),(\d\d\d) --> (\d\d):(\d\d):(\d\d),(\d\d\d)")
BS = chr(92)

ONOMA_CH = r"ぁ-んァ-ヴー…♡♥、。！？!?\s゙゚"
ONOMA_FULL = re.compile(rf"^[{ONOMA_CH}]+$")
ONOMA_PREFIX = re.compile(rf"^([{ONOMA_CH}]{{1,12}}?)(?=[一-鿿0-9])")
NUMERAL = re.compile(r"[0-9０-９一二三四五六七八九十]")
_NUM_RUN = re.compile(r"[0-9０-９]+|[〇零一二三四五六七八九十百]+")
_IDEOGRAPH = re.compile(r"[一-鿿々]")


def count_positions(t):
    """Start offsets of the numbers spoken in `t`, for countdown splitting.

    A run of kanji numerals touching another ideograph is part of a word
    (一緒, 二人, 一番, 十分, 三日), not a count, so it is left out; a run such as
    十二 counts once."""
    out = []
    for m in _NUM_RUN.finditer(t):
        a, b = m.start(), m.end()
        if not m.group(0)[0].isdigit():
            prev = t[a - 1] if a else ""
            nxt = t[b] if b < len(t) else ""
            if _IDEOGRAPH.match(prev) or _IDEOGRAPH.match(nxt):
                continue
        out.append(a)
    return out

HALLUCINATIONS = [
    "ご視聴ありがとうございました", "ご清聴ありがとうございました",
    "チャンネル登録", "高評価", "Thanks for watching", "Amara.org",
]
# Removed when a cue is nothing but one of these: video-site boilerplate Whisper
# invents over silence and noise. ご清聴ありがとうございました is left in - an
# audio drama can genuinely end with it - and is only counted.
# matched after _PUNCT has removed spaces and punctuation
_DROP = re.compile(r"^(ご視聴ありがとうございました|チャンネル登録(よろしくお願いします|お願いします)?|"
                   r"高評価(よろしくお願いします|お願いします)?|thanksforwatching|"
                   r".{0,20}amaraorg.{0,20})$", re.I)
_PUNCT = re.compile(r"[\s、。,.!！?？…・「」『』()（）♪〜~-]+")


def drop_hallucinations(segments):
    """-> (kept segments, removed count)"""
    kept = [s for s in segments if not _DROP.match(_PUNCT.sub("", s[2]) or "")]
    return kept, len(segments) - len(kept)


def srt_ts(sec: float) -> str:
    sec = max(sec, 0.0)
    ms = int(round(sec * 1000))
    h, ms = divmod(ms, 3600000)
    m, ms = divmod(ms, 60000)
    s, ms = divmod(ms, 1000)
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"


def lrc_ts(sec: float) -> str:
    sec = max(sec, 0.0)
    cs = int(round(sec * 100))
    m, cs = divmod(cs, 6000)
    s, cs = divmod(cs, 100)
    return f"[{m:02d}:{s:02d}.{cs:02d}]"


def ass_ts(h, m, s, ms) -> str:
    return f"{h}:{m:02d}:{s:02d}.{ms // 10:02d}"


def write_srt(segments, path):
    with open(path, "w", encoding="utf-8-sig", newline="\r\n") as f:
        for i, (s, e, t) in enumerate(segments, 1):
            f.write(f"{i}\n{srt_ts(s)} --> {srt_ts(e)}\n{t.strip()}\n\n")


def write_lrc(segments, path):
    with open(path, "w", encoding="utf-8-sig", newline="\r\n") as f:
        for s, e, t in segments:
            f.write(f"{lrc_ts(s)}{t.strip()}\n")
        if segments:
            f.write(f"{lrc_ts(segments[-1][1])}\n")


def read_srt(path):
    """-> [(timing_line, text)]"""
    with open(path, encoding="utf-8-sig", errors="replace") as f:
        txt = f.read()
    out = []
    for block in re.split(r"\r?\n\r?\n", txt.strip()):
        rows = [x for x in re.split(r"\r?\n", block) if x.strip()]
        if len(rows) >= 3 and " --> " in rows[1]:
            out.append((rows[1], " ".join(rows[2:])))
    return out


ASS_HEAD = """[Script Info]
ScriptType: v4.00+
PlayResX: 1000
PlayResY: 750
WrapStyle: 0
ScaledBorderAndShadow: yes
YCbCr Matrix: None

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Default,{font},{size},&H00FFFFFF,&H000000FF,&H30000000,&HFF000000,0,0,0,0,100,100,0,0,3,7,0,2,30,30,28,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""


# Japanese and Chinese have no spaces and libass wraps only at spaces, so a
# long line ran off both edges. Lines are broken here instead. Budget: PlayResX
# 1000 minus margins and box padding, over a full-width glyph of ~0.69 x font
# size (measured: 30 CJK characters at size 42 span 860 units), with headroom.
# media._picture_codec keeps every frame at least 4:3, so this holds for any cover.
WRAP_EM = 29
_BREAK_AFTER = set("、。，,．.！？!?…‥♡♥～〜」』）)・ ")


def _script(ch):
    if "぀" <= ch <= "ゟ":
        return "h"
    if "゠" <= ch <= "ヿ" or ch == "ー":
        return "k"
    if "一" <= ch <= "鿿" or ch == "々":
        return "c"
    return "o"


def _break_cost(prev, nxt):
    """Lower is better. No dictionary, so word edges are guessed from the
    script changing: after punctuation is best, then before a katakana or
    kanji word; never between a kanji and the kana that inflect it (漏|らし)."""
    if prev in _BREAK_AFTER:
        return -6
    a, b = _script(prev), _script(nxt)
    if a == "c" and b == "h":
        return 6
    if a != b and b in "kc":
        return -2
    return 0


def _cells(ch):
    return 1.0 if unicodedata.east_asian_width(ch) in "WF" else 0.55


def wrap_line(text, limit=WRAP_EM):
    """Split `text` into balanced pieces no wider than `limit` full-width
    characters, preferring a break just after punctuation."""
    w = [_cells(c) for c in text]
    total = sum(w)
    if total <= limit:
        return [text]
    n = math.ceil(total / limit)
    out, start = [], 0
    for k in range(1, n):
        target = total * k / n
        best, best_cost, acc = None, None, sum(w[:start])
        for i in range(start + 1, len(text)):
            acc += w[i - 1]
            if acc - sum(w[:start]) > limit:
                break
            if text[i - 1].isascii() and text[i - 1].isalnum() and                     text[i].isascii() and text[i].isalnum():
                continue                              # not inside a word or number
            cost = abs(acc - target) + _break_cost(text[i - 1], text[i])
            if best_cost is None or cost < best_cost:
                best, best_cost = i, cost
        if best is None:
            break
        out.append(text[start:best].rstrip())
        start = best
        while start < len(text) and text[start] == " ":
            start += 1
    out.append(text[start:])
    out = [x for x in out if x]
    if len(out) == 1:
        return out                                    # one unbreakable word
    return [q for x in out for q in
            (wrap_line(x, limit) if sum(map(_cells, x)) > limit else [x])]


def srt_to_ass(srt_path, ass_path, fontname="SubFont", fontsize=42):
    """SRT carries no font information, so a device without CJK glyphs renders
    tofu boxes. ASS names a font that can travel with the file as a Matroska
    attachment. Generated here rather than by ffmpeg, whose -c:s ass writes a
    default style pointing at Arial.

    BorderStyle 3 sets each line on a ~80% black box (the box is OutlineColour,
    Outline its padding): an outline alone vanished over a busy or bright cover."""
    with open(srt_path, encoding="utf-8-sig", errors="replace") as f:
        txt = f.read()
    lines = []
    for block in re.split(r"\r?\n\r?\n", txt.strip()):
        rows = [x for x in re.split(r"\r?\n", block) if x.strip()]
        if len(rows) < 3:
            continue
        m = TS_RE.match(rows[1])
        if not m:
            continue
        g = [int(x) for x in m.groups()]
        text = (BS + "N").join(p for r in rows[2:] for p in wrap_line(r.strip()))
        text = text.replace("{", BS + "{").replace("}", BS + "}")
        lines.append(f"Dialogue: 0,{ass_ts(*g[:4])},{ass_ts(*g[4:])},Default,,0,0,0,,{text}")
    with open(ass_path, "w", encoding="utf-8", newline="\n") as f:
        f.write(ASS_HEAD.format(font=fontname, size=fontsize))
        f.write("\n".join(lines) + "\n")
    return len(lines)


def rep_ratio(t: str, n: int = 3) -> float:
    """Share of the text taken by its most frequent n-gram. Over 0.5 means the
    decoder looped instead of translating."""
    if len(t) < n * 3:
        return 0.0
    grams = [t[i:i + n] for i in range(len(t) - n + 1)]
    return Counter(grams).most_common(1)[0][1] * n / len(t)


def metrics(segments, audio_dur):
    texts = [t.strip() for _, _, t in segments]
    counts = Counter(texts)
    covered = sum(min(e, audio_dur) - max(s, 0) for s, e, _ in segments if e > s)
    longest = max((len(t) for t in texts), default=0)
    return {
        "cues": len(segments),
        "chars": sum(len(t) for t in texts),
        "coverage": round(100 * covered / audio_dur, 1) if audio_dur else 0,
        "dupes": sum(c - 1 for c in counts.values() if c > 1),
        "hallucinations": sum(1 for t in texts if any(h in t for h in HALLUCINATIONS)),
        "bad_ts": sum(1 for s, e, _ in segments if e <= s),
        "over_12s": sum(1 for s, e, _ in segments if e - s > 12.4),
        "longest": longest,
    }
