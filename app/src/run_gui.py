"""Entry point. Adds bin\\ to the DLL search path before ctranslate2 loads."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from asrjp import paths  # noqa: E402

paths.apply_dll_path()

from asrjp.gui import main  # noqa: E402

if __name__ == "__main__":
    main()
