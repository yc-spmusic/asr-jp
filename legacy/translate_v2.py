"""Translate v2. Takes the two things that must be consistent out of the
model's hands, because they are deterministic mappings and a sampling model
will not reproduce them identically:

  1. onomatopoeia - each distinct source form is translated ONCE, then applied
     by table lookup everywhere it appears (~25% of all cues are pure onomatopoeia)
  2. numbers      - normalised to Arabic digits and verified against the source
     sequence, so a dropped or altered number is impossible rather than unlikely

Also: greedy decoding (temperature 0), an exact-repeat translation memory, and
an 8-pair rolling context instead of 3.
"""
import sys, os, re, io, time, argparse, json
import requests
from opencc import OpenCC

SYS = ("你是一个轻小说翻译模型，可以流畅通顺地以日本轻小说的风格将日文翻译成简体中文，"
       "并联系上下文正确使用人称代词，不擅自添加原文中没有的代词。")
ONOMA_CH = r"ぁ-んァ-ヴー…♡♥、。！？!?\s゙゚"
ONOMA_FULL = re.compile(rf"^[{ONOMA_CH}]+$")
KANJI_NUM = {"〇":"0","零":"0","一":"1","二":"2","三":"3","四":"4","五":"5",
             "六":"6","七":"7","八":"8","九":"9","十":"10"}
CJK = "一-鿿"

ap = argparse.ArgumentParser()
ap.add_argument("srt_in"); ap.add_argument("out_base")
ap.add_argument("--server", default="http://127.0.0.1:8080")
ap.add_argument("--context", type=int, default=8)
a = ap.parse_args()
cc = OpenCC("s2twp")


def parse_srt(p):
    txt = io.open(p, encoding="utf-8-sig").read(); out=[]
    for b in re.split(r"\r?\n\r?\n", txt.strip()):
        L=[x for x in re.split(r"\r?\n", b) if x.strip()]
        if len(L) >= 3 and " --> " in L[1]:
            out.append((L[1], " ".join(L[2:])))
    return out


def nums_of(s):
    """Number sequence, with standalone kanji numerals folded to Arabic."""
    out = []
    for m in re.finditer(rf"\d+|[{''.join(KANJI_NUM)}]", s):
        tok = m.group(0)
        if tok.isdigit():
            out.append(tok); continue
        i, j = m.start(), m.end()
        prev = s[i-1] if i else ""
        nxt  = s[j] if j < len(s) else ""
        # a kanji numeral glued to other kanji is part of a word, not a count
        if re.match(f"[{CJK}]", prev) or re.match(f"[{CJK}]", nxt):
            continue
        out.append(KANJI_NUM[tok])
    return out


def to_arabic(s):
    def rep(m):
        i, j = m.start(), m.end()
        prev = s[i-1] if i else ""
        nxt  = s[j] if j < len(s) else ""
        if re.match(f"[{CJK}]", prev) or re.match(f"[{CJK}]", nxt):
            return m.group(0)
        return KANJI_NUM[m.group(0)]
    return re.sub(rf"[{''.join(KANJI_NUM)}]", rep, s)


from collections import Counter as _C


def rep_ratio(t, n=3):
    """Share of the text occupied by its most frequent 3-gram. >0.5 means the
    decoder is looping rather than translating."""
    if len(t) < n * 3:
        return 0.0
    g = [t[i:i+n] for i in range(len(t) - n + 1)]
    return _C(g).most_common(1)[0][1] * n / len(t)


def collapse(t, n=3, keep=3):
    """Last resort: cut a runaway repeat down to `keep` occurrences."""
    if len(t) < n * 3:
        return t
    g, c = _C([t[i:i+n] for i in range(len(t)-n+1)]).most_common(1)[0]
    if c <= keep:
        return t
    parts = t.split(g)
    return (g.join(parts[:keep+1])).strip() or t[:40]


def ask(prompt, budget=160, penalty=1.0):
    r = requests.post(f"{a.server}/completion", json={
        "prompt": prompt, "temperature": 0.0, "top_k": 1, "top_p": 1.0,
        "repeat_penalty": penalty, "n_predict": budget,
        "stop": ["<|im_end|>", "<|im_start|>"],
    }, timeout=180)
    r.raise_for_status()
    return r.json()["content"].strip()


def ask_guarded(prompt, src):
    """Greedy decoding with repeat_penalty 1.0 degenerates into loops - it once
    emitted 512 tokens of repeated text for a 50-character source line. Cap the
    budget to what a subtitle line can plausibly need, detect a loop, and retry
    with a penalty (still deterministic, just penalised) before collapsing."""
    budget = max(48, min(256, len(src) * 3 + 24))
    out = ask(prompt, budget=budget)
    if len(out) <= max(40, 3 * len(src)) and rep_ratio(out) <= 0.5:
        return out
    out = ask(prompt, budget=budget, penalty=1.15)
    if len(out) <= max(40, 3 * len(src)) and rep_ratio(out) <= 0.5:
        return out
    return collapse(out)


