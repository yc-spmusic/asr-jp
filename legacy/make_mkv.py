"""Wrap audio + cover + subtitle tracks into MKV.

Why: an MP3's embedded cover is an ID3 APIC frame, which ffmpeg/VLC mark as
`attached_pic` - cover-art metadata, not a video output surface. VLC will not
blend subpictures onto it, which is why subtitles stayed invisible. An MKV with
a real (still-image) video stream and embedded subtitle tracks removes both the
missing-surface problem and the external-file loading problem at once.

Audio is stream-copied; the video is a static image at low frame rate, which
costs almost nothing because every frame is identical.
"""
import os, sys, subprocess, argparse, random

ap = argparse.ArgumentParser()
ap.add_argument("--audio", required=True)
ap.add_argument("--cover", required=True)
ap.add_argument("--out", required=True)
ap.add_argument("--fps", type=int, default=10)
ap.add_argument("--acodec", default="copy",
                help="copy | opus | flac - PCM from a WAV source balloons the file, "
                     "so a compressed codec is worth it when the original is kept")
a = ap.parse_args()

base = os.path.splitext(a.audio)[0]
# subtitle tracks, in the order they should appear; first one is default
tracks = [(base + ".zh.srt",        "zho", "繁體中文"),
          (base + ".bilingual.srt", "mul", "中日對照"),
          (base + ".srt",           "jpn", "日本語")]
tracks = [t for t in tracks if os.path.exists(t[0])]
if not tracks:
    sys.exit(f"no subtitle files beside {a.audio}")

cmd = ["ffmpeg", "-v", "error", "-y",
       "-loop", "1", "-framerate", str(a.fps), "-i", a.cover,
       "-i", a.audio]
for p, _, _ in tracks:
    cmd += ["-sub_charenc", "UTF-8", "-i", p]

cmd += ["-map", "0:v", "-map", "1:a"]
for i in range(len(tracks)):
    cmd += ["-map", str(2 + i)]

cmd += ["-c:v", "libx264", "-tune", "stillimage", "-preset", "veryfast",
        "-crf", "28", "-pix_fmt", "yuv420p", "-r", str(a.fps),
        "-c:s", "srt", "-shortest"] + (
           ["-c:a", "copy"] if a.acodec == "copy"
           else ["-c:a", "libopus", "-b:a", "128k"] if a.acodec == "opus"
           else ["-c:a", "flac"]) + []
for i, (_, lang, title) in enumerate(tracks):
    cmd += [f"-metadata:s:s:{i}", f"language={lang}",
            f"-metadata:s:s:{i}", f"title={title}"]
cmd += [f"-disposition:s:0", "default", a.out]

r = subprocess.run(cmd, capture_output=True, text=True)
if r.returncode != 0:
    sys.exit(f"ffmpeg failed:\n{r.stderr[:1500]}")
size = os.path.getsize(a.out) / 1048576
print(f"OK  {os.path.basename(a.out)}  {size:.1f} MB  "
      f"({len(tracks)} subtitle tracks: {', '.join(t[2] for t in tracks)})")
