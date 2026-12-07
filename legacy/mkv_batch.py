"""Build one MKV per audio file that has subtitles beside it.

A real (still-image) video stream plus embedded subtitle tracks - an MP3's ID3
cover is an `attached_pic`, which VLC treats as cover-art metadata and will not
render subtitles onto. Originals are left untouched.
"""
import os, sys, random, subprocess, argparse

ap = argparse.ArgumentParser()
ap.add_argument("--root", required=True)
ap.add_argument("--covers", required=True)
ap.add_argument("--ext", default=".mp3")
ap.add_argument("--fps", type=int, default=10)
ap.add_argument("--acodec", default="copy",
                help="copy | opus | flac - PCM from a WAV source balloons the file, "
                     "so a compressed codec is worth it when the original is kept")
ap.add_argument("--seed", type=int, default=None)
ap.add_argument("--dry-run", action="store_true")
ap.add_argument("--force", action="store_true", help="rebuild MKVs that already exist")
a = ap.parse_args()
if a.seed is not None:
    random.seed(a.seed)

EXTS = tuple(e.strip().lower() for e in a.ext.split(","))
covers = sorted(os.path.join(a.covers, f) for f in os.listdir(a.covers)
                if f.lower().endswith((".jpg", ".jpeg", ".png")))
if not covers:
    sys.exit("no covers")

jobs = []
for dirpath, _, names in os.walk(a.root):
    for n in sorted(names):
        if not n.lower().endswith(EXTS):
            continue
        base = os.path.join(dirpath, os.path.splitext(n)[0])
        subs = [(base + ".zh.srt", "zho", "繁體中文"),
                (base + ".bilingual.srt", "mul", "中日對照"),
                (base + ".srt", "jpn", "日本語")]
        subs = [s for s in subs if os.path.exists(s[0])]
        if subs and (a.force or not os.path.exists(base + ".mkv")):
            jobs.append((os.path.join(dirpath, n), base + ".mkv", subs))

print(f"{len(jobs)} audio files have subtitles -> MKV")
if a.dry_run:
    for src, out, subs in jobs[:10]:
        print(f"  {os.path.relpath(out, a.root)}  ({len(subs)} sub tracks)")
    sys.exit(0)

ok = fail = 0
for i, (src, out, subs) in enumerate(jobs, 1):
    cover = random.choice(covers)
    cmd = ["ffmpeg", "-v", "error", "-y",
           "-loop", "1", "-framerate", str(a.fps), "-i", cover, "-i", src]
    for p, _, _ in subs:
        cmd += ["-sub_charenc", "UTF-8", "-i", p]
    cmd += ["-map", "0:v", "-map", "1:a"] + sum([["-map", str(2+k)] for k in range(len(subs))], [])
    cmd += ["-c:v", "libx264", "-tune", "stillimage", "-preset", "veryfast",
            "-crf", "28", "-pix_fmt", "yuv420p", "-r", str(a.fps),
            "-c:s", "srt", "-shortest"] + (
           ["-c:a", "copy"] if a.acodec == "copy"
           else ["-c:a", "libopus", "-b:a", "128k"] if a.acodec == "opus"
           else ["-c:a", "flac"]) + []
    for k, (_, lang, title) in enumerate(subs):
        cmd += [f"-metadata:s:s:{k}", f"language={lang}", f"-metadata:s:s:{k}", f"title={title}"]
    cmd += ["-disposition:s:0", "default", out]
    r = subprocess.run(cmd, capture_output=True, text=True)
    if r.returncode == 0 and os.path.exists(out):
        ok += 1
        print(f"[{i}/{len(jobs)}] {os.path.relpath(out, a.root)}  {os.path.getsize(out)/1048576:.1f} MB", flush=True)
    else:
        fail += 1
        print(f"[{i}/{len(jobs)}] FAILED {os.path.relpath(out, a.root)}: {r.stderr.strip()[:160]}", flush=True)
print(f"\nbuilt {ok} | failed {fail}")
