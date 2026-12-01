"""Distributable CAXA uploader for reviewed drawing bundles.

This entry point deliberately has no dependency on the Qwen vision pipeline.
"""

from __future__ import annotations

import os
import queue
import sys
import threading
import time
import traceback
import uuid
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, simpledialog, ttk
from tkinterdnd2 import DND_FILES, TkinterDnD


APP_DIR = os.path.dirname(os.path.abspath(__file__))
if APP_DIR not in sys.path:
    sys.path.insert(0, APP_DIR)


def resource_path(relative: str) -> str:
    base = getattr(sys, "_MEIPASS", APP_DIR)
    return os.path.join(base, relative)


import config  # noqa: E402
import drawing_bundle  # noqa: E402
import journal as journal_module  # noqa: E402
import upload_ui_logic as ui_logic  # noqa: E402
from upload_core import (  # noqa: E402
    PendingVerificationError,
    apply_manual_borrows,
    batch_unlinked_borrows,
    batch_undoable_borrows,
    collect_machine_targets,
    content_digest,
    precheck_with_caxa,
    preview_bundle,
    undo_batch_borrow,
    upload_bundle,
)
from recovery_verifier import (  # noqa: E402
    RecoveryEvidenceError,
    RecoveryVerifier,
    recovery_evidence_summary,
)
import update_checker  # noqa: E402
from version import __version__  # noqa: E402
from query_view import DrawingQueryView  # noqa: E402
from ui import (  # noqa: E402
    KIND_LABEL,
    KIND_VALUE,
    LINK_TYPE_LABEL,
    SOURCE_LABEL,
    UPLOAD_COLUMN,
    UPGRADE_ONLY_COLUMN,
)
from ui.dialogs import choose_pending_recovery_action  # noqa: E402
from ui.theme import apply_app_styles, install_checkmark_style  # noqa: E402
from ui.upload_dialogs import UploadDialogsMixin  # noqa: E402
from ui.upload_dnd import UploadDragDropMixin  # noqa: E402
from ui.upload_tree import UploadTreeMixin  # noqa: E402
from ui.widgets import PlaceholderEntry  # noqa: E402


