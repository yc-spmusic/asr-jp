"""Font subsetting, MKV packaging, and directory tidying.

Packaging is MKV rather than tagged audio because an MP3's ID3 cover is an
`attached_pic` - cover-art metadata, not a video surface - and players will not
draw subtitles onto it. Subtitles are ASS rather than SRT because SRT cannot
name a font, so a device without CJK glyphs shows tofu boxes; ASS names a font
that travels with the file as a Matroska attachment.
"""
import os
import random
import shutil
import subprocess
import tempfile

from . import paths
from .subs import srt_to_ass


def _run(args):
    return subprocess.run(args, capture_output=True, text=True,
                          env=paths.prepare_env(),
                          creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))


def duration(path):
    r = _run([paths.FFPROBE(), "-v", "error", "-show_entries", "format=duration",
              "-of", "csv=p=0", path])
    try:
        return float(r.stdout.strip())
    except ValueError:
        return None


# ------------------------------------------------------------------ fonts ----

def build_font(roots, out_path, name="SubFont", log=print):
    """One subset font covering every character the subtitles actually use.

    Noto Sans TC alone misses ~100 Japanese shinjitai forms, so the TC and JP
    subsets are merged. Subsetting keeps it under 1 MB instead of 11 MB.
    """
    from fontTools.ttLib import TTFont
    from fontTools.varLib import instancer
    from fontTools.subset import Subsetter, Options
    from fontTools.merge import Merger

    chars = set()
    n = 0
    for root in roots:
        for d, _, fs in os.walk(root):
            for f in fs:
                if f.endswith(".srt"):
                    n += 1
                    with open(os.path.join(d, f), encoding="utf-8-sig", errors="replace") as fh:
                        chars |= set(fh.read())
    chars = {c for c in chars if ord(c) >= 32}
    chars |= set("　 ．，、。！？…♡♥「」『』()（）0123456789")
    log(f"掃描 {n} 個字幕檔,{len(chars)} 種字元")

    def static(p):
        f = TTFont(p, fontNumber=0)
        if "fvar" in f:
            f = instancer.instantiateVariableFont(f, {"wght": 400}, inplace=False,
                                                  updateFontNames=False)
        return f

    def covered(f):
        s = set()
        for t in f["cmap"].tables:
            s |= set(t.cmap.keys())
        return s

    def subset(f, wanted, p):
        o = Options()
        o.layout_features = ["*"]
        o.name_IDs = ["*"]
        o.notdef_outline = True
        ss = Subsetter(options=o)
        ss.populate(unicodes=wanted)
        ss.subset(f)
        f.save(p)
        return p

    os.makedirs(os.path.dirname(out_path) or ".", exist_ok=True)
    tmp = tempfile.mkdtemp(prefix="font_")
    try:
        need = {ord(c) for c in chars}
        ftc = static(paths.FONTS("NotoSansTC-VF.ttf"))
        tc = covered(ftc) & need
        p1 = subset(ftc, tc, os.path.join(tmp, "tc.ttf"))
        fjp = static(paths.FONTS("NotoSansJP-VF.ttf"))
        jp = covered(fjp) & (need - tc)
        p2 = subset(fjp, jp, os.path.join(tmp, "jp.ttf"))
        missing = need - tc - jp
        if missing:
            log(f"  警告:{len(missing)} 個字元兩支字型都沒有")
        merged = Merger().merge([p1, p2])
        for rec in merged["name"].names:
            if rec.nameID in (1, 3, 4, 6):
                val = name if rec.nameID in (1, 4) else f"{name}-Regular"
                rec.string = val.encode("utf-16-be") if rec.platformID == 3 else val.encode("latin-1")
        merged.save(out_path)
        log(f"  字型 {os.path.getsize(out_path)/1024:.0f} KB(TC {len(tc)} + JP {len(jp)} 字)")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    return out_path


# -------------------------------------------------------------------- mkv ----

TRACKS = [(".zh.srt", "zho", "繁體中文"),
          (".bilingual.srt", "mul", "中日對照"),
          (".srt", "jpn", "日本語")]


