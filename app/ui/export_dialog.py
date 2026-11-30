"""Modal dialog for batch read-only drawing package export."""

from __future__ import annotations

import os
import queue
import threading
import tkinter as tk
from tkinter import filedialog, messagebox, ttk
from typing import TYPE_CHECKING

import query_logic

if TYPE_CHECKING:
    from query_view import DrawingQueryView


class ExportDrawingsDialog(tk.Toplevel):
    """Modal dialog for batch read-only drawing package export."""

    def __init__(
        self,
        parent,
        query_view: DrawingQueryView,
        *,
        root_identity: str,
        root_name: str,
        settings: dict,
    ):
        super().__init__(parent)
        self.query_view = query_view
        self.root_identity = root_identity
        self.root_name = root_name
        self.settings = settings
        self._cancel_event = threading.Event()
        self._events = queue.Queue()
        self._running = False
        self._poll_id = None
        self._last_export_dir = ""
        self._last_zip_path = ""

        self.title("打包导出图纸 · %s" % root_identity)
        self.transient(parent.winfo_toplevel())
        self.grab_set()
        self.geometry("620x580")
        self.minsize(540, 500)
        self.resizable(True, True)
        self._build_ui()
        self.protocol("WM_DELETE_WINDOW", self._on_close)
        self.bind("<Escape>", lambda _e: self._on_close())
        self.update_idletasks()
        try:
            query_view.upload_app._center_dialog_on_parent(self)
        except (AttributeError, tk.TclError):
            pass

    def _build_ui(self):
        container = ttk.Frame(self, padding=14, style="Workspace.TFrame")
        container.pack(fill="both", expand=True)
        container.columnconfigure(0, weight=1)
        container.rowconfigure(3, weight=1)

        # Target header card
        header = ttk.Frame(container, padding=(12, 10), style="Panel.TFrame")
        header.grid(row=0, column=0, sticky="ew", pady=(0, 8))
        header.columnconfigure(0, weight=1)
        ttk.Label(
            header,
            text="导出目标：%s %s" % (self.root_identity, self.root_name),
            style="QuerySection.TLabel",
        ).grid(row=0, column=0, sticky="w")
        ttk.Label(
            header,
            text="只读导出：仅下载并整理副本到本地目录，不修改 CAXA 对象。",
            style="Source.TLabel",
        ).grid(row=1, column=0, sticky="w", pady=(2, 0))

        # Options card
        opts = ttk.Frame(container, padding=(12, 10), style="Panel.TFrame")
        opts.grid(row=1, column=0, sticky="ew", pady=(0, 8))
        opts.columnconfigure(1, weight=1)

        # Scope
        ttk.Label(opts, text="包含范围：", style="QuerySection.TLabel").grid(
            row=0, column=0, sticky="nw", pady=(0, 8), padx=(0, 10)
        )
        scope_box = ttk.Frame(opts, style="Panel.TFrame")
        scope_box.grid(row=0, column=1, sticky="ew", pady=(0, 8))
        self.scope_var = tk.StringVar(value="direct_children")
        for key, label in query_logic.EXPORT_SCOPES:
            ttk.Radiobutton(
                scope_box,
                text=label,
                variable=self.scope_var,
                value=key,
            ).pack(anchor="w", pady=1)

        # Categories
        ttk.Label(opts, text="文档分类：", style="QuerySection.TLabel").grid(
            row=1, column=0, sticky="w", pady=(0, 8), padx=(0, 10)
        )
        cat_box = ttk.Frame(opts, style="Panel.TFrame")
        cat_box.grid(row=1, column=1, sticky="ew", pady=(0, 8))
        self.cat_vars = {}
        for key, label in query_logic.DOCUMENT_TABS:
            var = tk.BooleanVar(value=key in ("drawing", "process"))
            self.cat_vars[key] = var
            ttk.Checkbutton(
                cat_box,
                text=label,
                variable=var,
                style="Panel.TCheckbutton",
            ).pack(side="left", padx=(0, 12))

        # File type mode
        ttk.Label(opts, text="文件格式：", style="QuerySection.TLabel").grid(
            row=2, column=0, sticky="nw", pady=(0, 8), padx=(0, 10)
        )
        type_box = ttk.Frame(opts, style="Panel.TFrame")
        type_box.grid(row=2, column=1, sticky="ew", pady=(0, 8))
        self.file_type_var = tk.StringVar(value="pdf_only")
        for key, label in query_logic.EXPORT_FILE_TYPES:
            ttk.Radiobutton(
                type_box,
                text=label,
                variable=self.file_type_var,
                value=key,
            ).pack(side="left", padx=(0, 12))

        # State filter
        ttk.Label(opts, text="状态过滤：", style="QuerySection.TLabel").grid(
            row=3, column=0, sticky="nw", pady=(0, 8), padx=(0, 10)
        )
        state_box = ttk.Frame(opts, style="Panel.TFrame")
        state_box.grid(row=3, column=1, sticky="ew", pady=(0, 8))
        self.state_filter_var = tk.StringVar(value="all")
        for key, label in query_logic.EXPORT_STATE_FILTERS:
            ttk.Radiobutton(
                state_box,
                text=label,
                variable=self.state_filter_var,
                value=key,
            ).pack(side="left", padx=(0, 12))

        # Output dir
        ttk.Label(opts, text="导出目录：", style="QuerySection.TLabel").grid(
            row=4, column=0, sticky="w", pady=(0, 8), padx=(0, 10)
        )
        dir_box = ttk.Frame(opts, style="Panel.TFrame")
        dir_box.grid(row=4, column=1, sticky="ew", pady=(0, 8))
        dir_box.columnconfigure(0, weight=1)
        default_dir = os.path.join(
            os.path.expanduser("~"), "Desktop"
        )
        if not os.path.isdir(default_dir):
            default_dir = os.path.expanduser("~")
        self.output_dir_var = tk.StringVar(value=default_dir)
        self.output_dir_entry = ttk.Entry(
            dir_box, textvariable=self.output_dir_var
        )
        self.output_dir_entry.grid(row=0, column=0, sticky="ew", padx=(0, 6))
        self.browse_button = ttk.Button(
            dir_box,
            text="浏览…",
            command=self._choose_dir,
            style="Toolbar.TButton",
        )
        self.browse_button.grid(row=0, column=1)

        # Layout & artifacts
        ttk.Label(opts, text="输出整理：", style="QuerySection.TLabel").grid(
            row=5, column=0, sticky="nw", padx=(0, 10)
        )
        out_box = ttk.Frame(opts, style="Panel.TFrame")
        out_box.grid(row=5, column=1, sticky="ew")
        layout_row = ttk.Frame(out_box, style="Panel.TFrame")
        layout_row.pack(fill="x")
        self.layout_var = tk.StringVar(value="flat")
        ttk.Radiobutton(
            layout_row,
            text="全部放在同一文件夹（便于打包发图）",
            variable=self.layout_var,
            value="flat",
        ).pack(side="left", padx=(0, 12))
        ttk.Radiobutton(
            layout_row,
            text="按零件各自建子文件夹",
            variable=self.layout_var,
            value="by_part",
        ).pack(side="left")
        extra_row = ttk.Frame(out_box, style="Panel.TFrame")
        extra_row.pack(fill="x", pady=(4, 0))
        self.manifest_var = tk.BooleanVar(value=True)
        ttk.Checkbutton(
            extra_row,
            text="生成导出清单 (export_manifest.csv)",
            variable=self.manifest_var,
            style="Panel.TCheckbutton",
        ).pack(side="left", padx=(0, 12))
        self.zip_var = tk.BooleanVar(value=False)
        ttk.Checkbutton(
            extra_row,
            text="导出完成后压缩为 ZIP 包",
            variable=self.zip_var,
            style="Panel.TCheckbutton",
        ).pack(side="left")

        # Progress bar card
        prog_card = ttk.Frame(container, padding=(12, 8), style="Panel.TFrame")
        prog_card.grid(row=2, column=0, sticky="ew", pady=(0, 8))
        prog_card.columnconfigure(0, weight=1)
        self.progress_var = tk.StringVar(value="选择条件后点击“开始导出”。")
        ttk.Label(
            prog_card, textvariable=self.progress_var, style="Panel.TLabel"
        ).grid(row=0, column=0, sticky="w", pady=(0, 4))
        self.progress = ttk.Progressbar(
            prog_card, mode="determinate", style="Horizontal.TProgressbar"
        )
        self.progress.grid(row=1, column=0, sticky="ew")

        # Log / Result area
        log_card = ttk.Frame(container, padding=(10, 8), style="Panel.TFrame")
        log_card.grid(row=3, column=0, sticky="nsew", pady=(0, 8))
        log_card.columnconfigure(0, weight=1)
        log_card.rowconfigure(0, weight=1)
        self.result_text = tk.Text(
            log_card,
            height=7,
            wrap="word",
            relief="flat",
            background="#f8fafd",
            foreground="#182d44",
            font=("Segoe UI", 9),
            state="disabled",
        )
        log_y = ttk.Scrollbar(
            log_card, orient="vertical", command=self.result_text.yview
        )
        self.result_text.configure(yscrollcommand=log_y.set)
        self.result_text.grid(row=0, column=0, sticky="nsew")
        log_y.grid(row=0, column=1, sticky="ns")

        # Buttons footer
        btn_row = ttk.Frame(container, style="Workspace.TFrame")
        btn_row.grid(row=4, column=0, sticky="ew")
        self.open_dir_button = ttk.Button(
            btn_row,
            text="打开导出文件夹",
            command=self._open_export_folder,
            style="Toolbar.TButton",
            state="disabled",
        )
        self.open_dir_button.pack(side="left")
        self.close_button = ttk.Button(
            btn_row,
            text="关闭",
            command=self._on_close,
            style="Toolbar.TButton",
        )
        self.close_button.pack(side="right")
        self.start_button = ttk.Button(
            btn_row,
            text="开始导出",
            command=self._start_export,
            style="Upload.TButton",
        )
        self.start_button.pack(side="right", padx=(0, 8))

    def _append_log(self, text: str):
        self.result_text.configure(state="normal")
        self.result_text.insert("end", text + "\n")
        self.result_text.see("end")
        self.result_text.configure(state="disabled")

    def _choose_dir(self):
        chosen = filedialog.askdirectory(
            parent=self,
            initialdir=self.output_dir_var.get().strip() or os.path.expanduser("~"),
            title="选择图纸导出保存目录",
        )
        if chosen:
            self.output_dir_var.set(chosen)

    def _start_export(self):
        if self._running:
            return
        categories = [k for k, var in self.cat_vars.items() if var.get()]
        if not categories:
            messagebox.showwarning("打包导出图纸", "请至少勾选一类文档。", parent=self)
            return
        output_dir = self.output_dir_var.get().strip()
        if not output_dir:
            messagebox.showwarning("打包导出图纸", "请选择导出目录。", parent=self)
            return

        self._cancel_event.clear()
        self._running = True
        self.start_button.configure(state="disabled")
        self.browse_button.configure(state="disabled")
        self.output_dir_entry.configure(state="disabled")
        self.open_dir_button.configure(state="disabled")
        self.close_button.configure(text="取消导出")
        self.result_text.configure(state="normal")
        self.result_text.delete("1.0", "end")
        self.result_text.configure(state="disabled")
        self.progress.configure(mode="indeterminate", value=0)
        self.progress.start(12)
        self._append_log("开始导出：%s %s" % (self.root_identity, self.root_name))

        options = {
            "scope": self.scope_var.get(),
            "categories": categories,
            "file_type_mode": self.file_type_var.get(),
            "state_filter": self.state_filter_var.get(),
            "layout": self.layout_var.get(),
            "write_manifest": bool(self.manifest_var.get()),
            "create_zip": bool(self.zip_var.get()),
            "output_dir": output_dir,
        }
        threading.Thread(
            target=self._worker,
            args=(options,),
            daemon=True,
        ).start()
        self._schedule_poll()

    def _worker(self, options: dict):
        try:
            service = self.query_view._service_instance()
            service.connect(self.settings)

            def on_progress(phase, current, total, message):
                self._events.put(("progress", (phase, current, total, message)))

            summary = service.export_drawings_package(
                self.root_identity,
                options["output_dir"],
                scope=options["scope"],
                categories=options["categories"],
                file_type_mode=options["file_type_mode"],
                state_filter=options["state_filter"],
                layout=options["layout"],
                write_manifest=options["write_manifest"],
                create_zip=options["create_zip"],
                cancel_event=self._cancel_event,
                progress_callback=on_progress,
            )
            self._events.put(("done", summary))
        except Exception as exc:
            self._events.put(("error", exc))

    def _schedule_poll(self):
        self._poll_id = self.after(80, self._poll)

    def _poll(self):
        self._poll_id = None
        finished = False
        try:
            while True:
                kind, payload = self._events.get_nowait()
                if kind == "progress":
                    _phase, current, total, message = payload
                    self.progress_var.set(message)
                    if total and total > 0:
                        if str(self.progress.cget("mode")) != "determinate":
                            self.progress.stop()
                            self.progress.configure(mode="determinate", maximum=total)
                        self.progress.configure(value=min(current, total))
                elif kind == "done":
                    finished = True
                    self._on_export_done(payload)
                elif kind == "error":
                    finished = True
                    self._on_export_error(payload)
        except queue.Empty:
            pass
        if not finished and self._running:
            self._schedule_poll()

    def _finish_running_state(self):
        self._running = False
        self.progress.stop()
        self.start_button.configure(state="normal")
        self.browse_button.configure(state="normal")
        self.output_dir_entry.configure(state="normal")
        self.close_button.configure(text="关闭")

    def _on_export_done(self, summary: dict):
        self._finish_running_state()
        self._last_export_dir = summary.get("export_dir") or ""
        self._last_zip_path = summary.get("zip_path") or ""
        if self._last_export_dir and os.path.isdir(self._last_export_dir):
            self.open_dir_button.configure(state="normal")
        if summary.get("cancelled"):
            self.progress_var.set(
                "已取消导出（已导出 %d 份文档）。" % summary.get("exported_count", 0)
            )
        else:
            self.progress.configure(mode="determinate", maximum=100, value=100)
            self.progress_var.set(
                "导出完成：成功 %d 份，过滤跳过 %d 份，失败 %d 份。"
                % (
                    summary.get("exported_count", 0),
                    summary.get("skipped_count", 0),
                    summary.get("failed_count", 0),
                )
            )
        self._append_log("扫描零件数：%d" % summary.get("parts_scanned", 0))
        self._append_log(
            "匹配文档：%d / 总去重文档 %d（过滤跳过 %d）"
            % (
                summary.get("matched_documents", 0),
                summary.get("total_documents", 0),
                summary.get("skipped_count", 0),
            )
        )
        self._append_log(
            "成功导出：%d，失败：%d"
            % (summary.get("exported_count", 0), summary.get("failed_count", 0))
        )
        self._append_log("输出目录：%s" % self._last_export_dir)
        if summary.get("manifest_path"):
            self._append_log("导出清单：%s" % summary["manifest_path"])
        if self._last_zip_path:
            self._append_log("ZIP 压缩包：%s" % self._last_zip_path)
        for err in summary.get("errors") or []:
            self._append_log("[失败] %s" % err)

    def _on_export_error(self, exc):
        self._finish_running_state()
        self.progress_var.set("导出失败：%s" % exc)
        self._append_log("[错误] %s" % exc)
        messagebox.showerror("打包导出失败", str(exc), parent=self)

    def _open_export_folder(self):
        if self._last_export_dir and os.path.isdir(self._last_export_dir):
            try:
                os.startfile(self._last_export_dir)
            except Exception as exc:
                messagebox.showerror("打开目录失败", str(exc), parent=self)

    def _on_close(self):
        if self._running:
            self._cancel_event.set()
            self.progress_var.set("正在取消当前导出，请稍候…")
            return
        if self._poll_id is not None:
            try:
                self.after_cancel(self._poll_id)
            except tk.TclError:
                pass
            self._poll_id = None
        self.destroy()