class UploadApp(
    UploadTreeMixin,
    UploadDragDropMixin,
    UploadDialogsMixin,
    TkinterDnD.Tk,
):
    def __init__(self):
        super().__init__()
        self.title("CAXA 图纸工具 v%s" % __version__)
        self.geometry("1240x780")
        self.cfg = config.load()
        self.manifest_path = None
        self.bundle = None
        self.items = []
        self.manual_borrows = []
        self.relations = []
        self.events = queue.Queue()
        self.busy = False
        self._last_identity = None
        self._active_request = 0
        self._last_result = None
        self._drag_source_row = ""
        self._drag_source_rows = ()
        self._drag_started = False
        self._drag_origin = None
        self._drag_target_row = ""
        self._drag_ghost = None
        self._inline_editor = None
        self._inline_target = ""
        self._inline_mode = ""
        self._tree_items = {}
        self._tree_relations = {}
        self._tree_codes = {}
        self._tree_product_groups = {}
        self._tree_product_nodes = {}
        self._series_product_required_codes: set[str] = set()
        self._batch_id = ""
        self.update_state = None
        self._available_update = None
        self._pending_update = None
        self._update_busy = False
        self._update_busy_label = ""
        self._update_after_id = None
        self._build_ui()
        self._apply_window_icon()
        self._init_update_state()
        self.drop_target_register(DND_FILES)
        self.dnd_bind("<<Drop>>", self._on_drop)
        self._poll_after_id = self.after(150, self._poll_events)

    def _apply_window_icon(self):
        icon = resource_path(os.path.join("assets", "app-icon.ico"))
        try:
            self.iconbitmap(icon)
            return
        except (OSError, tk.TclError):
            pass
        try:
            image = tk.PhotoImage(file=resource_path(os.path.join("assets", "app-icon.png")))
            small_icon = image.subsample(8)
            tiny_icon = image.subsample(16)
            self._window_icons = (image, small_icon, tiny_icon)
            self.iconphoto(True, small_icon, tiny_icon)
        except (OSError, tk.TclError):
            self.log("窗口图标加载失败：%s" % icon)

    def _build_ui(self):
        apply_app_styles(self, ttk.Style(self))

        self.notebook = ttk.Notebook(self)
        self.notebook.pack(fill="both", expand=True)
        self.upload_page = ttk.Frame(self.notebook)
        self.notebook.add(self.upload_page, text="上传")
        workspace = ttk.Frame(
            self.upload_page, padding=12, style="Workspace.TFrame"
        )
        workspace.pack(fill="both", expand=True)
        self.top_frame = ttk.Frame(workspace, style="Panel.TFrame")
        self.top_frame.pack(fill="x")
        self.action_buttons = []

        header = ttk.Frame(self.top_frame, style="Panel.TFrame", padding=(14, 12, 14, 4))
        header.pack(fill="x")
        header.columnconfigure(0, weight=1)
        ttk.Label(header, text="图纸上传", style="Title.TLabel").grid(row=0, column=0, sticky="w")
        self.bundle_var = tk.StringVar(value="未导入图纸")
        source = ttk.Label(header, textvariable=self.bundle_var, style="Source.TLabel", width=1)
        source.grid(row=1, column=0, columnspan=3, sticky="ew", pady=(3, 0))
        source.bind("<Configure>", lambda event: source.configure(wraplength=event.width))
        self.settings_button = ttk.Button(
            header, style="Toolbar.TButton", command=self._toggle_settings
        )
        self.settings_button.grid(row=0, column=1, padx=(0, 6))
        self.update_button = ttk.Button(
            header, text="检查更新", style="Toolbar.TButton", command=self.on_update_button
        )
        self.update_button.grid(row=0, column=2)
        self.action_buttons.append(self.update_button)

        self.toolbar = ttk.Frame(self.top_frame, style="Panel.TFrame", padding=(14, 8, 14, 12))
        self.toolbar.pack(fill="x")
        for text, command in (
            ("打开上传包…", self.open_bundle),
            ("打开上传包目录…", self.open_bundle_dir),
            ("添加图纸…", self.add_pdfs),
            ("添加文件夹…", self.add_pdf_folder),
        ):
            button = ttk.Button(self.toolbar, text=text, command=command, style="Toolbar.TButton")
            button.pack(side="left", padx=(0, 6))
            self.action_buttons.append(button)

        self.upload_button = ttk.Button(
            self.toolbar, text="开始上传", command=self.start_upload, style="Upload.TButton"
        )
        self.upload_button.pack(side="right")
        self.action_buttons.append(self.upload_button)
        precheck = ttk.Button(
            self.toolbar, text="规范并预检", command=self.normalize_and_precheck,
            style="Toolbar.TButton",
        )
        precheck.pack(side="right", padx=(8, 8))
        self.action_buttons.append(precheck)

        self._build_connection_settings()
        if not self.ip_var.get().strip() or not self.user_var.get().strip():
            self._toggle_settings()

        footer = ttk.Frame(workspace, style="Panel.TFrame")
        footer.pack(side="bottom", fill="x")
        self._build_status_panel(footer)

        work_area = ttk.Frame(workspace, style="Panel.TFrame", padding=12)
        work_area.pack(fill="both", expand=True, pady=(10, 8))
        actions = ttk.Frame(work_area, style="Panel.TFrame")
        actions.pack(fill="x", pady=(0, 8))
        ttk.Label(actions, text="上传清单", style="Title.TLabel").pack(side="left", padx=(0, 12))
        for text, command in (
            ("借用已有零件", self.add_relation_dialog),
            ("切换归属 / 借用", self.toggle_selected_relation_type),
            ("移除计划关系", self.delete_selected_relation),
        ):
            button = ttk.Button(actions, text=text, command=command)
            button.pack(side="left", padx=(0, 6))
            self.action_buttons.append(button)
        for text, command in (
            ("核实待定结果", self.recover_pending),
            ("发起审核打印", self.start_workflow_only),
        ):
            button = ttk.Button(actions, text=text, command=command)
            button.pack(side="right", padx=(6, 0))
            self.action_buttons.append(button)

        self._build_drawing_tree(work_area)
        self.update_idletasks()
        min_width = max(900, self.toolbar.winfo_reqwidth() + 24, actions.winfo_reqwidth() + 48)
        min_height = max(540, round(405 * float(self.tk.call("tk", "scaling"))))
        self.minsize(min_width, min_height)
        self.dnd_bind("<<DropEnter>>", self._on_drop_hover, add="+")
        self.dnd_bind("<<DropPosition>>", self._on_drop_hover, add="+")
        self.dnd_bind("<<DropLeave>>", lambda _event: self._set_drag_target(""), add="+")
        self.query_view = DrawingQueryView(self.notebook, self)
        self.notebook.add(self.query_view, text="图纸查询")
        self.notebook.bind(
            "<<NotebookTabChanged>>",
            self._on_notebook_tab_changed,
        )

    def _install_checkmark_style(self, style):
        """Replace clam's default X checkbutton mark with a crisp checkmark."""
        return install_checkmark_style(self, style)

    def _build_connection_settings(self):
        settings = ttk.Frame(self.top_frame, style="Panel.TFrame", padding=(14, 2, 14, 12))
        self.settings_frame = settings
        self.settings_button.configure(text="展开连接与流程设置")

        self.ip_var = tk.StringVar(value=str(self.cfg.get("caxa_server_ip") or ""))
        self.port_var = tk.StringVar(value=str(self.cfg.get("caxa_server_port") or "8900"))
        self.user_var = tk.StringVar(value=str(self.cfg.get("caxa_user") or ""))
        self.password_var = tk.StringVar(value=config.get_password(self.cfg))
        self.performer_var = tk.StringVar(value=str(self.cfg.get("workflow_performer") or ""))
        for column, (label, variable, mask) in enumerate(
            (
                ("CAXA 服务器地址", self.ip_var, ""),
                ("端口", self.port_var, ""),
                ("用户名", self.user_var, ""),
                ("密码（可留空）", self.password_var, "*"),
                ("审核人", self.performer_var, ""),
            )
        ):
            settings.columnconfigure(column, weight=1, uniform="settings")
            ttk.Label(settings, text=label, style="Panel.TLabel").grid(
                row=0, column=column, sticky="w", padx=(0, 10)
            )
            ttk.Entry(settings, textvariable=variable, show=mask, width=12).grid(
                row=1, column=column, sticky="ew", padx=(0, 10), pady=(3, 8)
            )

        self.duplicate_var = tk.StringVar(
            value=ui_logic.duplicate_policy_label(self.cfg.get("duplicate_policy"))
        )
        ttk.Label(settings, text="重复图号处理", style="Panel.TLabel").grid(
            row=2, column=0, sticky="w"
        )
        self.duplicate_combo = ttk.Combobox(
            settings, textvariable=self.duplicate_var, state="readonly", width=12,
            values=tuple(ui_logic.DUPLICATE_POLICY_LABELS.values()),
        )
        self.duplicate_combo.grid(row=2, column=1, sticky="ew", padx=(0, 10))
        ttk.Label(
            settings, style="Source.TLabel",
            text="升版会为已有图纸追加版次。复用会沿用已有图纸。",
        ).grid(row=3, column=0, columnspan=5, sticky="w", pady=(5, 0))

        self.workflow_var = tk.BooleanVar(
            value=bool(self.cfg.get("start_workflow_after_upload", False))
        )
        ttk.Checkbutton(
            settings, text="上传成功后发起“审核打印”流程", variable=self.workflow_var,
            style="Panel.TCheckbutton",
        ).grid(row=2, column=2, columnspan=3, sticky="w")

    def _toggle_settings(self):
        if self.settings_frame.winfo_manager():
            self.settings_frame.pack_forget()
            self.settings_button.configure(text="展开连接与流程设置")
        else:
            self.settings_frame.pack(fill="x", after=self.toolbar)
            self.settings_button.configure(text="收起连接与流程设置")

    def _build_status_panel(self, parent):
        status = ttk.Frame(parent, padding=(12, 6), style="Panel.TFrame")
        status.pack(fill="x")
        status.columnconfigure(0, weight=1)
        self.status_var = tk.StringVar(value="就绪")
        summary = ttk.Label(status, textvariable=self.status_var, style="Panel.TLabel", width=1)
        summary.grid(row=0, column=0, sticky="ew")
        summary.bind("<Configure>", lambda event: summary.configure(wraplength=event.width))
        self.log_button = ttk.Button(status, text="展开日志", command=self._toggle_log)
        self.log_button.grid(row=0, column=1, padx=(8, 0))

        self.log_frame = ttk.Frame(parent, padding=(12, 0, 12, 8), style="Panel.TFrame")
        self.log_text = tk.Text(
            self.log_frame, height=7, state="disabled", wrap="word", borderwidth=0,
            padx=8, pady=5, background="#f1f5fa", foreground="#243b55",
            font="TkFixedFont",
        )
        scroll = ttk.Scrollbar(self.log_frame, orient="vertical", command=self.log_text.yview)
        self.log_text.configure(yscrollcommand=scroll.set)
        scroll.pack(side="right", fill="y")
        self.log_text.pack(side="left", fill="both", expand=True)

    def _toggle_log(self):
        if self.log_frame.winfo_manager():
            self.log_frame.pack_forget()
            self.log_button.configure(text="展开日志")
        else:
            self.log_frame.pack(fill="x")
            self.log_text.see("end")
            self.log_button.configure(text="收起日志")

    def log(self, message: str):
        self.events.put(("log", message))

    def _append_ui_log(self, message: str):
        self.log_text.configure(state="normal")
        self.log_text.insert("end", str(message).rstrip() + "\n")
        line_count = int(self.log_text.index("end-1c").split(".")[0])
        if line_count > 5000:
            self.log_text.delete("1.0", "%d.0" % (line_count - 5000 + 1))
        self.log_text.see("end")
        self.log_text.configure(state="disabled")

    def _poll_events(self):
        try:
            query_view = getattr(self, "query_view", None)
            if query_view is not None:
                query_view.poll_events_once()
            while True:
                kind, payload = self.events.get_nowait()
                if kind == "log":
                    self._append_ui_log(payload)
                elif kind == "status":
                    self.status_var.set(str(payload))
                elif kind == "update_checked":
                    self._handle_update_checked(payload)
                elif kind == "update_error":
                    self._handle_update_error(payload)
                elif kind == "update_downloaded":
                    self._handle_update_downloaded(payload)
                elif kind == "update_download_error":
                    self._handle_update_download_error(payload)
                elif kind == "update_relaunch_ready":
                    self._handle_update_relaunch_ready(payload)
                elif kind == "update_relaunch_error":
                    self._handle_update_relaunch_error(payload)
                elif kind == "refresh":
                    self.refresh_tree()
                elif kind == "precheck_done":
                    snapshot, info = payload
                    ui_logic.apply_precheck_items(self.items, snapshot)
                    ui_logic.apply_relation_result(
                        self.relations, snapshot
                    )
                    self.set_busy(False)
                    self.refresh_tree()
                    products = list(info.get("machine_products") or [])
                    existing_products = sum(1 for row in products if row["exists"])
                    missing_products = len(products) - existing_products
                    missing_parts = list(info.get("missing_product_parts") or [])
                    missing_process_parts = list(
                        info.get("missing_process_parts") or []
                    )
                    process_parts_will_create = list(
                        info.get("process_parts_will_create") or []
                    )
                    duplicate_process_parts = list(
                        info.get("duplicate_process_parts") or []
                    )
                    missing_folders = [
                        row for row in products
                        if not row.get("folder_exists", True)
                    ]
                    existing_originals = list(
                        info.get("existing_original_items") or []
                    )
                    only_upgrade_count = int(
                        info.get("only_upgrade_count") or 0
                    )
                    borrow_after_upgrade_count = int(
                        info.get("borrow_after_upgrade_count") or 0
                    )
                    missing_borrow_positions = list(
                        info.get("missing_borrow_positions") or []
                    )
                    duplicate_parts = list(
                        info.get("duplicate_existing_parts") or []
                    )
                    planned_parents = list(
                        info.get("planned_parent_items")
                        or ui_logic.relation_parent_preview_by_code(
                            self.items, self.relations
                        ).values()
                    )
                    planned_parent_warnings = list(
                        info.get("planned_parent_warnings")
                        or [
                            row
                            for row in planned_parents
                            if row.get("warnings")
                        ]
                    )
                    missing_names = [
                        row for row in products
                        if row.get("requires_product_name", not row["exists"])
                        and not str(row.get("requested_name") or "").strip()
                    ]
                    self._set_series_product_required(
                        {
                            drawing_bundle.normalize_code(row.get("code"))
                            for row in products
                            if row.get("requires_product_name", not row["exists"])
                        }
                    )
                    if missing_names:
                        self._select_machine_code(missing_names[0]["code"])
                    product_text = ""
                    if products:
                        product_text = (
                            "；03整机产品已有 %d 个，待新建 %d 个，"
                            "缺少整机零件 %d 个，缺少系列目录 %d 个"
                            % (
                                existing_products,
                                missing_products,
                                len(missing_parts),
                                len(missing_folders),
                            )
                        )
                    if missing_process_parts:
                        product_text += "，缺少 02 半成品零件 %d 个" % len(
                            missing_process_parts
                        )
                    if process_parts_will_create:
                        product_text += "；02半成品叶子待创建 %d 个" % len(
                            process_parts_will_create
                        )
                    self.status_var.set(
                        "预检完成：已有原件 %d 个（不借用 %d，按计划借用 %d），"
                        "共 %d 条关系（归属 %d，借用 %d）；"
                        "预计上级提醒 %d 条%s"
                        % (
                            len(existing_originals),
                            only_upgrade_count,
                            borrow_after_upgrade_count,
                            info["checked_relations"],
                            info["own_count"],
                            info["borrow_count"],
                            len(planned_parent_warnings),
                            product_text,
                        )
                    )
                    planned_parent_detail = ""
                    if planned_parents:
                        planned_parent_detail = (
                            "\n\n预计挂接上级（上传前请核对这些关系）：\n"
                            + "\n".join(
                                ui_logic.relation_parent_preview_lines(
                                    planned_parents, limit=40
                                )
                            )
                        )
                        if len(planned_parents) > 40:
                            planned_parent_detail += (
                                "\n…另有 %d 项可在层级树查看"
                                % (len(planned_parents) - 40)
                            )
                    product_detail = ""
                    if missing_products:
                        product_detail = (
                            "\n\n有 %d 个03整机所属产品尚不存在。"
                            "请双击上传清单中对应的系列产品行填写各自的"
                            "系列产品名称；"
                            "上传时会以整机图号为产品代号创建。"
                            % missing_products
                        )
                    part_detail = ""
                    if missing_parts:
                        part_detail = (
                            "\n\n以下 03 整机的产品已存在，上传时会自动创建缺少的整机零件：\n"
                            + "\n".join(
                                str(row.get("code") or "")
                                for row in missing_parts[:20]
                            )
                        )
                    process_detail = ""
                    if missing_process_parts:
                        process_detail = (
                            "\n\n以下02半成品的既有分组或根产品不满足规则，"
                            "上传已阻止。助手只允许创建已存在 02.x 分组下的"
                            "叶子层级：\n"
                            + "\n".join(
                                "%s（%s）"
                                % (
                                    row.get("code") or "",
                                    row.get("blocked_reason") or "不能自动建立",
                                )
                                for row in missing_process_parts[:20]
                            )
                        )
                    process_create_detail = ""
                    if process_parts_will_create:
                        process_create_detail = (
                            "\n\n以下 02 半成品零件会自动建在现有的最近上级零件下：\n"
                            + "\n".join(
                                "%s（上级 %s）"
                                % (
                                    row.get("code") or "",
                                    row.get("parent_code") or "",
                                )
                                for row in process_parts_will_create[:20]
                            )
                        )
                    folder_detail = ""
                    if missing_folders:
                        folder_detail = (
                            "\n\n以下系列产品目录在 CAXA 中不存在，"
                            "上传已阻止；请先在 CAXA 设计树中建立或修正：\n"
                            + "\n".join(
                                "%s → %s"
                                % (row.get("code"), row.get("folder") or "")
                                for row in missing_folders[:20]
                            )
                        )
                    missing_links = list(info.get("missing_link_children") or [])
                    link_detail = ""
                    if missing_links:
                        link_detail = (
                            "\n\n以下手工借用子项在 CAXA 中不存在，将跳过并报错：\n"
                            + "\n".join(missing_links[:20])
                        )
                    original_detail = ""
                    existing_relations = list(
                        info.get("existing_relation_items") or []
                    )
                    borrow_conversions = list(
                        info.get("borrow_conversion_codes") or []
                    )
                    if existing_relations:
                        original_detail = (
                            "\n\n以下图号在 CAXA 中已有关系，"
                            "预检将保留现有关系并只追加版次：\n"
                            + "\n".join(
                                "%s ← %s（已有%s关系）"
                                % (
                                    row.get("parent_code") or "",
                                    row.get("code") or "",
                                    "归属"
                                    if row.get("link_type") == "own"
                                    else "借用",
                                )
                                for row in existing_relations[:20]
                            )
                        )
                    if borrow_conversions:
                        original_detail += (
                            "\n\n以下图号在 CAXA 中已有原件，"
                            "但当前父级下未确认到同一条关系；"
                            "预检将计划归属改为借用，可在「借用处理」列调整：\n"
                            + "\n".join(borrow_conversions[:20])
                        )
                    borrow_position_detail = ""
                    if missing_borrow_positions:
                        borrow_position_detail = (
                            "\n\n以下已有原件选择了「按计划借用」，"
                            "但没有设置借用父级，上传已阻止：\n"
                            + "\n".join(missing_borrow_positions[:20])
                        )
                    duplicate_part_detail = ""
                    if duplicate_parts:
                        duplicate_part_detail = (
                            "\n\n以下图号的原件查询结果不一致。"
                            "请在 CAXA 设计树中检查重复显示的挂接及借用属性：\n"
                            + "\n".join(duplicate_parts[:20])
                        )
                    if duplicate_process_parts:
                        duplicate_part_detail += (
                            "\n\n以下 02 半成品或其上级的原件无法确认，或存在多个归属挂接。"
                            "请在 CAXA 设计树中检查后重试：\n"
                            + "\n".join(
                                "%s（上级 %s）"
                                % (
                                    row.get("code") or "",
                                    row.get("parent_code") or "",
                                )
                                for row in duplicate_process_parts[:20]
                            )
                        )
                    message = (
                        "共 %d 条关系：归属子件 %d 条，借用 %d 条。\n"
                        "可在层级树中双击关系行进行人工勘误切换。"
                        + planned_parent_detail
                        + product_detail
                        + part_detail
                        + process_detail
                        + process_create_detail
                        + folder_detail
                        + link_detail
                        + original_detail
                        + borrow_position_detail
                        + duplicate_part_detail
                    ) % (
                        info["checked_relations"],
                        info["own_count"],
                        info["borrow_count"],
                    )
                    if (
                        missing_names
                        or missing_parts
                        or missing_process_parts
                        or missing_links
                        or missing_folders
                        or missing_borrow_positions
                        or duplicate_parts
                        or planned_parent_warnings
                    ):
                        messagebox.showwarning("CAXA 预检需要处理", message)
                    else:
                        messagebox.showinfo("CAXA 设计树预检完成", message)
                elif kind == "upload_done":
                    snapshot, result, task_settings, workflow_only = payload
                    identity_now = None
                    try:
                        identity_now = ui_logic.identity_key(self._build_settings())
                    except Exception:
                        identity_now = None
                    same_identity = (
                        identity_now is None
                        or identity_now == ui_logic.identity_key(task_settings)
                    )
                    if same_identity:
                        ui_logic.apply_upload_result(self.items, snapshot)
                        ui_logic.apply_relation_result(self.relations, snapshot)
                    else:
                        ui_logic.invalidate_successes(
                            self.items, "上传期间账号/服务器已变更，结果未合并"
                        )
                    self._last_result = result
                    self.set_busy(False)
                    self.refresh_tree()
                    summary = ui_logic.summary_message(result)
                    if result.get("ok"):
                        self.status_var.set("完成")
                        messagebox.showinfo("上传结果", summary)
                    else:
                        self.status_var.set("上传未全部成功")
                        messagebox.showwarning("上传结果（需人工确认）", summary)
                    if result.get("duplicate") and not workflow_only:
                        if messagebox.askyesno(
                            "相同批次已完成",
                            summary + "\n\n是否作为“新任务”重新提交一次？\n"
                            "（内容或账号变化会自动视为新任务；重传会新建版次）",
                        ):
                            self.start_upload(force_new_task=True)
                elif kind == "manual_done":
                    snapshot, result = payload
                    ui_logic.apply_relation_result(self.relations, snapshot)
                    self.set_busy(False)
                    self.refresh_tree()
                    self.status_var.set(
                        "手动关系：完成 %d，已存在 %d，缺失 %d，失败 %d"
                        % (
                            result["borrowed"],
                            result["skipped"],
                            result["missing"],
                            result["failed"],
                        )
                    )
                    messagebox.showinfo(
                        "手动借用结果",
                        "已建立/确认 %d 条，已存在 %d 条，缺对象 %d 条，失败 %d 条"
                        % (
                            result["borrowed"],
                            result["skipped"],
                            result["missing"],
                            result["failed"],
                        ),
                    )
                elif kind == "undo_borrow_done":
                    parent_code, child_code, result = payload
                    cleaned = ui_logic.remove_unlinked_relation(
                        self.relations,
                        self.manual_borrows,
                        parent_code,
                        child_code,
                    )
                    self.relations = cleaned["relations"]
                    self.manual_borrows = cleaned["manual_borrows"]
                    if self.bundle is not None:
                        self.bundle["relations"] = self.relations
                        self.bundle["manual_borrows"] = self.manual_borrows
                    self._sync_relation_item_fields()
                    self.set_busy(False)
                    self.refresh_tree()
                    self.status_var.set(
                        "已撤回本批借用：%s ← %s" % (parent_code, child_code)
                    )
                    messagebox.showinfo(
                        "撤回本批借用",
                        "%s ← %s：%s。\n"
                        "本地上传计划已同步移除该错误借用；如需改挂其他父级，请在树中重新建立关系后点击“开始上传”。"
                        % (
                            parent_code,
                            child_code,
                            result.get("note") or "已解除本批新建借用",
                        ),
                    )
                elif kind == "undo_borrow_pending":
                    parent_code, child_code, reason = payload
                    for relation in self.relations:
                        if (
                            drawing_bundle.normalize_code(relation.get("parent_code"))
                            == drawing_bundle.normalize_code(parent_code)
                            and drawing_bundle.normalize_code(relation.get("child_code"))
                            == drawing_bundle.normalize_code(child_code)
                        ):
                            relation["link_status"] = "待核实"
                            relation["note"] = reason
                            relation["created_by_batch"] = False
                    self.set_busy(False)
                    self.refresh_tree()
                    self.status_var.set("撤回借用结果待核实：%s ← %s" % (parent_code, child_code))
                    messagebox.showwarning(
                        "撤回结果待核实",
                        "%s\n\n请到“核实待定结果”中查看并确认 CAXA 实际状态。" % reason,
                    )
                elif kind == "recovery_done":
                    successes, failures = payload
                    self.set_busy(False)
                    lines = []
                    if successes:
                        lines.append(
                            "已自动回读确认成功 %d 项：" % len(successes)
                        )
                        lines.extend("· " + value for value in successes[:12])
                    if failures:
                        lines.append(
                            "仍保持待核实 %d 项：" % len(failures)
                        )
                        lines.extend("· " + value for value in failures[:12])
                        if len(failures) > 12:
                            lines.append(
                                "· 其余 %d 项请缩小选择范围处理"
                                % (len(failures) - 12)
                            )
                        messagebox.showwarning(
                            "待核实结果", "\n".join(lines)
                        )
                    elif successes:
                        messagebox.showinfo(
                            "核实成功", "\n".join(lines)
                        )
                    self.status_var.set(
                        "待核实处理完成：成功 %d 项，未确认 %d 项"
                        % (len(successes), len(failures))
                    )
                elif kind == "recovery_error":
                    self.set_busy(False)
                    self.status_var.set("待核实回读失败")
                    messagebox.showerror("待核实结果", str(payload))
                elif kind == "done":
                    self.set_busy(False)
                    self.status_var.set("完成")
                    messagebox.showinfo("完成", str(payload))
                elif kind == "error":
                    self.set_busy(False)
                    self.status_var.set("失败")
                    messagebox.showerror("错误", str(payload))
                elif kind == "task_error":
                    self.set_busy(False)
                    self.refresh_tree()
                    self.status_var.set("失败")
                    messagebox.showerror("任务失败", str(payload))
        except queue.Empty:
            pass
        except Exception as exc:
            traceback.print_exc()
            try:
                self._append_ui_log(
                    "界面事件处理异常：%s: %s\n"
                    % (type(exc).__name__, exc),
                )
            except tk.TclError:
                pass
        finally:
            try:
                if self.winfo_exists():
                    self._poll_after_id = self.after(150, self._poll_events)
            except tk.TclError:
                pass

    def destroy(self):
        query_view = getattr(self, "query_view", None)
        if query_view is not None:
            try:
                query_view.shutdown()
            except Exception:
                pass
        if self._update_after_id is not None:
            try:
                self.after_cancel(self._update_after_id)
            except Exception:
                pass
            self._update_after_id = None
        if self._poll_after_id is not None:
            try:
                self.after_cancel(self._poll_after_id)
            except Exception:
                pass
            self._poll_after_id = None
        super().destroy()

    def set_busy(self, busy: bool):
        """Freeze every mutating entry point for the duration of one task."""
        self.busy = bool(busy)
        state = "disabled" if busy else "normal"
        for button in getattr(self, "action_buttons", []):
            try:
                button.configure(state=state)
            except tk.TclError:
                pass
        # Account/server/widget settings are frozen too: a task must not be
        # shown as successful under an account the user switched to mid-run.
        for widget, normal_state in self._config_widget_states().items():
            try:
                widget.configure(state=normal_state if not busy else "disabled")
            except tk.TclError:
                pass
        try:
            self.tree.configure(selectmode="none" if busy else "extended")
        except tk.TclError:
            pass
        self._refresh_update_button()
        if not busy:
            self._maybe_start_pending_update()

    def _blocked_by_busy(self) -> bool:
        if self.busy:
            self.status_var.set("当前任务进行中，暂时不能修改清单或再次提交")
            return True
        return False

    def _blocked_by_update(self) -> bool:
        if self._update_busy or self._pending_update is not None:
            self.status_var.set("正在下载或安装更新，暂时不能开始 CAXA 写入")
            return True
        return False

    def _config_widget_states(self) -> dict:
        """Editable account/widgets in the top form, with their normal state."""
        if getattr(self, "_config_states_cache", None) is not None:
            return self._config_states_cache
        states = {}

        def walk(widget):
            for child in widget.winfo_children():
                if child in getattr(self, "action_buttons", []):
                    continue
                try:
                    cls = child.winfo_class()
                except tk.TclError:
                    continue
                if cls in ("TEntry", "TCombobox", "TCheckbutton", "Entry", "Checkbutton"):
                    try:
                        states[child] = str(child.cget("state")) or "normal"
                    except tk.TclError:
                        states[child] = "normal"
                walk(child)

        walk(self.top_frame)
        self._config_states_cache = states
        return states

    def _init_update_state(self):
        self.update_state = update_checker.UpdateStateStore()
        checked_today = self.update_state.checked_today()
        self._available_update = (
            self.update_state.cached_update(__version__) if checked_today else None
        )
        self._refresh_update_button()
        if self._automatic_update_check_enabled() and not checked_today:
            self._update_after_id = self.after(700, self._start_daily_update_check)

    def _ensure_batch_id(self) -> str:
        if self.bundle is None:
            return ""
        current = str(self.bundle.get("batch_id") or "").strip()
        if current:
            self._batch_id = current
            return current
        self._batch_id = "B%s-%s" % (
            time.strftime("%Y%m%d%H%M%S"),
            uuid.uuid4().hex[:12],
        )
        self.bundle["batch_id"] = self._batch_id
        return self._batch_id

    def _automatic_update_check_enabled(self) -> bool:
        disabled = os.environ.get("CAXA_DISABLE_UPDATE_CHECK", "").strip()
        if disabled.lower() in ("1", "true", "yes", "on"):
            return False
        forced = os.environ.get("CAXA_ENABLE_UPDATE_CHECK", "").strip()
        return bool(getattr(sys, "frozen", False)) or forced.lower() in (
            "1",
            "true",
            "yes",
            "on",
        )

    def _start_daily_update_check(self):
        self._update_after_id = None
        if self.update_state.checked_today():
            return
        if self.busy or self._update_busy:
            self._update_after_id = self.after(700, self._start_daily_update_check)
            return
        self._start_update_check(manual=False)

    def _refresh_update_button(self):
        if not hasattr(self, "update_button"):
            return
        if self._update_busy:
            text = self._update_busy_label or "检查中…"
            state = "disabled"
        elif self._pending_update is not None:
            text = "更新待安装"
            state = "disabled"
        elif self.busy:
            text = "检查更新"
            state = "disabled"
        elif self._available_update is not None:
            text = "下载 v%s" % self._available_update.latest_version
            state = "normal"
        else:
            text = "检查更新"
            state = "normal"
        try:
            self.update_button.configure(text=text, state=state)
        except tk.TclError:
            pass

    def on_update_button(self):
        if self.busy:
            self.status_var.set("当前任务进行中，暂时不能检查或下载更新")
            return
        if self._update_busy:
            return
        if self._available_update is not None:
            self._start_update_download()
            return
        self._start_update_check(manual=True)

    def _start_update_check(self, *, manual: bool):
        if self._update_busy or self.busy:
            return
        self._update_busy = True
        self._update_busy_label = "检查中…"
        self._refresh_update_button()
        self.status_var.set("正在检查 GitHub 最新版本…")
        threading.Thread(
            target=self._check_update_worker,
            args=(manual,),
            daemon=True,
        ).start()

    def _check_update_worker(self, manual: bool):
        try:
            info = update_checker.check_for_update(__version__)
            try:
                self.update_state.mark_attempt(success=True, info=info)
            except Exception:
                pass
            self.events.put(("update_checked", (info, manual)))
        except Exception as exc:
            try:
                self.update_state.mark_attempt(
                    success=False,
                    error="%s: %s" % (type(exc).__name__, exc),
                )
            except Exception:
                pass
            self.events.put(("update_error", (exc, manual)))

    def _handle_update_checked(self, payload):
        info, manual = payload
        self._update_busy = False
        self._update_busy_label = ""
        if info.available:
            self._available_update = info
            message = (
                "发现新版本 v%s，点击“下载 v%s”从 GitHub 获取。"
                % (info.latest_version, info.latest_version)
            )
            self.log(message)
            self.status_var.set(message)
            if manual:
                messagebox.showinfo(
                    "发现新版本",
                    "%s\n\n当前版本：v%s\n最新版本：v%s"
                    % (message, __version__, info.latest_version),
                )
        else:
            self._available_update = None
            message = "当前已是最新版本 v%s" % __version__
            self.log(message)
            self.status_var.set(message)
            if manual:
                messagebox.showinfo("检查更新", message)
        self._refresh_update_button()

    def _handle_update_error(self, payload):
        exc, manual = payload
        self._update_busy = False
        self._update_busy_label = ""
        message = "检查更新失败：%s: %s" % (type(exc).__name__, exc)
        self.log(message)
        self.status_var.set("检查更新失败")
        if manual:
            messagebox.showwarning("检查更新", message)
        self._refresh_update_button()

    def _start_update_download(self):
        if self._update_busy or self.busy or self._available_update is None:
            return
        info = self._available_update
        self._update_busy = True
        self._update_busy_label = "下载中…"
        self._refresh_update_button()
        self.status_var.set("正在从 GitHub 下载 v%s…" % info.latest_version)
        threading.Thread(
            target=self._download_update_worker,
            args=(info,),
            daemon=True,
        ).start()

    def _download_update_worker(self, info):
        try:
            path = update_checker.download_update(info)
            self.events.put(("update_downloaded", (info, path)))
        except Exception as exc:
            self.events.put(("update_download_error", (info, exc)))

    def _handle_update_downloaded(self, payload):
        info, path = payload
        if self.busy:
            self._pending_update = (info, Path(path))
            self._update_busy = False
            self._update_busy_label = ""
            message = (
                "新版本 v%s 已下载并校验；当前任务完成后再自动覆盖并重启。"
                % info.latest_version
            )
            self.log(message)
            self.status_var.set(message)
            self._refresh_update_button()
            return
        self._update_busy_label = "启动新版…"
        self._refresh_update_button()
        self.log(
            "新版本 v%s 已下载并通过 SHA-256 校验，正在启动新版：%s"
            % (info.latest_version, path)
        )
        self.status_var.set("更新已下载，正在启动新版…")
        threading.Thread(
            target=self._relaunch_update_worker,
            args=(info, Path(path)),
            daemon=True,
        ).start()

    def _maybe_start_pending_update(self):
        if self._pending_update is None or self.busy or self._update_busy:
            return
        info, path = self._pending_update
        self._pending_update = None
        self._update_busy = True
        self._update_busy_label = "启动新版…"
        self._refresh_update_button()
        self.status_var.set("当前任务已完成，正在启动新版…")
        threading.Thread(
            target=self._relaunch_update_worker,
            args=(info, path),
            daemon=True,
        ).start()

    def _handle_update_download_error(self, payload):
        info, exc = payload
        self._update_busy = False
        self._update_busy_label = ""
        self._available_update = None
        try:
            self.update_state.clear_cached_update()
        except OSError as cache_error:
            self.log("无法清除更新缓存：%s" % cache_error)
        self._refresh_update_button()
        message = "下载 v%s 失败：%s: %s" % (
            info.latest_version,
            type(exc).__name__,
            exc,
        )
        self.log(message)
        self.status_var.set("更新下载失败")
        messagebox.showerror("更新下载失败", message + "\n请点击“检查更新”后重试。")

    def _relaunch_update_worker(self, info, path: Path):
        try:
            install_target = (
                Path(sys.executable)
                if getattr(sys, "frozen", False)
                else None
            )
            update_checker.launch_update(
                path,
                install_target=install_target,
                parent_pid=os.getpid(),
            )
        except Exception as exc:
            self.events.put(("update_relaunch_error", (info, exc)))
            return
        self.events.put(("update_relaunch_ready", (info, path)))

    def _handle_update_relaunch_ready(self, payload):
        _info, path = payload
        # Keep CAXA writes blocked until the old process has exited.
        self.log("新版本已启动，正在关闭当前版本：%s" % path)
        self.status_var.set("新版本已启动，正在关闭当前版本…")
        self.after(250, self.destroy)

    def _handle_update_relaunch_error(self, payload):
        info, exc = payload
        self._update_busy = False
        self._update_busy_label = ""
        self._refresh_update_button()
        message = "新版本 v%s 已下载，但无法启动：%s" % (
            info.latest_version,
            exc,
        )
        self.log(message)
        self.status_var.set("新版启动失败")
        messagebox.showerror("更新启动失败", message)

    def _on_notebook_tab_changed(self, _event=None):
        query_view = getattr(self, "query_view", None)
        if query_view is None:
            return
        try:
            if self.notebook.select() == str(query_view):
                query_view.on_tab_selected()
        except tk.TclError:
            pass

    def add_pdf_folder(self):
        if self._blocked_by_busy():
            return
        path = filedialog.askdirectory(title="选择包含 PDF 的文件夹")
        if path:
            self.add_pdfs([path])

    def add_pdfs(self, paths=None, parent_code=""):
        if self._blocked_by_busy():
            return
        if paths is None:
            paths = filedialog.askopenfilenames(
                title="选择已拆分并重命名的 PDF",
                filetypes=[("PDF", "*.pdf")],
            )
        if not paths:
            return
        collection = ui_logic.collect_pdf_paths(paths)
        pdf_paths = collection["files"]
        ignored_count = int(collection["ignored"] or 0)
        for error in collection["errors"]:
            self.log("文件夹读取失败：%s" % error)
        if not pdf_paths:
            message = "未找到 PDF 文件"
            if ignored_count:
                message += "；已忽略 %d 个文件夹或非 PDF 文件" % ignored_count
            if collection["errors"]:
                message += "；读取失败 %d 个路径" % len(collection["errors"])
            messagebox.showinfo("没有可导入的 PDF", message)
            self.status_var.set(message)
            return
        existing = {
            os.path.normcase(os.path.abspath(item.get("file_path") or ""))
            for item in self.items
        }
        added = 0
        duplicate_count = 0
        added_codes: set[str] = set()
        for path in pdf_paths:
            path = os.path.abspath(str(path))
            if os.path.normcase(path) in existing:
                duplicate_count += 1
                continue
            code, name, errors = drawing_bundle.parse_drawing_filename(path)
            kind, machine = drawing_bundle.infer_kind(code)
            parent_code = drawing_bundle.normalize_code(parent_code)
            relation_type = (
                drawing_bundle.default_link_type(parent_code, code)
                if parent_code and kind == "component"
                else ""
            )
            borrow = relation_type == "borrow"
            if kind == "component" and parent_code.startswith("03."):
                machine = parent_code if parent_code.startswith("03.") else ""
            elif parent_code and kind == "process_doc" and not machine:
                machine = parent_code if parent_code.startswith("03.") else ""
            item = {
                "source": os.path.basename(path),
                "page": 1,
                "file_path": path,
                "code": code,
                "name": "" if drawing_bundle.is_single_letter_process_code(code) else name,
                "machine": machine,
                "series_product_folder": (
                    drawing_bundle.series_product_folder(machine)
                    if kind == "machine_drawing"
                    else ""
                ),
                "kind": kind,
                "borrow": borrow,
                "borrow_to": parent_code if borrow else "",
                "parent_code": (
                    parent_code if relation_type == "own" else ""
                ),
                "upload_sel": not errors,
                "status": (
                    "文件名不符合"
                    if errors
                    else "待上传（次级条目）"
                    if borrow
                    else "待上传"
                ),
                "target": "",
                "note": "；".join(errors),
            }
            drawing_bundle.register_fingerprint(item, force=True)
            self.items.append(item)
            existing.add(os.path.normcase(path))
            added += 1
            if code:
                added_codes.add(code)
            if parent_code and kind == "component":
                self._add_relation(
                    parent_code,
                    code,
                    link_type=relation_type or None,
                    source="drag",
                    refresh=False,
                )
        if added:
            if self.bundle is None:
                self.bundle = {
                    "schema": "caxa-drawing-upload-bundle",
                    "schema_version": 1,
                    "items": self.items,
                    "assemblies": [],
                    "manual_borrows": self.manual_borrows,
                    "relations": self.relations,
                    "warnings": [],
                }
            else:
                self.bundle["items"] = self.items
                self.bundle["relations"] = self.relations
            self._ensure_batch_id()
            inferred = drawing_bundle.infer_code_relations(
                self.bundle,
                child_codes=added_codes,
                log=self.log,
            )
            self.relations = list(self.bundle["relations"])
            self.bundle["relations"] = self.relations
            self._sync_relation_item_fields()
            self.bundle_var.set("手工拖入的 PDF：%d 项" % len(self.items))
            self.refresh_tree()
            message = "已加入 %d 项" % added
            if inferred:
                message += "，按图号自动匹配 %d 条子级关系" % len(inferred)
            if duplicate_count:
                message += "，跳过已存在 %d 项" % duplicate_count
            if ignored_count:
                message += "，忽略 %d 个文件夹或非 PDF 文件" % ignored_count
            if collection["errors"]:
                message += "，%d 个路径读取失败" % len(collection["errors"])
            message += "；标红行可双击修正或点“规范并预检”"
            self.status_var.set(message)
            self.log(message)

    def normalize_and_precheck(self):
        if self._blocked_by_busy():
            return
        if not self.items:
            messagebox.showinfo("提示", "当前列表中没有图纸条目")
            return
        self._commit_inline_edit()
        result = self.normalize_filenames(show_feedback=False)
        message = "文件名规范完成：更新 %d 项" % result["updated"]
        if result["skipped"]:
            message += "，需人工修正 %d 项" % result["skipped"]
        message += "；继续执行本地检查与 CAXA 预检"
        self.status_var.set(message)
        self.log(message)
        self.check_bundle()

    def _confirmed_pdf_fingerprint(self, item: dict) -> dict | None:
        """Return the observed fingerprint, or None when a change is declined."""
        path = item.get("file_path") or ""
        if not os.path.isfile(path):
            return {}
        digest, size = drawing_bundle.compute_fingerprint(path)
        expected_hash = str(item.get("sha256") or "").lower()
        expected_size = item.get("size")
        changed = (
            (expected_hash and expected_hash != digest)
            or (expected_size is not None and str(expected_size) != str(size))
        )
        if changed and not messagebox.askyesno(
            "PDF 内容已变更",
            "文件与导入时的内容不同：\n%s\n\n"
            "确认使用当前 PDF 内容？" % path,
            parent=self,
        ):
            return None
        return {
            "sha256": digest,
            "size": size,
            "fingerprint_source": item.get("fingerprint_source") or "import",
        }

    def normalize_filenames(self, show_feedback=True):
        """Fill code/name/machine from the file name; never rename the source.

        Uploads always use the canonical target name through staging, so the
        user's files stay untouched.
        """
        if self._blocked_by_busy():
            return {"updated": 0, "skipped": 0, "errors": []}
        if not self.items:
            if show_feedback:
                messagebox.showinfo("提示", "当前列表中没有图纸条目")
            return {"updated": 0, "skipped": 0, "errors": []}
        updated_count = 0
        skipped_errors = []
        updates = []
        code_mapping = {}
        for item in self.items:
            file_path = item.get("file_path") or ""
            if not file_path or not os.path.isfile(file_path):
                continue
            fields, errors = ui_logic.normalized_filename_fields(item, file_path)
            if errors:
                skipped_errors.append(
                    "%s：%s" % (os.path.basename(file_path), "；".join(errors))
                )
                continue
            try:
                fingerprint = self._confirmed_pdf_fingerprint(item)
            except OSError as exc:
                skipped_errors.append("%s：读取 PDF 失败（%s）" % (os.path.basename(file_path), exc))
                continue
            if fingerprint is None:
                skipped_errors.append("%s：PDF 内容变更尚未确认" % os.path.basename(file_path))
                continue
            code = fields["code"]
            old_code = drawing_bundle.normalize_code(item.get("code"))
            if old_code and old_code != code:
                code_mapping[old_code] = code
            updates.append(
                (
                    item,
                    old_code,
                    str(item.get("kind") or ""),
                    drawing_bundle.normalize_code(item.get("machine")),
                    fields,
                    fingerprint,
                )
            )

        ui_logic.rekey_planned_codes(
            self.items,
            self.relations,
            self.manual_borrows,
            code_mapping,
        )
        for item, old_code, old_kind, old_machine, fields, fingerprint in updates:
            content_changed = bool(
                item.get("sha256")
                and fingerprint.get("sha256")
                and str(item["sha256"]).lower() != fingerprint["sha256"]
            )
            item.update(fields)
            item.pop("manual_machine_override", None)
            if fields["kind"] == "machine_drawing":
                item["series_product_folder"] = (
                    str(item.get("series_product_folder") or "").strip()
                    or drawing_bundle.series_product_folder(fields["code"])
                )
            elif fields["kind"] == "component":
                item["series_product_name"] = ""
                item["series_product_folder"] = ""
            item.update(fingerprint)
            item["filename_error"] = ""
            item["note"] = ""
            if item.get("status") == "文件名不符合":
                item["upload_sel"] = True
                item["status"] = "待上传（次级条目）" if item.get("borrow") else "待上传"
            elif content_changed or (
                old_code,
                old_kind,
                old_machine,
            ) != (
                fields["code"],
                fields["kind"],
                fields["machine"],
            ):
                ui_logic.invalidate_item(item, "文件名已规范化，需重新上传")
            updated_count += 1

        self._series_product_required_codes.clear()
        if self.bundle is not None:
            self.bundle["items"] = self.items
            self.bundle["relations"] = self.relations
            self.bundle["manual_borrows"] = self.manual_borrows
        self.refresh_tree()
        msg = "已按文件名补全 %d 项；上传时按规范目标名提交，源文件不改名" % updated_count
        if skipped_errors:
            msg += "；另有 %d 项需人工双击修正：\n%s" % (
                len(skipped_errors),
                "\n".join(skipped_errors[:8]),
            )
            if show_feedback:
                messagebox.showwarning("文件名规范化结果", msg)
            else:
                self.status_var.set(msg)
                self.log(msg)
        else:
            self.status_var.set(msg)
            self.log(msg)
        return {
            "updated": updated_count,
            "skipped": len(skipped_errors),
            "errors": skipped_errors,
        }

    def open_bundle(self):
        path = filedialog.askopenfilename(
            title="选择 manifest.json 或上传包目录内的 manifest.json",
            filetypes=[("上传包清单", "manifest.json"), ("JSON", "*.json")],
        )
        if not path:
            return
        self._load_bundle_from_path(path)

    def open_bundle_dir(self):
        path = filedialog.askdirectory(title="选择图纸上传包目录")
        if not path:
            return
        self._load_bundle_from_path(path)

    def _load_bundle_from_path(self, path: str):
        if self._blocked_by_busy():
            return
        try:
            manifest_path, bundle = drawing_bundle.load_bundle(path)
            self._close_inline_editor()
            self._series_product_required_codes.clear()
            self.manifest_path = manifest_path
            self.bundle = bundle
            self._ensure_batch_id()
            self.items = list(bundle.get("items") or [])
            self.manual_borrows = list(bundle.get("manual_borrows") or [])
            self.relations = drawing_bundle.normalize_manifest_relations(bundle)
            self._hydrate_batch_undoable_borrows()
            self._sync_relation_item_fields()
            self.bundle_var.set(str(manifest_path.parent))
            self.refresh_tree()
            inferred = int(bundle.get("auto_prefix_relation_count") or 0)
            self.status_var.set(
                "已加载 %d 项%s，可点击“上传”列切换选择"
                % (
                    len(self.items),
                    "，按图号自动匹配 %d 条子级关系" % inferred
                    if inferred
                    else "",
                )
            )
            self.log("已打开上传包：%s" % manifest_path.parent)
        except Exception as exc:
            messagebox.showerror("打开失败", str(exc))

    def _build_settings(self) -> dict:
        return ui_logic.snapshot_settings(
            ip=self.ip_var.get(),
            port=self.port_var.get(),
            user=self.user_var.get(),
            password=self.password_var.get(),
            duplicate_policy=ui_logic.duplicate_policy_value(self.duplicate_var.get()),
            start_workflow=bool(self.workflow_var.get()),
            performer=self.performer_var.get(),
        )

    def _note_identity(self, settings: dict):
        """Another server/account invalidates every previous success state."""
        key = ui_logic.identity_key(settings)
        if self._last_identity is not None and key != self._last_identity:
            changed = ui_logic.invalidate_successes(
                self.items, "服务器/账号已变更，需重新上传"
            )
            for relation in self.relations:
                if relation.get("link_status") in ("已借用", "已归属", "已存在"):
                    relation["link_status"] = ""
                    relation["note"] = "服务器/账号已变更，需重新执行"
            if changed:
                self.log("CAXA 服务器或账号已变更，%d 项原成功状态已失效" % changed)
                self.refresh_tree()
        self._last_identity = key

    def check_bundle(self):
        if self._blocked_by_busy():
            return
        if not self.bundle:
            messagebox.showwarning("提示", "请先打开上传包或添加 PDF")
            return
        self._commit_inline_edit()
        self._ensure_batch_id()
        snapshot = ui_logic.snapshot_manifest(self.bundle)
        result = preview_bundle(snapshot)
        self.status_var.set(
            "总项 %(items)d，选择 %(selected)d，文件缺失 %(missing_files)d，"
            "命名/字段异常 %(invalid_names)d，内容校验失败 %(fingerprint_errors)d"
            % result
        )
        if not result["ready"]:
            details = list(result.get("invalid_details") or [])[:8]
            details += list(result.get("fingerprint_details") or [])[:8]
            details += [issue["message"] for issue in result.get("relation_issues") or []][:8]
            messagebox.showwarning(
                "本地检查未通过",
                self.status_var.get()
                + ("\n\n" + "\n".join(details) if details else "")
                + "\n\n可双击行修正，或点击「规范并预检」。",
            )
            return
        has_machine = bool(collect_machine_targets(self.items))
        if not self.relations and not has_machine:
            self.status_var.set("本地检查通过；没有关系或02/03工艺目标，无需连接 CAXA 预检")
            return
        try:
            settings = self._build_settings()
        except ui_logic.SettingsError as exc:
            messagebox.showwarning("检查上传包", str(exc))
            return
        self._note_identity(settings)
        if not self._save_settings():
            return
        self.set_busy(True)
        self.status_var.set("正在连接 CAXA 预检图号层级与03整机所属产品…")
        threading.Thread(
            target=self._precheck_worker,
            args=(snapshot, settings),
            daemon=True,
        ).start()

    def _precheck_worker(self, snapshot, settings):
        try:
            info = precheck_with_caxa(
                snapshot, ui_logic.account_from(settings), log=self.log
            )
            self.events.put(("precheck_done", (snapshot, info)))
        except Exception as exc:
            self.events.put(("task_error", "预检失败 %s: %s" % (type(exc).__name__, exc)))

    def start_manual_borrow(self):
        if self._blocked_by_busy():
            return
        if self._blocked_by_update():
            return
        self._ensure_batch_id()
        snapshot = ui_logic.snapshot_manifest(self.bundle)
        batch_codes = set(self._code_name_map())
        existing_only = [
            relation for relation in snapshot.get("relations") or []
            if drawing_bundle.normalize_code(relation.get("child_code"))
            not in batch_codes
            or relation.get("source") == "manual"
        ]
        if not self.manual_borrows and not existing_only:
            messagebox.showwarning("提示", "请先添加借用计划")
            return
        try:
            settings = self._build_settings()
        except ui_logic.SettingsError as exc:
            messagebox.showwarning("提示", str(exc))
            return
        self._note_identity(settings)
        if not self._save_settings():
            return
        self.set_busy(True)
        self.status_var.set("执行手动借用…")
        threading.Thread(
            target=self._manual_borrow_worker,
            args=(snapshot, settings),
            daemon=True,
        ).start()

    def _hydrate_batch_undoable_borrows(self):
        if self.bundle is None or not self.relations:
            return
        try:
            ip = str(self.ip_var.get() or "").strip()
            user = str(self.user_var.get() or "").strip()
            port = int(str(self.port_var.get() or "0").strip() or 0)
        except (TypeError, ValueError, tk.TclError):
            return
        if not ip or not user or port <= 0:
            return
        try:
            account = {"ip": ip, "port": port, "user": user, "password": ""}
            unlinked = batch_unlinked_borrows(
                self.bundle,
                account,
            )
            for parent_code, child_code in sorted(unlinked):
                cleaned = ui_logic.remove_unlinked_relation(
                    self.relations,
                    self.manual_borrows,
                    parent_code,
                    child_code,
                )
                self.relations = cleaned["relations"]
                self.manual_borrows = cleaned["manual_borrows"]
            if unlinked:
                self.bundle["relations"] = self.relations
                self.bundle["manual_borrows"] = self.manual_borrows
                self._sync_relation_item_fields()
            undoable = batch_undoable_borrows(
                self.bundle,
                account,
            )
            ui_logic.hydrate_batch_undoable_borrows(self.relations, undoable)
        except Exception:
            pass

    def undo_selected_batch_borrow(self, relation: dict | None = None):
        if self._blocked_by_busy():
            return
        if self._blocked_by_update():
            return
        if relation is None:
            selection = self.tree.selection()
            relation = self._tree_relations.get(selection[0]) if selection else None
        if not ui_logic.is_batch_undoable_borrow(relation):
            messagebox.showwarning(
                "不可撤回",
                "仅允许撤回本批新建且尚未发起审核流程的借用关系。",
            )
            return
        parent_code = drawing_bundle.normalize_code(relation.get("parent_code"))
        child_code = drawing_bundle.normalize_code(relation.get("child_code"))
        task_id = str(relation.get("batch_task_id") or "")
        try:
            settings = self._build_settings()
        except ui_logic.SettingsError as exc:
            messagebox.showwarning("撤回本批借用", str(exc))
            return
        answer = messagebox.askyesno(
            "撤回本批 CAXA 借用",
            "确认解除本批新建的借用关系？\n\n"
            "父级：%s\n"
            "子级：%s\n\n"
            "仅删除 CAXA 中本批新建的这一条借用链接，不会删除零件或图纸，"
            "也不会影响历史已有借用。"
            % (parent_code, child_code),
        )
        if not answer:
            return
        self._note_identity(settings)
        if not self._save_settings():
            return
        self._ensure_batch_id()
        snapshot = ui_logic.snapshot_manifest(self.bundle)
        self.set_busy(True)
        self.status_var.set("正在撤回本批借用：%s ← %s…" % (parent_code, child_code))
        threading.Thread(
            target=self._undo_borrow_worker,
            args=(snapshot, settings, parent_code, child_code, task_id),
            daemon=True,
        ).start()

    def _undo_borrow_worker(self, snapshot, settings, parent_code, child_code, task_id):
        try:
            result = undo_batch_borrow(
                snapshot,
                ui_logic.account_from(settings),
                parent_code,
                child_code,
                task_id=task_id,
                log=self.log,
            )
            self.events.put(("undo_borrow_done", (parent_code, child_code, result)))
        except PendingVerificationError as exc:
            self.events.put(
                ("undo_borrow_pending", (parent_code, child_code, str(exc)))
            )
        except Exception as exc:
            self.events.put(
                ("task_error", "撤回借用失败 %s: %s" % (type(exc).__name__, exc))
            )

    def _manual_borrow_worker(self, snapshot, settings):
        try:
            result = apply_manual_borrows(
                snapshot,
                ui_logic.account_from(settings),
                log=self.log,
            )
            self.events.put(("manual_done", (snapshot, result)))
        except Exception as exc:
            self.events.put(("task_error", "%s: %s" % (type(exc).__name__, exc)))

    def _save_settings(self) -> bool:
        try:
            password = self.password_var.get()
            self.cfg["caxa_server_ip"] = self.ip_var.get().strip()
            self.cfg["caxa_server_port"] = self.port_var.get().strip()
            self.cfg["caxa_user"] = self.user_var.get().strip()
            self.cfg["start_workflow_after_upload"] = bool(
                self.workflow_var.get()
            )
            self.cfg["workflow_performer"] = self.performer_var.get().strip()
            self.cfg["duplicate_policy"] = ui_logic.duplicate_policy_value(
                self.duplicate_var.get()
            )
            self.cfg["caxa_password_enc"] = config._protect(password)
            config.save(self.cfg)
            return True
        except Exception as exc:
            messagebox.showerror(
                "配置保存失败",
                "无法保存 CAXA 配置：%s" % exc,
            )
            return False

    def _workflow_options(self) -> dict:
        return {
            "template_id": int(self.cfg.get("workflow_template_id", 1)),
            "template_instance_id": int(
                self.cfg.get("workflow_template_instance_id", 31)
            ),
            "process_def_id": str(self.cfg.get("workflow_process_def_id", "2")),
            "activity_def_id": str(self.cfg.get("workflow_activity_def_id", "4")),
            "default_performer": str(self.cfg.get("workflow_performer") or ""),
        }

    def start_workflow_only(self):
        """Start the review workflow from persisted, confirmed upload results."""
        if self.busy:
            self.status_var.set("当前任务仍在进行，请等待完成")
            return
        if self._blocked_by_update():
            return
        if not self.bundle:
            messagebox.showwarning("提示", "请先打开包含已上传图纸的上传包")
            return
        selected = [
            item for item in self.items
            if bool(item.get("upload_sel", True))
            and drawing_bundle.normalize_code(item.get("code"))
        ]
        if not selected:
            messagebox.showwarning("提示", "请先勾选要发起流程的图纸")
            return
        try:
            settings = self._build_settings()
        except ui_logic.SettingsError as exc:
            messagebox.showwarning("提示", str(exc))
            return
        self._note_identity(settings)
        answer = messagebox.askyesno(
            "单独发起流程",
            "将为当前勾选的 %d 项图纸发起“审核打印”流程，审核人：%s。\n"
            "本操作只使用本机已确认成功的上传记录，不会重新上传 PDF；"
            "若图纸上传尚未确认，或 CAXA 中缺少当前计划关系，将停止发起。\n\n"
            "是否继续？" % (len(selected), settings["performer"]),
        )
        if not answer:
            return
        settings = dict(settings)
        settings["start_workflow"] = True
        if not self._save_settings():
            return
        options = self._workflow_options()
        options["workflow_only"] = True
        self._ensure_batch_id()
        snapshot = ui_logic.snapshot_manifest(self.bundle)
        self.set_busy(True)
        self.status_var.set("发起流程中…")
        threading.Thread(
            target=self._upload_worker,
            args=(snapshot, settings, options),
            daemon=True,
        ).start()

    def start_upload(self, force_new_task: bool = False):
        if self.busy:
            self.status_var.set("当前任务仍在进行，请等待完成")
            return
        if self._blocked_by_update():
            return
        if not self.bundle:
            messagebox.showwarning("提示", "请先打开上传包")
            return
        try:
            settings = self._build_settings()
        except ui_logic.SettingsError as exc:
            messagebox.showwarning("提示", str(exc))
            return
        self._note_identity(settings)
        self._commit_inline_edit()
        required_missing = sorted(
            code for code in self._series_product_required_codes
            if (
                any(item.get("upload_sel", True) for item in self._series_product_items(code))
                and not str((self._series_product_plan_item(code) or {}).get("series_product_name") or "").strip()
            )
        )
        if required_missing:
            self._select_machine_code(required_missing[0])
            self.tree.focus_set()
            messagebox.showwarning(
                "缺少系列产品名称",
                "以下03整机产品不存在，请双击清单中对应的系列产品行填写名称：\n"
                + "\n".join(required_missing[:20]),
            )
            return
        self._ensure_batch_id()
        snapshot = ui_logic.snapshot_manifest(self.bundle)
        if force_new_task:
            snapshot["force_new_task"] = True
        preview = preview_bundle(snapshot)
        if not preview["ready"]:
            details = list(preview.get("invalid_details") or [])[:8]
            details += list(preview.get("fingerprint_details") or [])[:8]
            details += [issue["message"] for issue in preview.get("relation_issues") or []][:8]
            messagebox.showerror(
                "检查未通过",
                "上传包内没有选中的图纸，或存在缺失 PDF/字段/内容校验异常。\n"
                + ("\n".join(details) if details else "")
                + "\n可点击「规范并预检」或双击行修正。",
            )
            return
        if settings["start_workflow"]:
            answer = messagebox.askyesno(
                "确认发起流程",
                "图纸上传完成后将立即发起“审核打印”流程，审核人：%s。\n"
                "本批任一项上传失败、关系未成功或结果待核实时不会发起流程。是否继续？"
                % settings["performer"],
            )
            if not answer:
                return

        if not self._save_settings():
            return
        options = self._workflow_options()
        self.set_busy(True)
        self.status_var.set("上传中…")
        threading.Thread(
            target=self._upload_worker,
            args=(snapshot, settings, options),
            daemon=True,
        ).start()

    def _upload_worker(self, snapshot, settings, options):
        """Worker thread: reads only the frozen snapshot, never Tk variables."""
        try:
            result = upload_bundle(
                snapshot,
                ui_logic.account_from(settings),
                on_duplicate=settings["duplicate_policy"],
                borrow_missing=True,
                start_workflow=settings["start_workflow"],
                workflow_only=bool(options.get("workflow_only")),
                workflow_template_id=options["template_id"],
                workflow_template_instance_id=options["template_instance_id"],
                workflow_process_def_id=options["process_def_id"],
                workflow_activity_def_id=options["activity_def_id"],
                performer_name=(
                    settings["performer"] or options.get("default_performer") or ""
                ),
                log=self.log,
                progress=lambda done, total, text: self.events.put(
                    ("status", "%s (%d/%d)" % (text, done, total))
                ),
                force_new_task=bool(snapshot.get("force_new_task")),
                auto_confirm=ui_logic.should_auto_confirm(
                    settings["duplicate_policy"]
                ),
                bundle_path=(
                    str(self.manifest_path.parent) if self.manifest_path else ""
                ),
            )
            self.events.put((
                "upload_done", (snapshot, result, settings, bool(options.get("workflow_only")))
            ))
        except Exception as exc:
            self.events.put(("task_error", "%s: %s" % (type(exc).__name__, exc)))

    def _recovery_worker(
        self, selected, settings, items_by_code, workflow_overrides=None,
        active_digest=None,
    ):
        """Verify selected pending operations without blocking the Tk loop."""
        journal = None
        verifier = None
        verifier_key = None
        successes = []
        failures = []
        workflow_overrides = workflow_overrides or {}

        def ensure_verifier(task):
            nonlocal verifier, verifier_key
            key = (
                str(task.get("server") or ""),
                int(task.get("port") or settings["port"]),
                str(task.get("login_user") or ""),
            )
            if key[0] and key[0] != settings["ip"]:
                raise RecoveryEvidenceError(
                    "待核实任务属于服务器 %s，请先切换到该服务器" % key[0]
                )
            if key[1] and key[1] != int(settings["port"]):
                raise RecoveryEvidenceError(
                    "待核实任务属于端口 %s，请先切换端口" % key[1]
                )
            if key[2] and key[2] != settings["user"]:
                raise RecoveryEvidenceError(
                    "待核实任务属于账号 %s，请先切换到该账号" % key[2]
                )
            if verifier is not None and verifier_key != key:
                verifier.close()
                verifier = None
            if verifier is None:
                self.events.put(
                    ("status", "正在连接 CAXA 回读待核实证据…")
                )
                verifier = RecoveryVerifier.connect(
                    ui_logic.account_from(settings),
                    journal,
                    log=self.log,
                )
                verifier_key = key
            return verifier

        try:
            journal = journal_module.TaskJournal()
            for task, row in selected:
                label = "%s %s" % (
                    ui_logic.recovery_kind_label(row.get("kind")),
                    ui_logic.recovery_operation_subject(row),
                )
                try:
                    active = ensure_verifier(task)
                    self.events.put(("status", "正在回读：%s" % label))
                    kind = str(row.get("kind") or "")
                    summary_row = dict(row)
                    if kind == "upload":
                        code = drawing_bundle.normalize_code(
                            row.get("item_code") or row.get("key")
                        )
                        current_item = (
                            items_by_code.get(code)
                            if active_digest and task.get("digest") == active_digest
                            else None
                        )
                        evidence = active.verify_upload(row, current_item)
                    elif kind == "relation":
                        evidence = active.verify_relation(row)
                    elif kind == "workflow":
                        process_id = str(
                            workflow_overrides.get(
                                (task["task_id"], row["key"]),
                                row.get("remote_id") or "",
                            )
                        ).strip()
                        if not process_id:
                            raise RecoveryEvidenceError(
                                "缺少流程实例 ID；请在 CAXA 中查看后重新打开"
                                "待核实窗口处理"
                            )
                        summary_row["remote_id"] = process_id
                        evidence = active.verify_workflow(row, process_id)
                    else:
                        raise RecoveryEvidenceError(
                            "不支持自动核实该操作类型"
                        )
                    summary = recovery_evidence_summary(
                        summary_row, evidence
                    )
                    journal.resolve_operation(
                        task["task_id"],
                        row["kind"],
                        row["key"],
                        result="success",
                        note="UI 自动回读核实成功：" + summary,
                        **evidence,
                    )
                    successes.append("%s：%s" % (label, summary))
                    self.log("已记录人工核实成功：%s" % label)
                except (RecoveryEvidenceError, ValueError) as exc:
                    failures.append("%s：%s" % (label, exc))
                except Exception as exc:
                    failures.append(
                        "%s：%s: %s"
                        % (label, type(exc).__name__, exc)
                    )
            self.events.put(("recovery_done", (successes, failures)))
        except Exception as exc:
            self.events.put(
                (
                    "recovery_error",
                    "%s: %s" % (type(exc).__name__, exc),
                )
            )
        finally:
            if verifier is not None:
                try:
                    verifier.close()
                except Exception:
                    pass
            if journal is not None:
                journal.close()

    def recover_pending(self):
        """Explicit, audited recovery of operations with unknown outcome.

        Confirmed successes are kept; only the addressed operation changes.
        Equivalent to app/upload_recover.py, but usable from the UI.
        """
        if self._blocked_by_busy():
            return
        journal = None
        try:
            journal = journal_module.TaskJournal()
        except Exception as exc:
            messagebox.showerror("待核实结果", "无法打开本机任务日志：%s" % exc)
            return

        try:
            tasks = [
                (task, journal.pending_operations(task["task_id"]))
                for task in journal.list_tasks_with_pending_operations()
            ]
            pending_tasks = [(task, rows) for task, rows in tasks if rows]
            if not pending_tasks:
                messagebox.showinfo("待核实结果", "没有待核实的操作。")
                return
            action, selected = choose_pending_recovery_action(
                self, pending_tasks
            )
            if action == "cancel":
                return
            if action in ("no_write", "no_write_retry"):
                active_digest = None
                if self.bundle is not None:
                    try:
                        active_digest = content_digest(self.bundle, self._build_settings())
                    except ui_logic.SettingsError:
                        pass
                all_in_current_batch = bool(active_digest and selected) and all(
                    task.get("digest") == active_digest for task, _row in selected
                )
                for task, row in selected:
                    journal.resolve_operation(
                        task["task_id"],
                        row["kind"],
                        row["key"],
                        result="no_write",
                        note="UI 人工确认未写入",
                    )
                    if active_digest and task.get("digest") == active_digest:
                        ui_logic.mark_no_write_in_plan(
                            self.items, self.relations, row
                        )
                    self.log(
                        "已记录人工确认未写入：%s %s"
                        % (
                            ui_logic.recovery_kind_label(row.get("kind")),
                            ui_logic.recovery_operation_subject(row),
                        )
                    )
                if self.bundle is not None:
                    self.bundle["items"] = self.items
                    self.bundle["relations"] = self.relations
                self.refresh_tree()
                if action == "no_write_retry" and all_in_current_batch:
                    self.status_var.set(
                        "已确认 %d 项未写入，正在回到主界面重新上传…"
                        % len(selected)
                    )
                    self.after(0, self.start_upload)
                else:
                    guidance = (
                        "现在可点击“开始上传”重试。" if all_in_current_batch
                        else "请打开对应上传批次并使用原 CAXA 账号，再点击“开始上传”。"
                    )
                    messagebox.showinfo(
                        "已确认未写入",
                        "已解除 %d 项待核实状态。%s" % (len(selected), guidance),
                    )
                    self.status_var.set("待核实已解除")
                return

            workflow_overrides = {}
            for task, row in selected:
                if (
                    str(row.get("kind") or "") == "workflow"
                    and not str(row.get("remote_id") or "").strip()
                ):
                    process_id = (
                        simpledialog.askstring(
                            "流程实例 ID",
                            "请输入 CAXA 流程列表或属性中可见的流程实例 ID：",
                            parent=self,
                        )
                        or ""
                    ).strip()
                    if process_id:
                        workflow_overrides[(task["task_id"], row["key"])] = (
                            process_id
                        )
            settings = self._build_settings()
            items_by_code = {
                drawing_bundle.normalize_code(item.get("code")): dict(item)
                for item in self.items
                if drawing_bundle.normalize_code(item.get("code"))
            }
            journal.close()
            journal = None
            self.set_busy(True)
            self.status_var.set("正在后台回读 CAXA 待核实证据…")
            threading.Thread(
                target=self._recovery_worker,
                args=(
                    selected,
                    settings,
                    items_by_code,
                    workflow_overrides,
                    content_digest(self.bundle, settings) if self.bundle else None,
                ),
                daemon=True,
            ).start()
        except Exception as exc:
            messagebox.showerror("待核实结果", "%s: %s" % (type(exc).__name__, exc))
        finally:
            if journal is not None:
                journal.close()

    def clear_log(self):
        self.log_text.configure(state="normal")
        self.log_text.delete("1.0", "end")
        self.log_text.configure(state="disabled")


def main():
    if "--apply-update" in sys.argv:
        raise SystemExit(update_checker.run_update_mode(sys.argv))
    app = UploadApp()
    paths = [path for path in sys.argv[1:] if os.path.isfile(path)]
    if paths:
        app.after(100, lambda: app.add_pdfs(paths))
    app.mainloop()


if __name__ == "__main__":
    main()
