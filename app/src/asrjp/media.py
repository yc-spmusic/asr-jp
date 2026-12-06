"""Font subsetting, MKV packaging, and directory tidying.

Packaging is MKV rather than tagged audio because an MP3's ID3 cover is an
`attached_pic` - cover-art metadata, not a video surface - and players will not
draw subtitles onto it. Subtitles are ASS rather than SRT because SRT cannot
name a font, so a device without CJK glyphs shows tofu boxes; ASS names a font
that travels with the file as a Matroska attachment.
"""
import os
import random
import re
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


def font_family(path):
    """The family name a subtitle style must use to select this font."""
    from fontTools.ttLib import TTFont
    f = TTFont(path, fontNumber=0, lazy=True)
    try:
        for nid in (16, 1):                     # typographic family first
            rec = f["name"].getName(nid, 3, 1, 0x409) or f["name"].getName(nid, 1, 0, 0)
            if rec:
                return rec.toUnicode()
    finally:
        f.close()
    raise RuntimeError(f"讀不到字型名稱:{path}")


def cleanup_stale(root):
    """Remove work folders a killed run left behind (mkv_xxxxxxxx, cover_xxxxxxxx
    beside the audio, and _SubFont.ttf at the root). Only folders whose name
    matches the generated pattern and that hold nothing but our own temp files
    are touched."""
    removed = 0
    for d, dirs, names in os.walk(root):
        for x in list(dirs):
            if not _TMP_DIR.match(x):
                continue
            p = os.path.join(d, x)
            inside = [n for _, _, ns in os.walk(p) for n in ns]
            if all(re.fullmatch(r"t\d+\.ass|out\.mkv|a\d+", n) for n in inside):
                shutil.rmtree(p, ignore_errors=True)
                dirs.remove(x)
                removed += 1
    font = os.path.join(root, "_SubFont.ttf")
    if os.path.isfile(font):
        try:
            os.remove(font)
            removed += 1
        except OSError:
            pass
    return removed


# -------------------------------------------------------------------- mkv ----

TRACKS = [(".zh.srt", "zho", "繁體中文"),
          (".bilingual.srt", "mul", "中日對照"),
          (".srt", "jpn", "日本語")]


def resolve_acodec(audio, acodec):
    """"auto": uncompressed PCM is encoded to Opus (a 27-minute WAV would
    otherwise make a 600 MB MKV); anything already compressed is copied."""
    if acodec != "auto":
        return acodec
    return "opus" if audio.lower().endswith((".wav", ".aif", ".aiff")) else "copy"


