"""Replace an MKV's SRT tracks with ASS tracks and attach the font they name.

SRT carries no font information, so a player without CJK glyphs draws tofu
boxes. ASS names a font, and libass (used by VLC on desktop and mobile) will
load a font attached to the Matroska file, so playback no longer depends on
what the device has installed.

Video and audio are stream-copied; only the subtitle tracks change.
"""
import os, re, sys, subprocess, tempfile, argparse, shutil

ap = argparse.ArgumentParser()
ap.add_argument("--root", required=True)
ap.add_argument("--font", required=True)
ap.add_argument("--fontname", default="SubFont")
ap.add_argument("--fontsize", type=int, default=42)
ap.add_argument("--dry-run", action="store_true")
a = ap.parse_args()

HEAD = """[Script Info]
ScriptType: v4.00+
PlayResX: 1000
PlayResY: 750
WrapStyle: 0
ScaledBorderAndShadow: yes
YCbCr Matrix: None

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Default,{font},{size},&H00FFFFFF,&H000000FF,&H00000000,&HA0000000,0,0,0,0,100,100,0,0,1,2.5,1,2,30,30,28,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""

TS = re.compile(r"(\d\d):(\d\d):(\d\d),(\d\d\d) --> (\d\d):(\d\d):(\d\d),(\d\d\d)")


def ass_time(h, m, s, ms):
    return f"{h}:{m:02d}:{s:02d}.{ms // 10:02d}"


def srt_to_ass(srt_path, ass_path):
    txt = open(srt_path, encoding="utf-8-sig", errors="replace").read()
    lines = []
    for block in re.split(r"\r?\n\r?\n", txt.strip()):
        rows = [x for x in re.split(r"\r?\n", block) if x.strip()]
        if len(rows) < 3:
            continue
        m = TS.match(rows[1])
        if not m:
            continue
        g = [int(x) for x in m.groups()]
        start = ass_time(g[0], g[1], g[2], g[3])
        end = ass_time(g[4], g[5], g[6], g[7])
        text = (chr(92) + "N").join(r.strip() for r in rows[2:])
        text = text.replace("{", chr(92) + "{").replace("}", chr(92) + "}")
        lines.append(f"Dialogue: 0,{start},{end},Default,,0,0,0,,{text}")
    with open(ass_path, "w", encoding="utf-8", newline="\n") as f:
        f.write(HEAD.format(font=a.fontname, size=a.fontsize))
        f.write("\n".join(lines) + "\n")
    return len(lines)


def tracks_of(mkv):
    r = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "s",
                        "-show_entries", "stream=index:stream_tags=language,title",
                        "-of", "csv=p=0", mkv], capture_output=True, text=True)
    out = []
    for line in r.stdout.strip().splitlines():
        parts = line.split(",")
        out.append({"lang": parts[1] if len(parts) > 1 else "und",
                    "title": parts[2] if len(parts) > 2 else ""})
    return out


mkvs = []
for d, _, fs in os.walk(a.root):
    for f in sorted(fs):
        if f.lower().endswith(".mkv"):
            mkvs.append(os.path.join(d, f))
print(f"{len(mkvs)} MKV files under {a.root}")
if a.dry_run:
    sys.exit(0)

ok = fail = skip = 0
for i, mkv in enumerate(mkvs, 1):
    rel = os.path.relpath(mkv, a.root)
    subs = tracks_of(mkv)
    if not subs:
        print(f"[{i}/{len(mkvs)}] {rel}  no subtitle tracks, skipped"); skip += 1; continue

    tmpd = tempfile.mkdtemp(prefix="assmux_", dir=os.path.dirname(mkv))
    try:
        ass_files = []
        for k in range(len(subs)):
            s_srt = os.path.join(tmpd, f"t{k}.srt")
            s_ass = os.path.join(tmpd, f"t{k}.ass")
            r = subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", mkv,
                                "-map", f"0:s:{k}", "-c:s", "srt", s_srt],
                               capture_output=True, text=True)
            if r.returncode != 0:
                raise RuntimeError(f"extract track {k}: {r.stderr[:200]}")
            srt_to_ass(s_srt, s_ass)
            ass_files.append(s_ass)

        out = os.path.join(tmpd, "out.mkv")
        cmd = ["ffmpeg", "-v", "error", "-y", "-i", mkv]
        for p in ass_files:
            cmd += ["-i", p]
        cmd += ["-map", "0:v", "-map", "0:a"]
        for k in range(len(ass_files)):
            cmd += ["-map", str(k + 1)]
        cmd += ["-c:v", "copy", "-c:a", "copy", "-c:s", "copy",
                "-attach", a.font,
                "-metadata:s:t:0", "mimetype=application/x-truetype-font",
                "-metadata:s:t:0", f"filename={os.path.basename(a.font)}"]
        for k, s in enumerate(subs):
            cmd += [f"-metadata:s:s:{k}", f"language={s['lang']}",
                    f"-metadata:s:s:{k}", f"title={s['title']}"]
        cmd += ["-disposition:s:0", "default", out]
        r = subprocess.run(cmd, capture_output=True, text=True)
        if r.returncode != 0 or not os.path.exists(out):
            raise RuntimeError(r.stderr[:300])

        os.replace(out, mkv)
        ok += 1
        print(f"[{i}/{len(mkvs)}] {rel}  {len(ass_files)} ASS tracks + font", flush=True)
    except Exception as e:
        fail += 1
        print(f"[{i}/{len(mkvs)}] {rel}  FAILED: {e}", flush=True)
    finally:
        shutil.rmtree(tmpd, ignore_errors=True)

print(f"\nconverted {ok} | failed {fail} | skipped {skip}")