def build_mkv(audio, cover, font, out_path, acodec="copy", fps=10,
              fontname="SubFont", fontsize=42, log=print):
    base = os.path.splitext(audio)[0]
    subs = [(base + suf, lang, title) for suf, lang, title in TRACKS
            if os.path.exists(base + suf)]
    if not subs:
        return None

    tmp = tempfile.mkdtemp(prefix="mkv_", dir=os.path.dirname(audio))
    try:
        ass = []
        for i, (p, _, _) in enumerate(subs):
            a = os.path.join(tmp, f"t{i}.ass")
            srt_to_ass(p, a, fontname=fontname, fontsize=fontsize)
            ass.append(a)

        dur = duration(audio)
        if not dur:
            raise RuntimeError("讀不到音檔長度")
        cmd = [paths.FFMPEG(), "-v", "error", "-y"] + _picture_input(cover, dur, fps) + \
              ["-i", audio]
        for a in ass:
            cmd += ["-i", a]
        cmd += ["-map", "0:v", "-map", "1:a"] + \
               sum([["-map", str(2 + i)] for i in range(len(ass))], [])
        cmd += _picture_codec(fps) + ["-c:s", "copy"]
        cmd += ["-c:a", "copy"] if acodec == "copy" else \
               ["-c:a", "libopus", "-b:a", "128k"] if acodec == "opus" else ["-c:a", "flac"]
        cmd += ["-attach", font,
                "-metadata:s:t:0", "mimetype=application/x-truetype-font",
                "-metadata:s:t:0", f"filename={os.path.basename(font)}"]
        for i, (_, lang, title) in enumerate(subs):
            cmd += [f"-metadata:s:s:{i}", f"language={lang}",
                    f"-metadata:s:s:{i}", f"title={title}"]
        out_tmp = os.path.join(tmp, "out.mkv")
        cmd += ["-disposition:s:0", "default", "-max_interleave_delta", "0", out_tmp]

        r = _run(cmd)
        if r.returncode != 0 or not os.path.exists(out_tmp):
            raise RuntimeError(r.stderr.strip()[:300])
        _check_playable(out_tmp)
        for i, a in enumerate(ass):
            want = _dialogue_count(a)
            got = _packet_count(out_tmp, f"s:{i}")
            if got != want:
                raise RuntimeError(f"字幕軌 {i} 應有 {want} 句,封裝後只有 {got} 句")
        os.replace(out_tmp, out_path)
        return os.path.getsize(out_path)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


# Shared by build_mkv and replace_cover so both produce the same picture track.
#
# The picture's length is set from the audio's duration rather than -shortest:
# -shortest stops muxing when the audio ends and drops subtitle events still in
# the interleave queue (lost the last line in testing).
#
# -max_interleave_delta 0: copied audio is ready instantly while x264 is still
# in its lookahead, so by default ~30 s of audio lands ahead of the first
# picture. FFmpeg-based players probe only the first seconds, find no
# decodable video and show nothing.

def _picture_input(cover, dur, fps):
    return ["-loop", "1", "-framerate", str(fps), "-t", f"{dur:.3f}", "-i", cover]


def _picture_codec(fps):
    # cap at 1000 px and force even dimensions, which yuv420p requires
    return ["-vf", "scale='trunc(min(iw,1000)/2)*2':-2",
            "-c:v", "libx264", "-tune", "stillimage", "-preset", "veryfast",
            "-crf", "28", "-pix_fmt", "yuv420p", "-r", str(fps)]


def _check_playable(path):
    """The picture must be identifiable with default probe settings, exactly
    as a player opening the file would see it."""
    r = _run([paths.FFPROBE(), "-v", "error", "-select_streams", "v:0",
              "-show_entries", "stream=pix_fmt", "-of", "csv=p=0", path])
    if r.stdout.strip() in ("", "unknown"):
        raise RuntimeError("畫面軌無法被播放器辨識")


def _packet_count(path, spec):
    r = _run([paths.FFPROBE(), "-v", "error", "-select_streams", spec, "-count_packets",
              "-show_entries", "stream=nb_read_packets", "-of", "csv=p=0", path])
    try:
        return int(r.stdout.strip())
    except ValueError:
        return -1


def _dialogue_count(ass_path):
    with open(ass_path, encoding="utf-8-sig", errors="replace") as fh:
        return sum(1 for ln in fh if ln.startswith("Dialogue:"))


# ------------------------------------------------------------------ tidy ----

MOVE_SUFFIX = [".srt", ".bilingual.srt", ".lrc", ".mp3", ".wav", ".flac", ".m4a"]


