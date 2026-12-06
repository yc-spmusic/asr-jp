"""Tkinter front end.

The pipeline runs on a worker thread and pushes log lines through a queue that
the Tk main loop drains, so the window stays responsive during the hours a large
batch can take.
"""
import os
import queue
import threading
import traceback
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

from . import paths

APP = "日語音聲字幕化"


class App:
    def __init__(self, root):
        self.root = root
        root.title(APP)
        root.geometry("880x620")
        root.minsize(760, 520)

        self.q = queue.Queue()
        self.worker = None
        self.stop_flag = threading.Event()

        self._build()
        self._pump()
        root.protocol("WM_DELETE_WINDOW", self._on_close)

        problems = paths.check()
        if problems:
            self.log("內容不完整,請確認以下檔案:")
            for p in problems:
                self.log("  " + p)
            self.btn_run.config(state="disabled")
        else:
            self.log(f"就緒。程式目錄:{paths.app_dir()}")
            self.log("選擇音檔資料夾後按「開始」。子資料夾會一併處理。")

    # ------------------------------------------------------------ layout ----
    def _build(self):
        pad = {"padx": 8, "pady": 4}
        top = ttk.Frame(self.root)
        top.pack(fill="x", **pad)

        ttk.Label(top, text="音檔資料夾").grid(row=0, column=0, sticky="w")
        self.folder = tk.StringVar()
        ttk.Entry(top, textvariable=self.folder).grid(row=0, column=1, sticky="ew", padx=6)
        ttk.Button(top, text="瀏覽…", command=self._pick_folder).grid(row=0, column=2)

        ttk.Label(top, text="封面圖").grid(row=1, column=0, sticky="w", pady=(6, 0))
        self.covers = tk.StringVar(value="")
        ttk.Entry(top, textvariable=self.covers).grid(row=1, column=1, sticky="ew", padx=6, pady=(6, 0))
        ttk.Button(top, text="資料夾…", command=self._pick_covers).grid(row=1, column=2, pady=(6, 0))
        ttk.Button(top, text="單張圖…", command=self._pick_cover_file).grid(row=1, column=3, padx=(4, 0), pady=(6, 0))
        ttk.Button(top, text="自動", command=lambda: self.covers.set("")).grid(row=1, column=4, padx=(4, 0), pady=(6, 0))
        ttk.Label(top, text="留空=自動:同名圖片 → 專輯資料夾的圖片 → 音檔內嵌封面 → 內建預設",
                  foreground="#666").grid(row=2, column=1, columnspan=4, sticky="w", padx=6)
        top.columnconfigure(1, weight=1)

        opts = ttk.LabelFrame(self.root, text="選項")
        opts.pack(fill="x", **pad)

        ttk.Label(opts, text="音檔格式").grid(row=0, column=0, sticky="w", padx=8, pady=6)
        self.ext = tk.StringVar(value=".mp3")
        ttk.Combobox(opts, textvariable=self.ext, width=14, state="readonly",
                     values=[".mp3", ".wav", ".mp3,.wav"]).grid(row=0, column=1, sticky="w")

        ttk.Label(opts, text="MKV 音訊").grid(row=0, column=2, sticky="w", padx=(20, 8))
        self.acodec = tk.StringVar(value="auto")
        ttk.Combobox(opts, textvariable=self.acodec, width=14, state="readonly",
                     values=["auto", "copy", "opus", "flac"]).grid(row=0, column=3, sticky="w")

        ttk.Label(opts, text="運算裝置").grid(row=0, column=4, sticky="w", padx=(20, 8))
        self.device = tk.StringVar(value="cuda")
        ttk.Combobox(opts, textvariable=self.device, width=10, state="readonly",
                     values=["cuda", "cpu"]).grid(row=0, column=5, sticky="w", padx=(0, 8))

        self.mkv = tk.BooleanVar(value=True)
        self.tidy = tk.BooleanVar(value=True)
        ttk.Checkbutton(opts, text="封裝成 MKV(內嵌字幕與字型)",
                        variable=self.mkv).grid(row=1, column=0, columnspan=3, sticky="w", padx=8, pady=(0, 8))
        ttk.Checkbutton(opts, text="整理目錄(其餘檔案收進 _參考)",
                        variable=self.tidy).grid(row=1, column=3, columnspan=3, sticky="w", pady=(0, 8))

        bar = ttk.Frame(self.root)
        bar.pack(fill="x", **pad)
        self.btn_run = ttk.Button(bar, text="開始", command=self._start)
        self.btn_run.pack(side="left")
        self.btn_cover = ttk.Button(bar, text="更換封面", command=self._start_cover)
        self.btn_cover.pack(side="left", padx=(6, 0))
        self.btn_stop = ttk.Button(bar, text="停止", command=self._stop, state="disabled")
        self.btn_stop.pack(side="left", padx=6)
        self.status = tk.StringVar(value="")
        ttk.Label(bar, textvariable=self.status).pack(side="left", padx=12)

        self.pb = ttk.Progressbar(self.root, mode="determinate")
        self.pb.pack(fill="x", padx=8)

        frame = ttk.Frame(self.root)
        frame.pack(fill="both", expand=True, **pad)
        self.txt = tk.Text(frame, wrap="none", height=20,
                           font=("Consolas", 9), state="disabled")
        sb = ttk.Scrollbar(frame, command=self.txt.yview)
        self.txt.configure(yscrollcommand=sb.set)
        self.txt.pack(side="left", fill="both", expand=True)
        sb.pack(side="right", fill="y")

    # ------------------------------------------------------------ actions ----
    def _pick_folder(self):
        d = filedialog.askdirectory(title="選擇音檔資料夾")
        if d:
            self.folder.set(os.path.normpath(d))

    def _pick_covers(self):
        d = filedialog.askdirectory(title="選擇封面圖資料夾(每個檔案隨機選一張)")
        if d:
            self.covers.set(os.path.normpath(d))

    def _pick_cover_file(self):
        f = filedialog.askopenfilename(title="選擇封面圖(所有檔案都用這張)",
                                       filetypes=[("圖片", "*.jpg *.jpeg *.png *.webp *.bmp")])
        if f:
            self.covers.set(os.path.normpath(f))

    def log(self, msg=""):
        self.q.put(("log", str(msg)))

    def _pump(self):
        latest = None                 # progress arrives in bursts; draw only the newest
        try:
            while True:
                kind, payload = self.q.get_nowait()
                if kind == "log":
                    self.txt.config(state="normal")
                    self.txt.insert("end", payload + "\n")
                    self.txt.see("end")
                    self.txt.config(state="disabled")
                elif kind == "progress":
                    latest = payload
                elif kind == "done":
                    if latest:
                        self._show_progress(*latest)
                        latest = None
                    self._finish(payload)
        except queue.Empty:
            pass
        if latest:
            self._show_progress(*latest)
        self.root.after(120, self._pump)

    def _progress(self, i, n, stage, j=0, m=0, unit=""):
        self.q.put(("progress", (i, n, stage, j, m, unit)))

    def _indeterminate(self, on):
        if on and str(self.pb["mode"]) != "indeterminate":
            self.pb.config(mode="indeterminate")
            self.pb.start(15)
        elif not on and str(self.pb["mode"]) != "determinate":
            self.pb.stop()
            self.pb.config(mode="determinate")

    def _show_progress(self, i, n, stage, j, m, unit):
        """Bar spans the whole stage; the label names the file and the unit
        currently being worked on inside it."""
        if n <= 0:
            self._indeterminate(True)
            text = stage
        else:
            self._indeterminate(False)
            frac = min(j / m, 1.0) if m else 0.0
            self.pb["maximum"] = 1000
            self.pb["value"] = int(1000 * (i - 1 + frac) / n)
            text = f"{stage}  檔案 {i}/{n}"
            if unit and j < m:
                text += f" · {unit} {j}/{m}"
            elif unit:
                text += f" · {unit}…"
        if self.stop_flag.is_set():
            text = "停止中(目前檔案結束後停下)· " + text
        self.status.set(text)

    def _start(self):
        folder = self.folder.get().strip()
        if not folder or not os.path.isdir(folder):
            messagebox.showwarning(APP, "請先選擇有效的音檔資料夾")
            return
        self._busy()
        opts = dict(root=folder,
                    exts=tuple(self.ext.get().split(",")),
                    device=self.device.get(),
                    make_mkv=self.mkv.get(),
                    tidy=self.tidy.get(),
                    acodec=self.acodec.get(),
                    cover_dir=self.covers.get().strip() or None)
        self.worker = threading.Thread(target=self._run, args=(opts,), daemon=True)
        self.worker.start()

    def _busy(self):
        self.stop_flag.clear()
        self.btn_run.config(state="disabled")
        self.btn_cover.config(state="disabled")
        self.btn_stop.config(state="normal")
        self._indeterminate(False)
        self.pb["value"] = 0
        self.status.set("準備中…")

    def _start_cover(self):
        from . import media, pipeline
        folder = self.folder.get().strip()
        if not folder or not os.path.isdir(folder):
            messagebox.showwarning(APP, "請先在「音檔資料夾」選擇放有 MKV 的資料夾")
            return
        cover = self.covers.get().strip() or None
        problem = media.CoverPicker(cover).validate()
        if problem:
            messagebox.showwarning(APP, f"「封面圖」{problem}")
            return
        n = len(pipeline.find_mkvs(folder))
        if not n:
            messagebox.showwarning(APP, "這個資料夾(含子資料夾)裡沒有 MKV")
            return
        how = ("自動選擇(專輯資料夾的圖片優先)" if cover is None else
               "全部使用這張圖" if os.path.isfile(cover) else "每張專輯從資料夾隨機選一張")
        if not messagebox.askokcancel(APP, f"將更換 {n} 個 MKV 的封面({how})。\n"
                                           f"字幕、音訊、字型不會變動。繼續?"):
            return
        self._busy()
        self.worker = threading.Thread(target=self._run_cover, args=(folder, cover), daemon=True)
        self.worker.start()

    def _run_cover(self, folder, cover):
        from . import pipeline
        try:
            result = pipeline.recover(
                folder, cover_dir=cover, log=self.log,
                progress=self._progress,
                should_stop=self.stop_flag.is_set)
            self.q.put(("done", result))
        except Exception:
            self.log("\n發生未預期的錯誤:")
            self.log(traceback.format_exc())
            self.q.put(("done", None))

    def _on_close(self):
        """Closing mid-run must not leave llama-server holding the GPU: the
        worker is a daemon thread, so its own cleanup never runs once the
        window is gone."""
        if self.worker and self.worker.is_alive():
            if not messagebox.askokcancel(
                    APP, "還在處理中。現在關閉會中斷目前的檔案(已完成的檔案保留)。\n確定關閉?"):
                return
            self.stop_flag.set()
        try:
            from . import translate
            translate.stop_server()
        except Exception:
            pass
        self.root.destroy()

    def _stop(self):
        self.stop_flag.set()
        self.status.set("停止中,將在目前檔案結束後停下…")

    def _run(self, opts):
        from . import pipeline, translate
        try:
            result = pipeline.run(
                log=self.log,
                progress=self._progress,
                should_stop=self.stop_flag.is_set,
                **opts)
            self.q.put(("done", result))
        except pipeline.Busy as e:
            self.log(str(e))
            self.q.put(("done", None))
        except Exception:
            self.log("\n發生未預期的錯誤:")
            self.log(traceback.format_exc())
            self.q.put(("done", None))
        finally:
            try:
                translate.stop_server()
            except Exception:
                pass

    def _finish(self, result):
        self._indeterminate(False)
        self.btn_run.config(state="normal")
        self.btn_cover.config(state="normal")
        self.btn_stop.config(state="disabled")
        if result is None:
            self.status.set("已中止")
            return
        if result.get("stopped"):
            self.status.set("已停止")
            self.log("\n已依要求停止,已完成的檔案保留。")
            return
        self.status.set("完成")
        self.log("\n=== 完成 ===")
        if result.get("mode") == "cover":
            self.log(f"  MKV {result['files']} | 已換封面 {result['cover']}")
        else:
            self.log(f"  音檔 {result['files']} | 轉寫 {result['transcribed']} | "
                     f"翻譯 {result['translated']} | MKV {result['mkv']}")
        if result["failed"]:
            self.log(f"  失敗 {len(result['failed'])}:")
            for f, stage, err in result["failed"][:10]:
                self.log(f"    [{stage}] {os.path.basename(f)}: {err[:120]}")


def main():
    paths.apply_dll_path()
    root = tk.Tk()
    try:
        ttk.Style().theme_use("vista")
    except tk.TclError:
        pass
    App(root)
    root.mainloop()


if __name__ == "__main__":
    main()
