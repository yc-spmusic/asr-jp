"""Keep .mkv and .zh.srt at folder level; file everything else under _參考.

Only touches files whose basename has a matching .mkv, so unprocessed audio
sitting in the same folder is left alone.
"""
import os, shutil, argparse

ap = argparse.ArgumentParser()
ap.add_argument("--root", required=True)
ap.add_argument("--refdir", default="_參考")
ap.add_argument("--dry-run", action="store_true")
a = ap.parse_args()

MOVE_SUFFIX = [".srt", ".bilingual.srt", ".lrc", ".mp3", ".wav", ".flac", ".m4a"]
moved = folders = 0
locked = []

for dirpath, dirnames, names in os.walk(a.root):
    if os.path.basename(dirpath) == a.refdir:
        dirnames[:] = []
        continue
    mkvs = [os.path.splitext(n)[0] for n in names if n.lower().endswith(".mkv")]
    if not mkvs:
        continue
    ref = os.path.join(dirpath, a.refdir)
    todo = []
    for b in mkvs:
        for suf in MOVE_SUFFIX:
            src = os.path.join(dirpath, b + suf)
            if os.path.exists(src):
                todo.append(src)
    # a sibling mp3/ folder is now redundant - the MKV carries the audio
    sub = os.path.join(dirpath, "mp3")
    has_sub = os.path.isdir(sub)
    if not todo and not has_sub:
        continue
    folders += 1
    print(f"{os.path.relpath(dirpath, a.root)}  -> {len(todo)} files"
          + ("  + mp3/ folder" if has_sub else ""))
    if a.dry_run:
        continue
    os.makedirs(ref, exist_ok=True)
    for src in todo:
        dst = os.path.join(ref, os.path.basename(src))
        try:
            if os.path.exists(dst):
                os.remove(dst)
            shutil.move(src, dst)
            moved += 1
        except PermissionError:
            # a player or editor still has the file open - skip it and carry on
            locked.append(src)
    if has_sub:
        dst = os.path.join(ref, "mp3")
        try:
            if os.path.exists(dst):
                shutil.rmtree(dst)
            shutil.move(sub, dst)
        except (PermissionError, OSError):
            locked.append(sub)

print(f"\n{'would move' if a.dry_run else 'moved'} {moved} files across {folders} folders")
