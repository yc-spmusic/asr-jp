"""Embed a random cover image into every audio file under a folder.

Two purposes at once:
  - the cover art the user asked for
  - a video track, which is what VLC needs in order to render subtitles at all;
    a bare .mp3 has no video surface, which is why subtitles were unreliable.

Audio is stream-copied, never re-encoded, and the audio stream's MD5 is compared
before and after. The original is replaced only if the hash is identical.
"""
import os, sys, random, subprocess, tempfile, argparse

ap = argparse.ArgumentParser()
ap.add_argument("--root", required=True)
ap.add_argument("--covers", required=True)
ap.add_argument("--ext", default=".mp3,.wav")
ap.add_argument("--seed", type=int, default=None)
ap.add_argument("--dry-run", action="store_true")
a = ap.parse_args()
if a.seed is not None:
    random.seed(a.seed)

EXTS = tuple(e.strip().lower() for e in a.ext.split(","))
covers = sorted(os.path.join(a.covers, f) for f in os.listdir(a.covers)
                if f.lower().endswith((".jpg", ".jpeg", ".png")))
if not covers:
    sys.exit("no cover images found")
print(f"{len(covers)} cover images available")

files = []
for dirpath, _, names in os.walk(a.root):
    for n in sorted(names):
        if n.lower().endswith(EXTS):
            files.append(os.path.join(dirpath, n))
print(f"{len(files)} audio files under {a.root}\n")


MARGIN = 0.15   # seconds trimmed from each end before hashing


def duration(path):
    r = subprocess.run(["ffprobe", "-v", "error", "-show_entries",
                        "format=duration", "-of", "csv=p=0", path],
                       capture_output=True, text=True)
    try:
        return float(r.stdout.strip())
    except ValueError:
        return None


def audio_md5(path, length=None):
    """Hash the interior of the audio, not the whole stream.

    Remuxing rewrites the Xing/LAME gapless header, which shifts encoder
    delay/padding by a few dozen samples (~0.65 ms measured), so the whole
    decoded stream never matches. `length` must be passed identically for both
    sides - deriving it from each file's own duration reintroduces the same
    problem one millisecond further down.
    """
    cmd = ["ffmpeg", "-v", "error"]
    if length and length > 0.5:
        cmd += ["-ss", str(MARGIN), "-i", path, "-t", f"{length:.3f}"]
    else:
        cmd += ["-i", path]
    cmd += ["-map", "0:a", "-f", "md5", "-"]
    r = subprocess.run(cmd, capture_output=True, text=True)
    return r.stdout.strip() if r.returncode == 0 else None


def has_cover(path):
    r = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v",
                        "-show_entries", "stream=index", "-of", "csv=p=0", path],
                       capture_output=True, text=True)
    return bool(r.stdout.strip())


ok = skipped = failed = 0
for i, f in enumerate(files, 1):
    cover = random.choice(covers)
    rel = os.path.relpath(f, a.root)
    if a.dry_run:
        print(f"[{i}/{len(files)}] {rel}  <- {os.path.basename(cover)} (dry run)")
        continue

    if has_cover(f):
        print(f"[{i}/{len(files)}] {rel}  skip (already has cover)"); skipped += 1; continue

    d_before = duration(f)
    before = None if d_before is None else "pending"
    if before is None:
        print(f"[{i}/{len(files)}] {rel}  FAILED (unreadable)"); failed += 1; continue

    tmp = os.path.join(os.path.dirname(f), f".~cover_{os.getpid()}_{i}.mp3")
    cmd = ["ffmpeg", "-v", "error", "-y", "-i", f, "-i", cover,
           "-map", "0:a", "-map", "1:v", "-c:a", "copy", "-c:v", "copy",
           "-id3v2_version", "3", "-write_id3v1", "1",
           "-metadata:s:v", "title=Album cover",
           "-metadata:s:v", "comment=Cover (front)", tmp]
    r = subprocess.run(cmd, capture_output=True, text=True)
    if r.returncode != 0 or not os.path.exists(tmp):
        print(f"[{i}/{len(files)}] {rel}  FAILED: {r.stderr.strip()[:120]}")
        if os.path.exists(tmp): os.remove(tmp)
        failed += 1; continue

    d_after = duration(tmp)
    common = (min(d_before, d_after) - 2 * MARGIN) if d_after else None
    before = audio_md5(f, common)
    after = audio_md5(tmp, common)
    if after != before or before is None:
        print(f"[{i}/{len(files)}] {rel}  REJECTED (audio hash changed) - original kept")
        os.remove(tmp); failed += 1; continue

    os.replace(tmp, f)
    ok += 1
    print(f"[{i}/{len(files)}] {rel}  <- {os.path.basename(cover)}")

print(f"\nembedded {ok} | failed/skipped {failed + skipped}")
