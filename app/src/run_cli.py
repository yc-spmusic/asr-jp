"""Console entry point: self-diagnosis and headless batch runs.

Ships alongside the GUI so a new machine can be checked before a long batch is
started, and so the pipeline can be driven from a script or scheduled task.
"""
import argparse
import os
import sys
import time


def _utf8_console():
    """A frozen console app inherits the system code page (CP950 on a Chinese
    Windows), which turns UTF-8 output into mojibake. Switch both the console
    and the streams to UTF-8."""
    if sys.platform != "win32":
        return
    try:
        import ctypes
        ctypes.windll.kernel32.SetConsoleOutputCP(65001)
        ctypes.windll.kernel32.SetConsoleCP(65001)
    except Exception:
        pass
    for s in (sys.stdout, sys.stderr):
        try:
            s.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass


_utf8_console()

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from asrjp import paths  # noqa: E402

paths.apply_dll_path()


def cmd_check(args):
    fails = 0

    def ok(label, cond, extra=""):
        nonlocal fails
        print(f"  [{'OK ' if cond else '失敗'}] {label} {extra}")
        if not cond:
            fails += 1
        return cond

    print("程式目錄:", paths.app_dir())
    print("\n1. 檔案完整性")
    problems = paths.check()
    ok("必要檔案齊全", not problems)
    for p in problems:
        print("       " + p)
    if problems:
        print("\n檔案不完整,後續檢查略過。")
        return 1

    print("\n2. 運算裝置")
    import ctranslate2
    n = ctranslate2.get_cuda_device_count()
    print(f"       ctranslate2 {ctranslate2.__version__}")
    if n > 0:
        ok("偵測到 CUDA 裝置", True, f"{n} 個")
        device = "cuda"
    else:
        print("  [注意] 未偵測到 NVIDIA GPU,將以 CPU 執行(慢 10-20 倍)")
        device = "cpu"

    print("\n3. 模型載入")
    from faster_whisper import WhisperModel
    ct = "int8_float16" if device == "cuda" else "int8"
    t0 = time.time()
    m1 = WhisperModel(paths.ASR_MODEL(), device=device, compute_type=ct)
    ok("轉寫模型", True, f"{time.time()-t0:.1f}s")
    t0 = time.time()
    m2 = WhisperModel(paths.ONSET_MODEL(), device=device, compute_type=ct)
    ok("起點偵測模型", True, f"{time.time()-t0:.1f}s")
    del m1, m2

    print("\n4. ffmpeg")
    from asrjp import media
    r = media._run([paths.FFMPEG(), "-version"])
    ok("ffmpeg 可執行", r.returncode == 0,
       r.stdout.splitlines()[0][:60] if r.stdout else "")

    print("\n5. 翻譯伺服器")
    from asrjp import translate
    try:
        srv = translate.start_server(gpu=(device == "cuda"),
                                     log=lambda s: print("       " + s))
        from asrjp.translate import _ask, _build
        out = _ask(srv, _build([], "こんにちは"), "こんにちは")
        ok("翻譯回應", bool(out), repr(out[:20]))
    except Exception as e:
        ok("翻譯伺服器", False, str(e)[:100])
    finally:
        translate.stop_server()

    print("\n6. 字型工具")
    try:
        from fontTools.ttLib import TTFont
        f = TTFont(paths.FONTS("NotoSansTC-VF.ttf"), fontNumber=0)
        ok("fontTools", "cmap" in f)
    except Exception as e:
        ok("fontTools", False, str(e)[:80])

    print(f"\n{'全部通過,可以開始使用。' if fails == 0 else f'{fails} 項失敗。'}")
    return 1 if fails else 0


def cmd_run(args):
    from asrjp import pipeline
    import ctranslate2
    device = args.device
    if device == "auto":
        device = "cuda" if ctranslate2.get_cuda_device_count() > 0 else "cpu"
    print(f"資料夾: {args.folder}")
    print(f"裝置:   {device}")
    t0 = time.time()
    try:
        result = pipeline.run(
            root=args.folder,
            exts=tuple(args.ext.split(",")),
            device=device,
            make_mkv=not args.no_mkv,
            tidy=not args.no_tidy,
            acodec=args.acodec,
            cover_dir=args.covers,
            only=args.only or None,
            log=lambda s: print(s, flush=True),
        )
    except (pipeline.Busy, ValueError, FileNotFoundError) as e:
        print(e)
        return 2
    print(f"\n=== 完成,耗時 {(time.time()-t0)/60:.1f} 分 ===")
    print(f"  音檔 {result['files']} | 轉寫 {result['transcribed']} | "
          f"翻譯 {result['translated']} | MKV {result['mkv']}")
    for f, stage, err in result["failed"]:
        print(f"  [{stage}] {os.path.basename(f)}: {err[:120]}")
    return 1 if result["failed"] else 0


def cmd_cover(args):
    from asrjp import pipeline
    print(f"資料夾: {args.folder}")
    print(f"封面:   {args.covers or '自動'}")
    result = pipeline.recover(args.folder, cover_dir=args.covers,
                              log=lambda s: print(s, flush=True))
    print(f"\n=== 完成 === MKV {result['files']} | 已換封面 {result['cover']}")
    for f, stage, err in result["failed"]:
        print(f"  [{stage}] {os.path.basename(f)}: {err[:120]}")
    return 1 if result["failed"] else 0


COVERS_HELP = ("不給=自動(同名圖片 → 專輯資料夾的圖片 → 音檔內嵌封面 → 內建預設);"
               "給圖片資料夾=每張專輯隨機一張;給單張圖片=全部用這張")


def main():
    ap = argparse.ArgumentParser(prog="音聲字幕化", description="日語音聲轉繁中字幕")
    sub = ap.add_subparsers(dest="cmd")

    sub.add_parser("check", help="檢查環境與模型是否可用")

    r = sub.add_parser("run", help="處理一個資料夾")
    r.add_argument("folder")
    r.add_argument("--ext", default=".mp3")
    r.add_argument("--device", default="auto", choices=["auto", "cuda", "cpu"])
    r.add_argument("--acodec", default="auto", choices=["auto", "copy", "opus", "flac"],
                   help="auto: wav 轉 opus,其他直接複製")
    r.add_argument("--covers", default=None, help=COVERS_HELP)
    r.add_argument("--no-mkv", action="store_true")
    r.add_argument("--no-tidy", action="store_true")
    r.add_argument("--only", action="append", metavar="FILE",
                   help="只處理這個檔案(可重複);folder 仍給作品最上層,封面才找得到")

    c = sub.add_parser("cover", help="更換已完成 MKV 的封面(不重新轉寫或翻譯)")
    c.add_argument("folder")
    c.add_argument("--covers", default=None, help=COVERS_HELP)

    args = ap.parse_args()
    if args.cmd == "run":
        return cmd_run(args)
    if args.cmd == "cover":
        return cmd_cover(args)
    return cmd_check(args)


if __name__ == "__main__":
    sys.exit(main())