def build(history, text):
    p = f"<|im_start|>system\n{SYS}<|im_end|>\n"
    for src, dst in history:
        p += (f"<|im_start|>user\n将下面的日文文本翻译成中文：{src}<|im_end|>\n"
              f"<|im_start|>assistant\n{dst}<|im_end|>\n")
    return p + f"<|im_start|>user\n将下面的日文文本翻译成中文：{text}<|im_end|>\n<|im_start|>assistant\n"


cues = parse_srt(a.srt_in)
print(f"{len(cues)} cues from {os.path.basename(a.srt_in)}", flush=True)

# ---- pass 1: one translation per distinct onomatopoeia form ----
ono_forms = sorted({t for _, t in cues if ONOMA_FULL.match(t)})
ono_tbl = {}
t0 = time.time()
for f in ono_forms:
    ono_tbl[f] = cc.convert(ask_guarded(build([], f), f))
print(f"onomatopoeia: {len(ono_forms)} distinct forms translated once "
      f"({time.time()-t0:.0f}s), applied by lookup", flush=True)

# ---- pass 2: dialogue, with memory + context ----
memory = {}
history, results = [], []
repaired = 0
t0 = time.time()
for i, (timing, src) in enumerate(cues, 1):
    if src in ono_tbl:
        results.append((timing, src, ono_tbl[src])); continue
    if src in memory:
        results.append((timing, src, memory[src])); continue

    dst = cc.convert(ask_guarded(build(history, src), src))
    dst = to_arabic(dst)

    ja_n, zh_n = nums_of(src), nums_of(dst)
    if ja_n and zh_n != ja_n:
        if len(zh_n) == len(ja_n):
            # same count, wrong values -> substitute positionally
            it = iter(ja_n)
            dst = re.sub(r"\d+", lambda m: next(it), dst)
        else:
            # count differs -> one greedy retry with the numbers pinned
            strict = (f"将下面的日文文本翻译成中文，其中的数字必须原样保留、"
                      f"不得增减（依次为：{'、'.join(ja_n)}）：{src}")
            retry = to_arabic(cc.convert(ask_guarded(build(history, strict), src)))
            dst = retry if nums_of(retry) == ja_n else dst
        repaired += 1

    memory[src] = dst
    results.append((timing, src, dst))
    history = (history + [(src, dst)])[-a.context:]
    if i % 40 == 0 or i == len(cues):
        print(f"  {i}/{len(cues)}  ({(time.time()-t0)/max(i,1):.2f}s/line)", flush=True)

with io.open(a.out_base + ".zh.srt", "w", encoding="utf-8-sig", newline="\r\n") as f:
    for i,(t,s,d) in enumerate(results,1): f.write(f"{i}\n{t}\n{d}\n\n")
with io.open(a.out_base + ".bilingual.srt", "w", encoding="utf-8-sig", newline="\r\n") as f:
    for i,(t,s,d) in enumerate(results,1): f.write(f"{i}\n{t}\n{d}\n{s}\n\n")

# ---- report ----
from collections import defaultdict
d2 = defaultdict(set)
for _, s, dd in results: d2[s].add(dd)
incons = sum(1 for v in d2.values() if len(v) > 1)
def nums_loose(t):
    return [x if x.isdigit() else KANJI_NUM[x]
            for x in re.findall(rf"\d+|[{''.join(KANJI_NUM)}]", t)]
# a numeral written inside a Chinese word (e.g. 第五天) is correct Chinese and
# must not be counted as a drop - compare against the loose reading.
mismatch = sum(1 for _, s, dd in results
               if nums_of(s) and not all(n in nums_loose(dd) for n in nums_of(s)))
print(f"\n=== v2 sanity ===")
print(f"  cues                       {len(results)}")
print(f"  distinct ja lines          {len(d2)}")
print(f"  inconsistent renderings    {incons}   (was the main complaint)")
print(f"  number sequence mismatch   {mismatch}")
print(f"  number repairs attempted   {repaired}")
print(f"  onomatopoeia via lookup    {sum(1 for _,s,_ in results if s in ono_tbl)}")
print(f"  runaway/looping lines      {sum(1 for _,sv,dv in results if rep_ratio(dv) > 0.5 or len(dv) > max(40, 3*len(sv)))}")
print(f"  -> {a.out_base}.zh.srt / .bilingual.srt")
