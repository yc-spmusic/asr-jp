"""Build one subsetted font covering every character used in the subtitles.

Why: SRT cannot specify a font, so a mobile player without CJK glyphs renders
tofu boxes. ASS can name a font, and Matroska can carry that font as an
attachment, which libass (VLC on every platform) will use. Noto Sans TC alone
misses ~100 Japanese shinjitai forms, so TC and JP subsets are merged.
"""
import os, sys, argparse
from fontTools.ttLib import TTFont
from fontTools.varLib import instancer
from fontTools.subset import Subsetter, Options
from fontTools.merge import Merger

ap = argparse.ArgumentParser()
ap.add_argument("--roots", nargs="+", required=True)
ap.add_argument("--out", required=True)
ap.add_argument("--name", default="SubFont")
a = ap.parse_args()

TC = r"C:\Windows\Fonts\NotoSansTC-VF.ttf"
JP = r"C:\Windows\Fonts\NotoSansJP-VF.ttf"

chars = set()
n = 0
for R in a.roots:
    for d, _, fs in os.walk(R):
        for f in fs:
            if f.endswith(".srt"):
                n += 1
                with open(os.path.join(d, f), encoding="utf-8-sig", errors="replace") as fh:
                    chars |= set(fh.read())
chars = {c for c in chars if ord(c) >= 32}
chars |= set("　 ．，、。！？…♡♥「」『』()（）0123456789")   # safety margin
print(f"{n} srt files -> {len(chars)} distinct characters", flush=True)


def static(path):
    f = TTFont(path, fontNumber=0)
    if "fvar" in f:
        f = instancer.instantiateVariableFont(f, {"wght": 400}, inplace=False, updateFontNames=False)
    return f


def covered(f):
    s = set()
    for t in f["cmap"].tables:
        s |= set(t.cmap.keys())
    return s


def subset(f, wanted, path):
    opt = Options()
    opt.layout_features = ["*"]
    opt.name_IDs = ["*"]
    opt.notdef_outline = True
    opt.recalc_bounds = True
    ss = Subsetter(options=opt)
    ss.populate(unicodes=wanted)
    ss.subset(f)
    f.save(path)
    return path


tmp = os.path.join(os.path.dirname(a.out) or ".", "_fonttmp")
os.makedirs(tmp, exist_ok=True)
need = {ord(c) for c in chars}

ftc = static(TC)
tc_cov = covered(ftc) & need
p1 = subset(ftc, tc_cov, os.path.join(tmp, "tc.ttf"))
print(f"  TC subset: {len(tc_cov)} glyphs", flush=True)

rest = need - tc_cov
fjp = static(JP)
jp_cov = covered(fjp) & rest
p2 = subset(fjp, jp_cov, os.path.join(tmp, "jp.ttf"))
print(f"  JP subset: {len(jp_cov)} glyphs (the forms TC lacks)", flush=True)

missing = rest - jp_cov
if missing:
    print(f"  WARNING: {len(missing)} characters covered by neither font")

m = Merger()
merged = m.merge([p1, p2])

# rename so the ASS style can reference it unambiguously
for rec in merged["name"].names:
    if rec.nameID in (1, 3, 4, 6):
        val = a.name if rec.nameID in (1, 4) else f"{a.name}-Regular"
        rec.string = val.encode("utf-16-be") if rec.platformID == 3 else val.encode("latin-1")
merged.save(a.out)

final = TTFont(a.out)
print(f"  merged -> {a.out}  {os.path.getsize(a.out)/1024:.0f} KB  "
      f"{len(covered(final))} codepoints")
for p in (p1, p2):
    os.remove(p)
os.rmdir(tmp)