def build_mkv(audio, cover, font, out_path, acodec="auto", fps=10,
              fontname="SubFont", fontsize=42, log=print):
    base = os.path.splitext(audio)[0]
    subs = [(base + suf, lang, title) for suf, lang, title in TRACKS
            if os.path.exists(base + suf)]
    if not subs:
        return None

    tmp = _work_dir("mkv_", os.path.dirname(audio))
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
        acodec = resolve_acodec(audio, acodec)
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
    # Fit inside 1000x750, then pad anything narrower than 4:3 (square jackets,
    # tall posters) with black at the sides, and force even dimensions, which
    # yuv420p requires. A frame never narrower than 4:3 is what lets
    # subs.srt_to_ass wrap lines to one fixed width: libass sizes text by
    # frame height, so on a square or tall frame the same line ran off both
    # sides. Changing the cover later keeps the subtitles fitting.
    return ["-vf", "scale=w='min(1000,iw)':h='min(750,ih)':force_original_aspect_ratio=decrease,"
                   "pad=w='max(iw,ceil(ih*4/3))':h=ih:x=(ow-iw)/2:y=0:color=black,"
                   "scale='trunc(iw/2)*2':'trunc(ih/2)*2'",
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
    tmp = _work_dir("cover_", os.path.dirname(mkv))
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


# ----------------------------------------------------------------- covers ----
#
# Automatic order (no explicit choice): an image named after the track, then the
# album's own images (its folder, its parents up to the chosen root, and image
# subfolders such as 画像/ beside them), then the cover embedded in the audio,
# and only then the neutral bundled default. One album always gets one picture.

IMG_EXT = (".jpg", ".jpeg", ".png", ".webp", ".bmp")
AUDIO_EXT = (".mp3", ".wav", ".flac", ".m4a", ".ogg", ".opus", ".aac")

_GOOD = re.compile(r"jacket|ジャケット|cover|カバー|表紙|folder|front|main|メイン|"
                   r"key.?visual|キービジュアル|パッケージ|package", re.I)
_BAD = re.compile(r"差分|特典|bonus|back|裏|banner|バナー|sample|サンプル|thumb|サムネ|"
                  r"credit|クレジット|spine|帯|obi|logo|ロゴ|icon|アイコン|qr", re.I)
def _work_dir(prefix, parent):
    """A scratch folder beside the output whose files carry the parent's
    permissions. tempfile.mkdtemp (Python 3.12.4+ on Windows) gives its folder
    an owner-only ACL, and os.replace keeps it: an MKV made from an elevated
    session (SSH as an administrator) was then unreadable by the user."""
    import secrets
    while True:
        d = os.path.join(parent, prefix + secrets.token_hex(4))
        try:
            os.mkdir(d)
            return d
        except FileExistsError:
            continue


_TMP_DIR = re.compile(r"^(mkv|cover)_[a-z0-9_]{8}$")
_FORMAT_DIR = re.compile(r"^[\W_]*(mp3|wav|flac|m4a|ogg|opus|aac|音声|音源|audio|"
                         r"se(あり|有り|有|なし|無し|無)|bgm(あり|有り|なし|無し))\b.*$|"
                         r".*(mp3|wav|flac)(版|ver)?[\W_]*$", re.I)
MIN_IMG_BYTES = 15 * 1024          # smaller files are icons and logos, not covers


def is_image(p):
    return p.lower().endswith(IMG_EXT) and os.path.isfile(p)


def _skip_dir(name):
    return name == "_參考" or name.startswith(".") or bool(_TMP_DIR.match(name))


def _images_in(d):
    try:
        names = sorted(os.listdir(d))
    except OSError:
        return []
    return [os.path.join(d, n) for n in names if is_image(os.path.join(d, n))]


def _holds_audio(d):
    for sub, dirs, names in os.walk(d):
        dirs[:] = [x for x in dirs if not _skip_dir(x)]
        if any(n.lower().endswith(AUDIO_EXT) for n in names):
            return True
    return False


def album_images(audio_dir, root=None):
    """Images that belong to the album holding `audio_dir`.

    Looks at the folder itself, then each parent up to `root`. At every level
    the direct subfolders count too (DLsite-style RJ/画像/ next to RJ/mp3/), but
    a subfolder that holds audio is another album or disc and is skipped, so a
    library root never lends one album's art to another."""
    d = os.path.abspath(audio_dir)
    stop = os.path.abspath(root) if root else d
    while True:
        found = _images_in(d)
        try:
            subs = sorted(x for x in os.listdir(d)
                          if os.path.isdir(os.path.join(d, x)) and not _skip_dir(x))
        except OSError:
            subs = []
        for s in subs:
            p = os.path.join(d, s)
            if os.path.normcase(p) == os.path.normcase(os.path.abspath(audio_dir)):
                continue
            if not _holds_audio(p):
                found += _images_in(p)
        if found:
            return found
        parent = os.path.dirname(d)
        if os.path.normcase(d) == os.path.normcase(stop) or parent == d \
                or not os.path.normcase(d).startswith(os.path.normcase(stop)):
            return []
        d = parent


def _score(p):
    name = os.path.splitext(os.path.basename(p))[0]
    s = 0
    if _GOOD.search(name):
        s += 2
    if _BAD.search(name):
        s -= 3
    try:
        if os.path.getsize(p) < MIN_IMG_BYTES:
            s -= 5
    except OSError:
        s -= 5
    return s


def best_image(imgs):
    """Most cover-like image: named like a jacket, not a variant or bonus;
    ties go to the larger file, then to name order."""
    if not imgs:
        return None

    def size(p):
        try:
            return os.path.getsize(p)
        except OSError:
            return 0
    return sorted(imgs, key=lambda p: (-_score(p), -size(p), os.path.basename(p)))[0]


def extract_embedded(audio, out_path):
    """Write the audio's embedded cover (ID3 APIC, FLAC/M4A picture) as PNG.
    Returns out_path, or None when there is none."""
    r = _run([paths.FFPROBE(), "-v", "error", "-select_streams", "v",
              "-show_entries", "stream=index", "-of", "csv=p=0", audio])
    if not r.stdout.strip():
        return None
    r = _run([paths.FFMPEG(), "-v", "error", "-y", "-i", audio, "-map", "0:v:0",
              "-frames:v", "1", "-an", out_path])
    if r.returncode != 0 or not os.path.exists(out_path) or os.path.getsize(out_path) == 0:
        return None
    return out_path


def source_audio(path):
    """For an .mkv, the original audio beside it or filed under _參考."""
    if not path.lower().endswith(".mkv"):
        return path
    base = os.path.splitext(os.path.basename(path))[0]
    d = os.path.dirname(path)
    for folder in (d, os.path.join(d, "_參考")):
        for ext in AUDIO_EXT:
            p = os.path.join(folder, base + ext)
            if os.path.isfile(p):
                return p
    return None


class CoverPicker:
    """Chooses the picture for each file.

    choice: None or "" for automatic; a single image to use for everything; or
    a folder of images, from which each album gets one random pick.
    root: the folder being processed, the upper bound for album image search.
    """

    def __init__(self, choice=None, root=None, log=print):
        self.choice = (choice or "").strip() or None
        self.root = root
        self.log = log
        self._album = {}           # audio folder -> chosen image (or None)
        self._said = set()
        self._tmp = None

    def validate(self):
        """Human-readable problem with an explicit choice, or None."""
        c = self.choice
        if c is None:
            return None if self._default() else "內建預設封面不見了"
        if os.path.isfile(c):
            return None if c.lower().endswith(IMG_EXT) else f"不是支援的圖片格式:{c}"
        if os.path.isdir(c):
            return None if _images_in(c) else f"資料夾裡沒有圖片:{c}"
        return f"找不到:{c}"

    def _bound(self):
        """Upper limit of the album image search. Normally the chosen folder;
        one level higher when the chosen folder is only a format folder
        (RJxxxx\\mp3), so RJxxxx\\画像\\ジャケット.jpg is still found. Never higher
        than that: the folder above an album is often Downloads or a library,
        whose loose images are not this album's."""
        if not self.root:
            return None
        r = os.path.abspath(self.root)
        if _FORMAT_DIR.match(os.path.basename(r)):
            return os.path.dirname(r)
        return r

    @staticmethod
    def _default():
        return best_image(_images_in(paths.COVERS()))

    def _note(self, key, msg):
        if key not in self._said:
            self._said.add(key)
            self.log(msg)

    def pick(self, media_path):
        """-> (image path or None, short description of where it came from)"""
        c = self.choice
        if c and os.path.isfile(c):
            return c, "指定圖片"
        d = os.path.dirname(os.path.abspath(media_path))
        if c and os.path.isdir(c):
            if d not in self._album:
                self._album[d] = random.choice(_images_in(c)) if _images_in(c) else None
            return self._album[d], "指定資料夾"

        stem = os.path.splitext(os.path.basename(media_path))[0]
        for ext in IMG_EXT:
            for folder in (d, os.path.join(d, "_參考")):
                p = os.path.join(folder, stem + ext)
                if is_image(p):
                    return p, "同名圖片"

        if d not in self._album:
            self._album[d] = best_image(album_images(d, self._bound()))
        if self._album[d]:
            self._note(("album", d), f"  封面:{os.path.relpath(self._album[d], self.root or d)}")
            return self._album[d], "專輯圖片"

        audio = source_audio(media_path)
        if audio:
            if self._tmp is None:
                self._tmp = tempfile.mkdtemp(prefix="asrjp_cover_")
            out = os.path.join(self._tmp, f"{len(os.listdir(self._tmp))}.png")
            if extract_embedded(audio, out):
                return out, "內嵌封面"

        self._note(("default", d), f"  {os.path.basename(d)}:找不到專輯圖片或內嵌封面,用內建預設封面")
        return self._default(), "內建預設"

    def close(self):
        if self._tmp:
            shutil.rmtree(self._tmp, ignore_errors=True)
            self._tmp = None


def pick_cover(folder=None):
    """Kept for callers that only need one image: explicit file, random from an
    explicit folder, or the bundled default."""
    if folder and os.path.isfile(folder):
        return folder if folder.lower().endswith(IMG_EXT) else None
    if folder:
        imgs = _images_in(folder) if os.path.isdir(folder) else []
        return random.choice(imgs) if imgs else None
    return CoverPicker._default()
