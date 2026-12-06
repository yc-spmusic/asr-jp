"""End-to-end run over a folder tree.

Stages are chained inside one process: the 6 GB-class GPU cannot hold the
transcription and translation models at once, so they are loaded and released
in sequence rather than run in parallel.
"""
import contextlib
import os

from . import paths, asr, translate, media

AUDIO_EXT = (".mp3", ".wav", ".flac", ".m4a", ".ogg")


def find_folders(root, exts):
    """Folders that directly contain audio, skipping any _參考 archive."""
    out = []
    for d, dirs, names in os.walk(root):
        dirs[:] = [x for x in dirs if x != "_參考"]
        if any(n.lower().endswith(exts) for n in names):
            out.append(d)
    return sorted(out)


class Busy(RuntimeError):
    """Another copy is already working: two runs together exhaust GPU memory."""


BUSY_MSG = ("另一個音聲字幕化正在處理音檔。兩個同時跑會讓顯示卡記憶體不足"
            "(CUDA out of memory),請等它完成或先關掉它再開始。")


LOCK_NAME = r"Global\asrjp_run"


@contextlib.contextmanager
def gpu_lock():
    """One run per machine. A named mutex, not a lock file: Windows drops it
    when the holder exits or crashes, so a killed run never blocks the next.
    Global namespace so a run started over SSH and one on the desktop see each other."""
    if os.name != "nt":
        yield
        return
    import ctypes
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.CreateMutexW.restype = ctypes.c_void_p
    k32.CloseHandle.argtypes = [ctypes.c_void_p]
    h = k32.CreateMutexW(None, False, LOCK_NAME)
    taken = ctypes.get_last_error() == 183          # ERROR_ALREADY_EXISTS
    try:
        if taken:
            raise Busy(BUSY_MSG)
        yield
    finally:
        if h:
            k32.CloseHandle(h)


def run(*args, **kwargs):
    with gpu_lock():
        return _run(*args, **kwargs)


