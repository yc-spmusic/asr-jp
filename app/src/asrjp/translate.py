"""Translation via a local llama.cpp server running the SakuraLLM GalTransl model.

Three things are deliberately kept away from the model, because they are
deterministic mappings and a sampling model will not reproduce them identically:
onomatopoeia (translated once per distinct form, then applied by lookup),
numbers (verified against the source sequence), and repeated lines (memoised).
"""
import atexit
import os
import re
import socket
import subprocess
import tempfile
import time
import urllib.request
import json
from collections import Counter

from . import paths
from .subs import ONOMA_FULL, read_srt, rep_ratio

SYS = ("你是一个轻小说翻译模型，可以流畅通顺地以日本轻小说的风格将日文翻译成简体中文，"
       "并联系上下文正确使用人称代词，不擅自添加原文中没有的代词。")

KANJI_NUM = {"〇": "0", "零": "0", "一": "1", "二": "2", "三": "3", "四": "4",
             "五": "5", "六": "6", "七": "7", "八": "8", "九": "9", "十": "10"}
CJK = "一-鿿"
_server = None


# ---------------------------------------------------------------- server ----

def _free_port():
    """A port nothing is listening on. A fixed 8080 collides with any other
    local server, and the failure looked like the model itself was broken."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


_job = None


def _tie_to_this_process(proc):
    """Put the server in a Windows job object that is killed when this process
    goes away for any reason - closed window, crash, Task Manager - so an
    orphaned llama-server can never keep holding VRAM."""
    global _job
    if os.name != "nt":
        return
    try:
        import ctypes
        from ctypes import wintypes
        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        k32.CreateJobObjectW.restype = wintypes.HANDLE
        k32.CreateJobObjectW.argtypes = [wintypes.LPVOID, wintypes.LPCWSTR]
        k32.SetInformationJobObject.argtypes = [wintypes.HANDLE, ctypes.c_int,
                                                wintypes.LPVOID, wintypes.DWORD]
        k32.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]

        class BASIC(ctypes.Structure):
            _fields_ = [("PerProcessUserTimeLimit", ctypes.c_int64),
                        ("PerJobUserTimeLimit", ctypes.c_int64),
                        ("LimitFlags", wintypes.DWORD),
                        ("MinimumWorkingSetSize", ctypes.c_size_t),
                        ("MaximumWorkingSetSize", ctypes.c_size_t),
                        ("ActiveProcessLimit", wintypes.DWORD),
                        ("Affinity", ctypes.c_size_t),
                        ("PriorityClass", wintypes.DWORD),
                        ("SchedulingClass", wintypes.DWORD)]

        class IO(ctypes.Structure):
            _fields_ = [(n, ctypes.c_uint64) for n in
                        ("ReadOperationCount", "WriteOperationCount", "OtherOperationCount",
                         "ReadTransferCount", "WriteTransferCount", "OtherTransferCount")]

        class EXTENDED(ctypes.Structure):
            _fields_ = [("BasicLimitInformation", BASIC), ("IoInfo", IO),
                        ("ProcessMemoryLimit", ctypes.c_size_t),
                        ("JobMemoryLimit", ctypes.c_size_t),
                        ("PeakProcessMemoryUsed", ctypes.c_size_t),
                        ("PeakJobMemoryUsed", ctypes.c_size_t)]

        if _job is None:
            job = k32.CreateJobObjectW(None, None)
            if not job:
                return
            info = EXTENDED()
            info.BasicLimitInformation.LimitFlags = 0x2000   # KILL_ON_JOB_CLOSE
            if not k32.SetInformationJobObject(job, 9, ctypes.byref(info), ctypes.sizeof(info)):
                return
            _job = job
        k32.AssignProcessToJobObject(_job, wintypes.HANDLE(int(proc._handle)))
    except Exception:
        pass                                  # best effort; stop_server still runs


def _tail(path, n=600):
    try:
        with open(path, "rb") as fh:
            fh.seek(0, 2)
            fh.seek(max(0, fh.tell() - n))
            return fh.read().decode("utf-8", "replace").strip().splitlines()[-3:]
    except OSError:
        return []


_errlog = None


def start_server(gpu=True, port=None, log=print, timeout=180, parallel=1, ctx=4096):
    """`parallel` slots share the KV cache, so the context is sized ctx per slot."""
    global _server, _errlog
    stop_server()
    port = port or _free_port()
    gguf = paths.GGUF()
    args = [paths.LLAMA_SERVER(), "-m", gguf, "-c", str(ctx * parallel),
            "-np", str(parallel),
            "-ngl", "99" if gpu else "0", "--host", "127.0.0.1", "--port", str(port)]
    log(f"啟動翻譯伺服器({'GPU' if gpu else 'CPU'})…")
    fd, _errlog = tempfile.mkstemp(prefix="asrjp_llama_", suffix=".log")
    err = os.fdopen(fd, "wb")
    try:
        _server = subprocess.Popen(args, env=paths.prepare_env(),
                                   stdout=subprocess.DEVNULL, stderr=err,
                                   creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    finally:
        err.close()
    _tie_to_this_process(_server)
    url = f"http://127.0.0.1:{port}/health"
    deadline = time.time() + timeout
    while time.time() < deadline:
        time.sleep(1)
        if _server.poll() is not None:
            why = " / ".join(_tail(_errlog)) or f"結束代碼 {_server.returncode}"
            stop_server()
            raise RuntimeError(f"翻譯伺服器啟動後隨即結束:{why}")
        try:
            with urllib.request.urlopen(url, timeout=3) as r:
                if json.loads(r.read()).get("status") == "ok":
                    log("翻譯伺服器就緒")
                    return f"http://127.0.0.1:{port}"
        except Exception:
            pass
    stop_server()
    raise RuntimeError("翻譯伺服器在時限內未就緒")


def stop_server():
    global _server, _errlog
    if _server and _server.poll() is None:
        _server.terminate()
        try:
            _server.wait(timeout=10)
        except subprocess.TimeoutExpired:
            _server.kill()
    _server = None
    if _errlog:
        try:
            os.remove(_errlog)
        except OSError:
            pass
        _errlog = None


atexit.register(stop_server)


# ----------------------------------------------------------------- prompt ----

def _post(server, prompt, budget, penalty):
    body = json.dumps({
        "prompt": prompt, "temperature": 0.0, "top_k": 1, "top_p": 1.0,
        "repeat_penalty": penalty, "n_predict": budget,
        "stop": ["<|im_end|>", "<|im_start|>"],
    }).encode()
    req = urllib.request.Request(f"{server}/completion", data=body,
                                 headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=180) as r:
        return json.loads(r.read())["content"].strip()


def _build(history, text):
    p = f"<|im_start|>system\n{SYS}<|im_end|>\n"
    for src, dst in history:
        p += (f"<|im_start|>user\n将下面的日文文本翻译成中文：{src}<|im_end|>\n"
              f"<|im_start|>assistant\n{dst}<|im_end|>\n")
    return p + f"<|im_start|>user\n将下面的日文文本翻译成中文：{text}<|im_end|>\n<|im_start|>assistant\n"


def _collapse(t, n=3, keep=3):
    if len(t) < n * 3:
        return t
    g, c = Counter([t[i:i + n] for i in range(len(t) - n + 1)]).most_common(1)[0]
    if c <= keep:
        return t
    parts = t.split(g)
    return (g.join(parts[:keep + 1])).strip() or t[:40]


def _ask(server, prompt, src):
    """Greedy decoding with no repetition penalty degenerates into loops - it can
    run to the token limit and fill the screen. Cap the budget to what a subtitle
    line plausibly needs, detect the loop, retry with a penalty (still
    deterministic), and only then collapse."""
    budget = max(48, min(256, len(src) * 3 + 24))
    limit = max(40, 3 * len(src))
    out = _post(server, prompt, budget, 1.0)
    if len(out) <= limit and rep_ratio(out) <= 0.5:
        return out
    out = _post(server, prompt, budget, 1.15)
    if len(out) <= limit and rep_ratio(out) <= 0.5:
        return out
    return _collapse(out)


# ---------------------------------------------------------------- numbers ----

def _nums(s, loose=False):
    out = []
    for m in re.finditer(r"\d+|[" + "".join(KANJI_NUM) + "]", s):
        tok = m.group(0)
        if tok.isdigit():
            out.append(tok)
            continue
        if not loose:
            i, j = m.start(), m.end()
            prev = s[i - 1] if i else ""
            nxt = s[j] if j < len(s) else ""
            # a kanji numeral glued to other kanji is part of a word, not a count
            if re.match(f"[{CJK}]", prev) or re.match(f"[{CJK}]", nxt):
                continue
        out.append(KANJI_NUM[tok])
    return out


def _to_arabic(s):
    def rep(m):
        i, j = m.start(), m.end()
        prev = s[i - 1] if i else ""
        nxt = s[j] if j < len(s) else ""
        if re.match(f"[{CJK}]", prev) or re.match(f"[{CJK}]", nxt):
            return m.group(0)      # 第五天 stays Chinese; only standalone counts convert
        return KANJI_NUM[m.group(0)]
    return re.sub(r"[" + "".join(KANJI_NUM) + "]", rep, s)


# ------------------------------------------------------------------- main ----

def translate_srt(srt_path, out_base, server, context=8, log=print, progress=None):
    from opencc import OpenCC
    cc = OpenCC("s2twp")          # the model emits Simplified; deliver Taiwan Traditional

    cues = read_srt(srt_path)
    if not cues:
        return None

    forms = sorted({t for _, t in cues if ONOMA_FULL.match(t)})
    table = {}
    if progress:
        progress(0, len(cues))
    for f in forms:
        table[f] = cc.convert(_ask(server, _build([], f), f))
    log(f"  狀聲詞 {len(forms)} 種各翻譯一次,全檔查表套用")

    memory, results, history = {}, [], []
    for i, (timing, src) in enumerate(cues, 1):
        if src in table:
            dst = table[src]
        elif src in memory:
            dst = memory[src]
        else:
            dst = _to_arabic(cc.convert(_ask(server, _build(history, src), src)))
            ja = _nums(src)
            if ja and _nums(dst) != ja:
                if len(_nums(dst)) == len(ja):
                    it = iter(ja)
                    dst = re.sub(r"\d+", lambda m: next(it), dst)
                else:
                    strict = (f"将下面的日文文本翻译成中文，其中的数字必须原样保留、"
                              f"不得增减（依次为：{'、'.join(ja)}）：{src}")
                    retry = _to_arabic(cc.convert(_ask(server, _build(history, strict), src)))
                    if _nums(retry) == ja:
                        dst = retry
            memory[src] = dst
            history = (history + [(src, dst)])[-context:]
        results.append((timing, src, dst))
        if progress:
            progress(i, len(cues))

    with open(out_base + ".zh.srt", "w", encoding="utf-8-sig", newline="\r\n") as f:
        for i, (t, s, d) in enumerate(results, 1):
            f.write(f"{i}\n{t}\n{d}\n\n")
    with open(out_base + ".bilingual.srt", "w", encoding="utf-8-sig", newline="\r\n") as f:
        for i, (t, s, d) in enumerate(results, 1):
            f.write(f"{i}\n{t}\n{d}\n{s}\n\n")

    seen = {}
    for _, s, d in results:
        seen.setdefault(s, set()).add(d)
    stats = {
        "cues": len(results),
        "inconsistent": sum(1 for v in seen.values() if len(v) > 1),
        "num_mismatch": sum(1 for _, s, d in results
                            if _nums(s) and not all(n in _nums(d, loose=True) for n in _nums(s))),
        "longest": max((len(d) for _, _, d in results), default=0),
    }
    log(f"  {stats['cues']} 條 | 譯法不一致 {stats['inconsistent']} | "
        f"數字不符 {stats['num_mismatch']} | 最長 {stats['longest']} 字")
    return stats
