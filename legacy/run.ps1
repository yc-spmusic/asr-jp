# Wrapper: pins ALL caches to E: so C: (only ~24GB free) is never touched.
$Root = "E:\_tools\asr-jp"
$env:HF_HOME               = "$Root\hfcache"
$env:HUGGINGFACE_HUB_CACHE = "$Root\hfcache\hub"
$env:TORCH_HOME            = "$Root\torchcache"
$env:XDG_CACHE_HOME        = "$Root\cache"
$env:UV_CACHE_DIR          = "$Root\uvcache"
$env:PYTHONIOENCODING      = "utf-8"
$env:PYTHONUTF8            = "1"
$env:KMP_DUPLICATE_LIB_OK  = "TRUE"
$env:HF_HUB_DISABLE_SYMLINKS_WARNING = "1"
# ctranslate2 needs cuBLAS/cuDNN on the DLL search path; torch already ships the right ones.
$env:PATH = (Join-Path $Root ".venv\Lib\site-packages\torch\lib") + ";" + $env:PATH
Set-Location $Root
& "$Root\.venv\Scripts\python.exe" @args
