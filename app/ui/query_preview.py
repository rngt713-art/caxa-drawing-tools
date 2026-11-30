"""PDF preview pipeline and interactive canvas mixin for DrawingQueryView."""

from __future__ import annotations

import os
import threading
import tkinter as tk
from tkinter import ttk

import query_logic


class QueryPreviewMixin:
    """Mixin implementing PDF rendering, zoom/rotate canvas, and lower-pane helpers."""

    def _preview_document(
        self,
        document,
        *,
        version_object_id=None,
        label_suffix="",
        page_index: int = 0,
        preserve_rotation: bool = False,
    ):
        self._current_document = document
        self._update_doc_action_buttons()
        self._set_active_lower_mode("preview")
        self._lower_request += 1
        self._preview_request = self._lower_request
        request_id = self._lower_request
        if not preserve_rotation:
            self._preview_rotation = 0
        self._preview_page_index = max(0, int(page_index))
        self._preview_label_suffix = label_suffix
        doc_title = (document.get("name") or "") + label_suffix
        if not query_logic.is_pdf_document(document):
            self._set_lower_busy(False)
            self.lower_title_var.set("预览 · " + doc_title)
            self._show_placeholder(
                "当前文件不是 PDF（%s），无法嵌入预览。\n"
                "请双击文档或右键选择“查看”，由 Windows 文件关联打开。"
                % (document.get("file_type") or "未知类型")
            )
            return
        self._set_lower_busy(True)
        self.lower_title_var.set("预览 · " + doc_title)
        self._show_placeholder("正在下载 PDF 并渲染预览…")
        threading.Thread(
            target=self._preview_worker,
            args=(
                request_id,
                document,
                version_object_id,
                label_suffix,
                self._preview_page_index,
                None,
            ),
            daemon=True,
        ).start()

    def _preview_worker(
        self,
        request_id,
        document,
        version_object_id=None,
        label_suffix="",
        page_index: int = 0,
        existing_pdf_path: str | None = None,
    ):
        try:
            service = self._service_instance()
            pdf_path = (
                existing_pdf_path
                if (existing_pdf_path and os.path.isfile(existing_pdf_path))
                else service.download_version(
                    document, version_object_id=version_object_id
                )
            )
            if hasattr(service, "render_pdf_page"):
                preview_path, actual_index, total_pages = service.render_pdf_page(
                    pdf_path, page_index=page_index
                )
            else:
                preview_path = service.render_pdf_preview(pdf_path)
                actual_index, total_pages = 0, 1
            self._events.put(
                (
                    "preview_done",
                    (
                        request_id,
                        document,
                        pdf_path,
                        preview_path,
                        label_suffix,
                        actual_index,
                        total_pages,
                    ),
                )
            )
        except Exception as exc:
            self._events.put(("preview_error", (request_id, document, exc)))

    def _clear_lower(self):
        if self._preview_resize_after_id is not None:
            try:
                self.after_cancel(self._preview_resize_after_id)
            except tk.TclError:
                pass
            self._preview_resize_after_id = None
        for child in self.lower_content.winfo_children():
            child.destroy()
        self.lower_content.columnconfigure(0, weight=1)
        self.lower_content.rowconfigure(0, weight=1)
        self.lower_content.rowconfigure(1, weight=0)
        self.lower_content.rowconfigure(2, weight=0)
        self._photo = None
        self._preview_canvas = None
        self._preview_zoom_var = None
        self._preview_page_var = None
        self._preview_rot_var = None
        self._preview_page_prev_btn = None
        self._preview_page_next_btn = None
        if self._preview_pil_image is not None:
            try:
                self._preview_pil_image.close()
            except Exception:
                pass
            self._preview_pil_image = None
        self._preview_source_path = ""
        self._preview_pdf_path = ""
        self._preview_document_obj = None

    def _show_placeholder(self, message):
        self._clear_lower()
        self.lower_content.columnconfigure(0, weight=1)
        self.lower_content.rowconfigure(0, weight=1)
        self.lower_content.rowconfigure(1, weight=0)
        ttk.Label(
            self.lower_content,
            text=message,
            justify="center",
            anchor="center",
            wraplength=680,
            style="Panel.TLabel",
        ).grid(row=0, column=0, sticky="nsew", padx=16, pady=16)

    def _preview_title_for_page(self, document, label_suffix, page_index, page_count):
        base_name = (document.get("name") or "") + (label_suffix or "")
        if page_count > 1:
            return "预览（第 %d/%d 页）· %s" % (page_index + 1, page_count, base_name)
        return "预览（PDF 第一页）· " + base_name

    def _show_preview_image(
        self,
        preview_path,
        document,
        *,
        label_suffix="",
        pdf_path="",
        page_index: int = 0,
        page_count: int = 1,
        preserve_view: bool = False,
    ):
        saved_rotation = self._preview_rotation if preserve_view else 0
        saved_zoom_mode = self._preview_zoom_mode if preserve_view else "fit"
        saved_scale = self._preview_scale if preserve_view else 1.0
        self._clear_lower()
        self._set_active_lower_mode("preview")
        self._preview_source_path = preview_path
        self._preview_pdf_path = str(pdf_path or "")
        self._preview_page_index = max(0, int(page_index))
        self._preview_page_count = max(1, int(page_count))
        self._preview_label_suffix = label_suffix
        self._preview_document_obj = document
        self._preview_rotation = saved_rotation
        self._preview_zoom_mode = saved_zoom_mode
        self._preview_scale = saved_scale

        try:
            from PIL import Image, ImageTk  # noqa: F401

            self._preview_pil_image = Image.open(preview_path)
            has_pil = True
        except Exception:
            self._preview_pil_image = None
            has_pil = False

        if not has_pil:
            self.lower_content.columnconfigure(0, weight=1)
            self.lower_content.rowconfigure(0, weight=1)
            self.lower_content.rowconfigure(1, weight=0)
            try:
                photo = tk.PhotoImage(master=self, file=preview_path)
                ttk.Label(
                    self.lower_content, image=photo, style="Panel.TLabel"
                ).grid(row=0, column=0)
                self._photo = photo
            except Exception as exc:
                self._show_placeholder("PDF 预览载入失败：%s" % exc)
                return
            self.lower_title_var.set(
                self._preview_title_for_page(
                    document,
                    label_suffix,
                    self._preview_page_index,
                    self._preview_page_count,
                )
            )
            self.status_var.set("PDF 预览已载入。")
            return

        self.lower_content.columnconfigure(0, weight=1)
        self.lower_content.rowconfigure(0, weight=0)
        self.lower_content.rowconfigure(1, weight=1)

        ctrl = ttk.Frame(self.lower_content, style="Panel.TFrame", padding=(0, 0, 0, 5))
        ctrl.grid(row=0, column=0, columnspan=2, sticky="ew")

        self._preview_page_prev_btn = ttk.Button(
            ctrl,
            text="◀",
            width=3,
            command=lambda: self._preview_go_page(self._preview_page_index - 1),
            style="QueryMini.TButton",
            state="normal" if self._preview_page_index > 0 else "disabled",
        )
        self._preview_page_prev_btn.pack(side="left", padx=(0, 3))
        self._preview_page_var = tk.StringVar(
            value="%d / %d 页"
            % (self._preview_page_index + 1, self._preview_page_count)
        )
        ttk.Label(
            ctrl, textvariable=self._preview_page_var, style="QuerySection.TLabel"
        ).pack(side="left", padx=(2, 4))
        self._preview_page_next_btn = ttk.Button(
            ctrl,
            text="▶",
            width=3,
            command=lambda: self._preview_go_page(self._preview_page_index + 1),
            style="QueryMini.TButton",
            state="normal"
            if self._preview_page_index < self._preview_page_count - 1
            else "disabled",
        )
        self._preview_page_next_btn.pack(side="left", padx=(0, 8))

        ttk.Button(
            ctrl,
            text="↺ 左转90°",
            command=lambda: self._preview_rotate(-90),
            style="QueryMini.TButton",
        ).pack(side="left", padx=(0, 3))
        ttk.Button(
            ctrl,
            text="↻ 右转90°",
            command=lambda: self._preview_rotate(90),
            style="QueryMini.TButton",
        ).pack(side="left", padx=(0, 8))

        ttk.Button(
            ctrl, text="适应窗口", command=self._preview_fit, style="QueryMini.TButton"
        ).pack(side="left", padx=(0, 3))
        ttk.Button(
            ctrl,
            text="−",
            width=3,
            command=lambda: self._preview_zoom_step(1.0 / 1.25),
            style="QueryMini.TButton",
        ).pack(side="left", padx=(0, 3))
        ttk.Button(
            ctrl,
            text="100%",
            width=5,
            command=lambda: self._preview_set_manual_scale(1.0),
            style="QueryMini.TButton",
        ).pack(side="left", padx=(0, 3))
        ttk.Button(
            ctrl,
            text="+",
            width=3,
            command=lambda: self._preview_zoom_step(1.25),
            style="QueryMini.TButton",
        ).pack(side="left", padx=(0, 6))
        self._preview_zoom_var = tk.StringVar(value="适应窗口")
        ttk.Label(
            ctrl, textvariable=self._preview_zoom_var, style="QuerySection.TLabel"
        ).pack(side="left")
        self._preview_rot_var = tk.StringVar(value="")
        ttk.Label(
            ctrl, textvariable=self._preview_rot_var, style="Source.TLabel"
        ).pack(side="left", padx=(6, 0))
        ttk.Label(
            ctrl,
            text="PgUp/PgDn 翻页 · Ctrl+滚轮缩放 · 左键拖拽",
            style="Source.TLabel",
        ).pack(side="right")

        canvas = tk.Canvas(
            self.lower_content,
            background="#eef3f8",
            highlightthickness=1,
            highlightbackground="#d6e0eb",
            bd=0,
        )
        y_scroll = ttk.Scrollbar(
            self.lower_content, orient="vertical", command=canvas.yview
        )
        x_scroll = ttk.Scrollbar(
            self.lower_content, orient="horizontal", command=canvas.xview
        )
        canvas.configure(yscrollcommand=y_scroll.set, xscrollcommand=x_scroll.set)
        canvas.grid(row=1, column=0, sticky="nsew")
        y_scroll.grid(row=1, column=1, sticky="ns")
        x_scroll.grid(row=2, column=0, sticky="ew")
        self._preview_canvas = canvas

        canvas.bind("<Configure>", self._on_preview_canvas_configure)
        canvas.bind("<MouseWheel>", self._on_preview_mousewheel)
        canvas.bind("<Shift-MouseWheel>", self._on_preview_shift_mousewheel)
        canvas.bind("<Control-MouseWheel>", self._on_preview_ctrl_mousewheel)
        canvas.bind("<Prior>", lambda _e: self._preview_go_page(self._preview_page_index - 1))
        canvas.bind("<Next>", lambda _e: self._preview_go_page(self._preview_page_index + 1))
        canvas.bind(
            "<ButtonPress-1>",
            lambda e: (canvas.focus_set(), canvas.scan_mark(e.x, e.y)),
        )
        canvas.bind("<B1-Motion>", lambda e: canvas.scan_dragto(e.x, e.y, gain=1))

        self.lower_title_var.set(
            self._preview_title_for_page(
                document,
                label_suffix,
                self._preview_page_index,
                self._preview_page_count,
            )
        )
        self.status_var.set(
            "PDF 第 %d/%d 页预览已载入。"
            % (self._preview_page_index + 1, self._preview_page_count)
        )
        self._render_preview_canvas()

    def _preview_go_page(self, target_index: int):
        if self._preview_document_obj is None:
            return
        if target_index < 0 or target_index >= self._preview_page_count:
            return
        if target_index == self._preview_page_index and self._preview_canvas is not None:
            return
        self._lower_request += 1
        self._preview_request = self._lower_request
        request_id = self._lower_request
        self._set_lower_busy(True)
        self.status_var.set(
            "正在渲染 PDF 第 %d/%d 页…"
            % (target_index + 1, self._preview_page_count)
        )
        threading.Thread(
            target=self._preview_worker,
            args=(
                request_id,
                self._preview_document_obj,
                None,
                self._preview_label_suffix,
                target_index,
                self._preview_pdf_path or None,
            ),
            daemon=True,
        ).start()

    def _preview_rotate(self, delta_degrees: int):
        self._preview_rotation = (self._preview_rotation + int(delta_degrees)) % 360
        self._render_preview_canvas()

    def _on_preview_canvas_configure(self, _event=None):
        if self._preview_zoom_mode != "fit" or self._preview_canvas is None:
            return
        if self._preview_resize_after_id is not None:
            try:
                self.after_cancel(self._preview_resize_after_id)
            except tk.TclError:
                pass
        self._preview_resize_after_id = self.after(60, self._render_preview_canvas)

    def _preview_fit(self):
        self._preview_zoom_mode = "fit"
        self._render_preview_canvas()

    def _preview_zoom_step(self, factor: float):
        base = self._preview_scale or 1.0
        self._preview_set_manual_scale(base * factor)

    def _preview_set_manual_scale(self, scale: float):
        self._preview_zoom_mode = "manual"
        self._preview_scale = max(0.15, min(3.5, float(scale)))
        self._render_preview_canvas()

    def _on_preview_mousewheel(self, event):
        if self._preview_canvas is None:
            return
        delta = -1 if event.delta > 0 else 1
        self._preview_canvas.yview_scroll(delta * 3, "units")

    def _on_preview_shift_mousewheel(self, event):
        if self._preview_canvas is None:
            return
        delta = -1 if event.delta > 0 else 1
        self._preview_canvas.xview_scroll(delta * 3, "units")

    def _on_preview_ctrl_mousewheel(self, event):
        if self._preview_canvas is None:
            return
        factor = 1.15 if event.delta > 0 else (1.0 / 1.15)
        self._preview_zoom_step(factor)
        return "break"

    def _render_preview_canvas(self):
        self._preview_resize_after_id = None
        canvas = self._preview_canvas
        source = self._preview_pil_image
        if canvas is None or source is None:
            return
        try:
            from PIL import Image, ImageTk
        except Exception:
            return

        cw = canvas.winfo_width()
        ch = canvas.winfo_height()
        if cw < 60:
            cw = max(560, self.lower_content.winfo_width() - 28)
        if ch < 60:
            ch = max(280, self.lower_content.winfo_height() - 56)

        rotated_source = (
            source.rotate(-self._preview_rotation, expand=True)
            if self._preview_rotation % 360 != 0
            else source
        )
        src_w, src_h = rotated_source.size
        if src_w <= 0 or src_h <= 0:
            return

        if self._preview_zoom_mode == "fit":
            avail_w = max(200, cw - 20)
            avail_h = max(160, ch - 20)
            scale = min(avail_w / float(src_w), avail_h / float(src_h), 2.0)
            scale = max(0.15, scale)
            self._preview_scale = scale
        else:
            scale = self._preview_scale

        target_w = max(1, int(round(src_w * scale)))
        target_h = max(1, int(round(src_h * scale)))
        resized = rotated_source.resize((target_w, target_h), Image.Resampling.LANCZOS)
        photo = ImageTk.PhotoImage(resized, master=self)
        self._photo = photo

        canvas.delete("all")
        x_pos = max(10, (cw - target_w) // 2) if target_w < cw else 10
        y_pos = max(10, (ch - target_h) // 2) if target_h < ch else 10
        canvas.create_image(x_pos, y_pos, anchor="nw", image=photo)
        scroll_w = max(cw, target_w + 20)
        scroll_h = max(ch, target_h + 20)
        canvas.configure(scrollregion=(0, 0, scroll_w, scroll_h))

        if self._preview_zoom_var is not None:
            pct = int(round(scale * 100))
            if self._preview_zoom_mode == "fit":
                self._preview_zoom_var.set("适应 (%d%%)" % pct)
            else:
                self._preview_zoom_var.set("%d%%" % pct)
        if self._preview_rot_var is not None:
            rot = self._preview_rotation % 360
            self._preview_rot_var.set(("旋转 %d°" % rot) if rot else "")
