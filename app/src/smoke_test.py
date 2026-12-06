"""Verify the bundled payload works without torch and without a system CUDA
install: DLL resolution, both ASR models, the llama.cpp server, and ffmpeg."""
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from asrjp import paths

paths.apply_dll_path()

from asrjp import media, translate  # noqa: E402


def ok(label, cond, extra=""):
    print(f"  [{'OK ' if cond else 'FAIL'}] {label} {extra}")
    return cond


fails = 0
print("1. payload 完整性")
problems = paths.check()
fails += not ok("所有必要檔案齊全", not problems)
for p in problems:
    print("        " + p)

print("\n2. 確認未依賴 torch")
fails += not ok("torch 不在環境中", "torch" not in sys.modules and
                not any(os.path.isdir(os.path.join(p, "torch")) for p in sys.path if os.path.isdir(p)))

print("\n3. ctranslate2 / CUDA")
import ctranslate2  # noqa: E402
n = ctranslate2.get_cuda_device_count()
print(f"        ctranslate2 {ctranslate2.__version__}, CUDA 裝置 {n}")
device = "cuda" if n > 0 else "cpu"
fails += not ok(f"以 {device} 執行", True)

print("\n4. 轉寫模型")
from faster_whisper import WhisperModel  # noqa: E402
t0 = time.time()
m = WhisperModel(paths.ASR_MODEL(), device=device,
                 compute_type="int8_float16" if device == "cuda" else "int8")
fails += not ok("anime-whisper 載入", True, f"{time.time()-t0:.1f}s")

test_wav = os.path.join(paths.app_dir(), "..", "..", "asr-jp", "work", "test_3min.wav")
test_wav = os.path.normpath(test_wav)
if os.path.exists(test_wav):
    from faster_whisper.audio import decode_audio
    a = decode_audio(test_wav, sampling_rate=16000)[:16000 * 12]
    segs, _ = m.transcribe(a, language="ja", beam_size=5, vad_filter=False,
                           without_timestamps=True)
    txt = "".join(s.text for s in segs)
    fails += not ok("轉寫產生文字", len(txt) > 0, f"{len(txt)} 字")
else:
    print("        (找不到測試音檔,略過轉寫)")

print("\n5. 起點偵測模型(逐詞時間戳)")
t0 = time.time()
m2 = WhisperModel(paths.ONSET_MODEL(), device=device,
                  compute_type="int8_float16" if device == "cuda" else "int8")
fails += not ok("large-v3 載入", True, f"{time.time()-t0:.1f}s")
del m, m2

print("\n6. ffmpeg / ffprobe")
d = media.duration(test_wav) if os.path.exists(test_wav) else None
fails += not ok("ffprobe 可讀取時長", d is not None, f"{d:.1f}s" if d else "")

print("\n7. 翻譯伺服器")
try:
    srv = translate.start_server(gpu=(device == "cuda"), log=lambda s: print("        " + s))
    from asrjp.translate import _ask, _build
    out = _ask(srv, _build([], "こんにちは"), "こんにちは")
    fails += not ok("翻譯回應", len(out) > 0, repr(out[:30]))
finally:
    translate.stop_server()

print("\n8. 字型工具")
try:
    from fontTools.ttLib import TTFont
    f = TTFont(paths.FONTS("NotoSansTC-VF.ttf"), fontNumber=0)
    fails += not ok("fontTools 可讀取內建字型", "cmap" in f)
except Exception as e:
    fails += not ok("fontTools", False, str(e)[:80])

print(f"\n{'全部通過' if fails == 0 else str(fails) + ' 項失敗'}")
sys.exit(1 if fails else 0)