def _run(root, exts=(".mp3",), device="cuda", make_mkv=True, tidy=True,
         acodec="auto", cover_dir=None, log=print, progress=None, should_stop=None,
         only=None):
    """Returns a summary dict. `log` receives progress lines; `should_stop`
    is polled between files so the GUI can cancel.

    `progress(i, n, stage, j=0, m=0, unit="")`: working on file i of n, with
    j of m units of that file done. n == 0 means a wait of unknown length and
    `stage` describes it.

    `only`: process just these files. `root` is still the album folder, so
    cover art in a sibling folder such as 画像/ is found."""
    progress = progress or (lambda *a, **k: None)
    exts = tuple(e.lower() for e in exts)
    progress(0, 0, "搜尋音檔…")
    stale = media.cleanup_stale(root)
    if stale:
        log(f"清掉上次中斷留下的暫存 {stale} 項")
    if only:
        files = [os.path.abspath(f) for f in only]
        outside = [f for f in files if not _inside(f, root)]
        if outside:
            raise ValueError(f"指定的檔案不在 {root} 底下: {outside[0]}")
        missing = [f for f in files if not os.path.isfile(f)]
        if missing:
            raise FileNotFoundError(f"找不到檔案: {missing[0]}")
        folders = sorted({os.path.dirname(f) for f in files})
        if tidy:
            log("指定檔案時不整理目錄(其他檔案不動)")
            tidy = False
    else:
        folders = find_folders(root, exts)
        files = [os.path.join(d, f) for d in folders
                 for f in sorted(os.listdir(d)) if f.lower().endswith(exts)]
    if not files:
        log("找不到符合的音檔")
        return {"files": 0}

    total_min = 0.0
    for k, f in enumerate(files, 1):
        progress(k, len(files), "讀取音檔長度")
        dur = media.duration(f)
        if dur:
            total_min += dur / 60
    log(f"{len(files)} 個音檔,合計 {total_min:.1f} 分鐘,分佈在 {len(folders)} 個資料夾")
    log(f"預估:轉寫約 {total_min/3.0:.0f} 分,翻譯約 {total_min*11.5*0.7/60:.0f} 分")

    done = {"files": len(files), "transcribed": 0, "translated": 0,
            "mkv": 0, "failed": [], "stopped": False}

    # ---- stage 1: transcribe ----
    log("\n=== 轉寫 ===")
    for i, f in enumerate(files, 1):
        if should_stop and should_stop():
            done["stopped"] = True
            return done
        log(f"[{i}/{len(files)}] {os.path.basename(f)}")
        progress(i, len(files), "轉寫")
        step = lambda j, m, unit, i=i: progress(i, len(files), "轉寫", j, m, unit)
        try:
            if asr.transcribe(f, os.path.dirname(f), device=device, log=log, step=step):
                done["transcribed"] += 1
        except Exception as e:
            log(f"  失敗: {e}")
            done["failed"].append((f, "轉寫", str(e)))
        progress(i, len(files), "轉寫", 1, 1)
    asr.release()

    if should_stop and should_stop():
        done["stopped"] = True
        return done

    # ---- stage 2: translate ----
    log("\n=== 翻譯 ===")
    progress(0, 0, "啟動翻譯伺服器…")
    server = translate.start_server(gpu=(device == "cuda"), log=log)
    try:
        for i, f in enumerate(files, 1):
            if should_stop and should_stop():
                done["stopped"] = True
                return done
            base = os.path.splitext(f)[0]
            if not os.path.exists(base + ".srt") or os.path.exists(base + ".zh.srt"):
                progress(i, len(files), "翻譯", 1, 1)
                continue
            log(f"[{i}/{len(files)}] {os.path.basename(f)}")
            progress(i, len(files), "翻譯")
            step = lambda j, m, i=i: progress(i, len(files), "翻譯", j, m, "句")
            try:
                translate.translate_srt(base + ".srt", base, server, log=log, progress=step)
                done["translated"] += 1
            except Exception as e:
                log(f"  失敗: {e}")
                done["failed"].append((f, "翻譯", str(e)))
            progress(i, len(files), "翻譯", 1, 1)
    finally:
        translate.stop_server()

    if not make_mkv:
        return done

    # ---- stage 3: font + package ----
    log("\n=== 字型與封裝 ===")
    picker = media.CoverPicker(cover_dir, root=root, log=log)
    problem = picker.validate()
    if problem:
        log(f"封面設定有問題,略過封裝:{problem}")
        return done
    font = os.path.join(root, "_SubFont.ttf")
    fontname = "SubFont"
    progress(0, 0, "產生字型…")
    try:
        media.build_font([root], font, name=fontname, log=log)
    except Exception as e:
        font = paths.FONTS("NotoSansTC-VF.ttf")
        fontname = media.font_family(font)      # the style must name the font it ships with
        log(f"字型產生失敗,改用內建完整字型 {fontname}: {e}")

    try:
        for i, f in enumerate(files, 1):
            if should_stop and should_stop():
                done["stopped"] = True
                return done
            out = os.path.splitext(f)[0] + ".mkv"
            if os.path.exists(out):
                progress(i, len(files), "封裝", 1, 1)
                continue
            progress(i, len(files), "封裝")
            try:
                cover, src = picker.pick(f)
                if not cover:
                    raise RuntimeError("找不到可用的封面圖")
                size = media.build_mkv(f, cover, font, out, acodec=acodec,
                                       fontname=fontname, log=log)
                if size:
                    done["mkv"] += 1
                    log(f"[{i}/{len(files)}] {os.path.basename(out)}  {size/1048576:.1f} MB"
                        f"  ({src})")
            except Exception as e:
                log(f"  封裝失敗 {os.path.basename(f)}: {e}")
                done["failed"].append((f, "封裝", str(e)))
            progress(i, len(files), "封裝", 1, 1)

        if tidy:
            log("\n=== 整理 ===")
            progress(0, 0, "整理目錄…")
            media.reorganize(root, log=log)
    finally:
        picker.close()
        if os.path.dirname(font) == root and os.path.exists(font):
            try:
                os.remove(font)
            except OSError:
                pass

    return done


def _inside(path, root):
    root = os.path.abspath(root)
    return os.path.commonpath([os.path.abspath(path), root]) == root


def find_mkvs(root):
    out = []
    for d, dirs, names in os.walk(root):
        dirs[:] = [x for x in dirs if x != "_參考" and not x.startswith(("mkv_", "cover_"))]
        out += [os.path.join(d, n) for n in sorted(names) if n.lower().endswith(".mkv")]
    return out


def recover(root, cover_dir=None, log=print, progress=None, should_stop=None):
    """Give already-packaged MKVs a new picture. No transcription or
    translation - only the video track is rebuilt."""
    files = find_mkvs(root)
    done = {"mode": "cover", "files": len(files), "cover": 0,
            "failed": [], "stopped": False}
    if not files:
        log("找不到 MKV")
        return done
    picker = media.CoverPicker(cover_dir, root=root, log=log)
    problem = picker.validate()
    if problem:
        log(f"封面設定有問題:{problem}")
        return done
    log(f"{len(files)} 個 MKV,開始更換封面")
    try:
        for i, f in enumerate(files, 1):
            if should_stop and should_stop():
                done["stopped"] = True
                return done
            if progress:
                progress(i, len(files), "更換封面")
            try:
                cover, src = picker.pick(f)
                if not cover:
                    raise RuntimeError("找不到可用的封面圖")
                size = media.replace_cover(f, cover)
                done["cover"] += 1
                log(f"[{i}/{len(files)}] {os.path.relpath(f, root)}  ← {os.path.basename(cover)}"
                    f" ({src})  {size/1048576:.1f} MB")
            except Exception as e:
                log(f"[{i}/{len(files)}] {os.path.relpath(f, root)}  失敗: {e}")
                done["failed"].append((f, "封面", str(e)))
            if progress:
                progress(i, len(files), "更換封面", 1, 1)
    finally:
        picker.close()
    return done
