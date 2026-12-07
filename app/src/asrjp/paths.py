"""Locate bundled resources.

Works both when run from source and when frozen by PyInstaller. The payload
(models, ffmpeg, llama-server, fonts) sits next to the executable rather than
inside it - it is ~9 GB, and PyInstaller's onefile mode would extract all of
that to a temp directory on every launch.
"""
import os
import sys


def app_dir() -> str:
    """Directory holding the payload: models, bin, fonts, covers.

    Frozen, that is the folder containing the executable. From source it is the
    project's payload\\ directory, so the same layout is exercised either way.
    """
    if getattr(sys, "frozen", False):
        return os.path.dirname(sys.executable)
    if os.environ.get("ASRJP_PAYLOAD"):
        # from source, point at a built dist folder instead of keeping a
        # second 9 GB copy of the models
        return os.environ["ASRJP_PAYLOAD"]
    root = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
    payload = os.path.join(root, "payload")
    return payload if os.path.isdir(payload) else root


def res(*parts) -> str:
    return os.path.join(app_dir(), *parts)


MODELS = lambda *p: res("models", *p)
BIN = lambda *p: res("bin", *p)
FONTS = lambda *p: res("fonts", *p)
COVERS = lambda *p: res("covers", *p)

ASR_MODEL = lambda: MODELS("anime-whisper-ct2-int8")
ONSET_MODEL = lambda: MODELS("large-v3-ct2")
GGUF = lambda: _first(MODELS("galtransl"), ".gguf")

FFMPEG = lambda: BIN("ffmpeg.exe")
FFPROBE = lambda: BIN("ffprobe.exe")
LLAMA_SERVER = lambda: BIN("llama-server.exe")


def _first(folder: str, ext: str) -> str:
    if not os.path.isdir(folder):
        return ""
    for f in sorted(os.listdir(folder)):
        if f.lower().endswith(ext):
            return os.path.join(folder, f)
    return ""


def prepare_env() -> dict:
    """Environment for child processes and in-process CUDA loading.

    ctranslate2 resolves cuBLAS/cuDNN through the DLL search path; bin\\ carries
    them so the machine needs no CUDA toolkit of its own.
    """
    env = dict(os.environ)
    env["PATH"] = BIN() + os.pathsep + env.get("PATH", "")
    env["PYTHONIOENCODING"] = "utf-8"
    env["KMP_DUPLICATE_LIB_OK"] = "TRUE"
    return env


def apply_dll_path() -> None:
    """Make bin\\ visible to this process before ctranslate2 is imported."""
    b = BIN()
    if os.path.isdir(b):
        os.environ["PATH"] = b + os.pathsep + os.environ.get("PATH", "")
        if hasattr(os, "add_dll_directory"):
            try:
                os.add_dll_directory(b)
            except OSError:
                pass


def check() -> list:
    """Return a list of human-readable problems, empty when the payload is complete."""
    missing = []
    for label, path in [
        ("轉寫模型", ASR_MODEL()),
        ("起點偵測模型", ONSET_MODEL()),
        ("ffmpeg", FFMPEG()),
        ("ffprobe", FFPROBE()),
        ("llama-server", LLAMA_SERVER()),
        ("繁中字型", FONTS("NotoSansTC-VF.ttf")),
        ("日文字型", FONTS("NotoSansJP-VF.ttf")),
    ]:
        if not os.path.exists(path):
            missing.append(f"{label}: 找不到 {path}")
    if not GGUF():
        missing.append(f"翻譯模型: {MODELS('galtransl')} 內沒有 .gguf")
    return missing