def reorganize(root, refdir="_參考", log=print):
    """Keep .mkv and .zh.srt at folder level, file everything else under _參考.
    Only touches files whose basename has a matching .mkv, so unprocessed audio
    in the same folder is left alone."""
    moved, locked = 0, []
    for d, dirs, names in os.walk(root):
        if os.path.basename(d) == refdir:
            dirs[:] = []
            continue
        mkvs = [os.path.splitext(n)[0] for n in names if n.lower().endswith(".mkv")]
        if not mkvs:
            continue
        ref = os.path.join(d, refdir)
        todo = [os.path.join(d, b + s) for b in mkvs for s in MOVE_SUFFIX
                if os.path.exists(os.path.join(d, b + s))]
        if not todo:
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
                locked.append(src)      # a player still has it open
    log(f"整理完成:移動 {moved} 個檔案" +
        (f",{len(locked)} 個被鎖住已跳過" if locked else ""))
    return moved, locked


def _stream_md5(path, spec):
    r = _run([paths.FFMPEG(), "-v", "error", "-i", path, "-map", spec,
              "-c", "copy", "-f", "md5", "-"])
    return r.stdout.strip() if r.returncode == 0 else None


def _count(path, kind):
    r = _run([paths.FFPROBE(), "-v", "error", "-select_streams", kind,
              "-show_entries", "stream=index", "-of", "csv=p=0", path])
    return len(r.stdout.split())


def _attachments(path, folder):
    """Dump every attachment (the subtitle font) and return their bytes."""
    os.makedirs(folder, exist_ok=True)
    out = []
    for i in range(_count(path, "t")):
        p = os.path.join(folder, f"a{i}")
        _run([paths.FFMPEG(), "-v", "error", "-y", f"-dump_attachment:t:{i}", p,
              "-i", path, "-f", "null", "-"])   # exits non-zero by design; the dump still happens
        with open(p, "rb") as fh:
            out.append(fh.read())
    return out


def replace_cover(mkv, cover, fps=10):
    """Swap the picture of an existing MKV without touching anything else.

    Only the video track is re-encoded; audio, subtitles and the font
    attachment are stream-copied. The original is replaced only after the new
    picture probes as playable and audio, every subtitle track and the font
    are identical to it.
    """
    dur = duration(mkv)
    if not dur:
        raise RuntimeError("讀不到長度")
    tmp = tempfile.mkdtemp(prefix="cover_", dir=os.path.dirname(mkv))
    try:
        out_tmp = os.path.join(tmp, "out.mkv")
        cmd = [paths.FFMPEG(), "-v", "error", "-y"] + _picture_input(cover, dur, fps) + \
              ["-i", mkv, "-map", "0:v", "-map", "1:a", "-map", "1:s?", "-map", "1:t?"] + \
              _picture_codec(fps) + \
              ["-c:a", "copy", "-c:s", "copy", "-c:t", "copy", "-map_metadata", "1",
               "-max_interleave_delta", "0", out_tmp]
        r = _run(cmd)
        if r.returncode != 0 or not os.path.exists(out_tmp):
            raise RuntimeError(r.stderr.strip()[:300])
        try:
            _check_playable(out_tmp)
        except RuntimeError as e:
            raise RuntimeError(f"{e},原檔保留")

        n_sub = _count(mkv, "s")
        if _count(out_tmp, "s") != n_sub or _count(out_tmp, "t") != _count(mkv, "t"):
            raise RuntimeError("字幕或字型軌數不符,原檔保留")
        for spec in ["0:a"] + [f"0:s:{i}" for i in range(n_sub)]:
            if _stream_md5(mkv, spec) != _stream_md5(out_tmp, spec):
                raise RuntimeError(f"{spec} 內容不一致,原檔保留")
        if _attachments(mkv, os.path.join(tmp, "a")) != _attachments(out_tmp, os.path.join(tmp, "b")):
            raise RuntimeError("字型附件不一致,原檔保留")

        os.replace(out_tmp, mkv)
        return os.path.getsize(mkv)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


IMG_EXT = (".jpg", ".jpeg", ".png")


def pick_cover(folder=None):
    """`folder` may also be a single image, which is then always used."""
    d = folder or paths.COVERS()
    if os.path.isfile(d):
        return d if d.lower().endswith(IMG_EXT) else None
    if not os.path.isdir(d):
        return None
    imgs = [os.path.join(d, f) for f in sorted(os.listdir(d))
            if f.lower().endswith(IMG_EXT)]
    return random.choice(imgs) if imgs else None
