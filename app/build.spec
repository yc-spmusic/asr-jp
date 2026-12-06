# PyInstaller spec - onedir, two executables sharing one _internal folder.
#
# Deliberately NOT onefile: the payload (models, CUDA DLLs, ffmpeg) is ~8.9 GB
# and lives beside the executable. onefile would extract everything to a temp
# directory on every launch, which at this size is unusable.
import os

block_cipher = None
SRC = os.path.join(os.getcwd(), "src")

HIDDEN = [
    "asrjp", "asrjp.gui", "asrjp.pipeline", "asrjp.asr", "asrjp.translate",
    "asrjp.media", "asrjp.subs", "asrjp.paths", "asrjp.energyseg",
    "faster_whisper", "ctranslate2", "opencc",
    "fontTools.ttLib", "fontTools.varLib.instancer",
    "fontTools.subset", "fontTools.merge", "fontTools.misc.plistlib",
    "tkinter", "tkinter.ttk", "tkinter.filedialog", "tkinter.messagebox",
]

# torch is not used at run time - faster-whisper goes through ctranslate2, and
# the cuBLAS/cuDNN DLLs ship in bin\. Excluding it saves ~4.4 GB.
EXCLUDE = ["torch", "torchaudio", "transformers", "accelerate",
           "matplotlib", "scipy", "pandas", "IPython", "pytest"]


def analysis(script):
    return Analysis([os.path.join(SRC, script)], pathex=[SRC], binaries=[], datas=[],
                    hiddenimports=HIDDEN, hookspath=[], runtime_hooks=[],
                    excludes=EXCLUDE, cipher=block_cipher, noarchive=False)


a_gui = analysis("run_gui.py")
a_cli = analysis("run_cli.py")

MERGE((a_gui, "run_gui", "音聲字幕化"), (a_cli, "run_cli", "自我檢查"))

pyz_gui = PYZ(a_gui.pure, a_gui.zipped_data, cipher=block_cipher)
pyz_cli = PYZ(a_cli.pure, a_cli.zipped_data, cipher=block_cipher)

exe_gui = EXE(pyz_gui, a_gui.scripts, [], exclude_binaries=True,
              name="音聲字幕化", debug=False, strip=False, upx=False, console=False)

exe_cli = EXE(pyz_cli, a_cli.scripts, [], exclude_binaries=True,
              name="自我檢查", debug=False, strip=False, upx=False, console=True)

coll = COLLECT(exe_gui, a_gui.binaries, a_gui.zipfiles, a_gui.datas,
               exe_cli, a_cli.binaries, a_cli.zipfiles, a_cli.datas,
               strip=False, upx=False, name="音聲字幕化")
