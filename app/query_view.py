"""Independent read-only drawing and assembly query tab."""

from __future__ import annotations

import os
import queue
import threading
import tkinter as tk
import traceback
from tkinter import filedialog, messagebox, ttk

import clipboard_files
import config
import query_logic
from query_service import (
    CaxaQueryService,
    QueryServiceError,
    fixture_root,
    fixture_settings,
)


def _bind_zebra_and_sort(
    tree: ttk.Treeview,
    headings: dict[str, tuple[str, int]],
    *,
    numeric_columns: set[str] | None = None,
    value_key=None,
):
    """Enable clickable column-header sorting while preserving zebra tags."""
    numeric_cols = set(numeric_columns or ())
    state = {"col": None, "reverse": False}

    def _sort_key(iid: str, column: str):
        if value_key is not None:
            custom = value_key(iid, column)
            if custom is not None:
                return custom
        raw = tree.set(iid, column)
        if column in numeric_cols:
            digits = "".join(ch for ch in str(raw) if ch.isdigit())
            return (0, int(digits)) if digits else (1, 0)
        return str(raw or "").casefold()

    def _sort_by(column: str):
        children = list(tree.get_children(""))
        if not children:
            return
        if state["col"] == column:
            state["reverse"] = not state["reverse"]
        else:
            state["col"] = column
            state["reverse"] = False
        children.sort(
            key=lambda iid: _sort_key(iid, column),
            reverse=state["reverse"],
        )
        for index, iid in enumerate(children):
            tree.move(iid, "", index)
            tags = [
                tag for tag in tree.item(iid, "tags") if tag not in ("odd", "even")
            ]
            tags.append("even" if index % 2 else "odd")
            tree.item(iid, tags=tuple(tags))
        arrow = " ▼" if state["reverse"] else " ▲"
        for col, (title, _width) in headings.items():
            label = title + (arrow if col == column else "")
            tree.heading(col, text=label)

    for column, (title, _width) in headings.items():
        tree.heading(column, text=title, command=lambda c=column: _sort_by(c))


def choose_part_search_result(parent, query_text, matches):
    dialog = tk.Toplevel(parent)
    dialog.title("选择查询结果（%d 项）" % len(matches))
    dialog.transient(parent.winfo_toplevel())
    dialog.grab_set()
    dialog.resizable(True, True)
    dialog.geometry("640x440")
    dialog.minsize(480, 320)
    try:
        dialog.attributes("-topmost", True)
    except tk.TclError:
        pass

    frame = ttk.Frame(dialog, padding=12, style="Panel.TFrame")
    frame.pack(fill="both", expand=True)
    frame.columnconfigure(0, weight=1)
    frame.rowconfigure(2, weight=1)

    ttk.Label(
        frame,
        text="查询“%s”匹配到多个零件，请选择要查看的原件：" % query_text,
        style="QuerySection.TLabel",
    ).grid(row=0, column=0, columnspan=2, sticky="w", pady=(0, 6))

    filter_bar = ttk.Frame(frame, style="Panel.TFrame")
    filter_bar.grid(row=1, column=0, columnspan=2, sticky="ew", pady=(0, 8))
    filter_bar.columnconfigure(1, weight=1)
    ttk.Label(filter_bar, text="快速筛选", style="Panel.TLabel").grid(
        row=0, column=0, sticky="w", padx=(0, 6)
    )
    filter_var = tk.StringVar()
    filter_entry = ttk.Entry(filter_bar, textvariable=filter_var)
    filter_entry.grid(row=0, column=1, sticky="ew")
    count_var = tk.StringVar()
    ttk.Label(filter_bar, textvariable=count_var, style="Source.TLabel").grid(
        row=0, column=2, sticky="e", padx=(8, 0)
    )

    tree = ttk.Treeview(
        frame,
        columns=("index", "name", "identity"),
        show="headings",
        selectmode="browse",
        style="Drawings.Treeview",
        height=min(18, max(8, len(matches))),
    )
    headings = {
        "index": ("序号", 54),
        "name": ("名称", 250),
        "identity": ("代号", 250),
    }
    for column, (title, width) in headings.items():
        tree.heading(column, text=title)
        tree.column(
            column,
            width=width,
            minwidth=48,
            stretch=(column != "index"),
            anchor="center" if column == "index" else "w",
        )
    tree.tag_configure("odd", background="#ffffff")
    tree.tag_configure("even", background="#f7fafd")

    _bind_zebra_and_sort(
        tree,
        headings,
        numeric_columns={"index"},
    )

    y_scroll = ttk.Scrollbar(frame, orient="vertical", command=tree.yview)
    tree.configure(yscrollcommand=y_scroll.set)
    tree.grid(row=2, column=0, sticky="nsew")
    y_scroll.grid(row=2, column=1, sticky="ns")

    def populate(*_args):
        needle = filter_var.get().strip().casefold()
        for child in tree.get_children():
            tree.delete(child)
        shown = 0
        for index, match in enumerate(matches, 1):
            name = str(match.get("name") or "")
            identity = str(match.get("identity") or "")
            if needle and needle not in name.casefold() and needle not in identity.casefold():
                continue
            tag = "even" if shown % 2 else "odd"
            tree.insert(
                "",
                "end",
                iid=str(index),
                values=(index, name, identity),
                tags=(tag,),
            )
            shown += 1
        count_var.set("显示 %d / 共 %d 项" % (shown, len(matches)))
        children = tree.get_children()
        if children:
            tree.selection_set(children[0])
            tree.focus(children[0])

    populate()
    filter_var.trace_add("write", populate)

    result = {"identity": ""}
    button_row = ttk.Frame(frame, style="Panel.TFrame")
    button_row.grid(row=3, column=0, columnspan=2, sticky="e", pady=(10, 0))

    def choose(_event=None):
        if (
            _event is not None
            and getattr(_event, "widget", None) is tree
            and not getattr(_event, "keysym", "")
            and tree.identify_region(_event.x, _event.y) != "cell"
        ):
            return None
        selection = tree.selection()
        if not selection:
            return "break"
        index = int(selection[0]) - 1
        result["identity"] = matches[index]["identity"]
        dialog.destroy()
        return "break"

    ttk.Button(
        button_row,
        text="确定",
        command=choose,
        style="Upload.TButton",
    ).pack(side="left", padx=(0, 6))
    ttk.Button(
        button_row,
        text="取消",
        command=dialog.destroy,
        style="Toolbar.TButton",
    ).pack(side="left")
    tree.bind("<Double-1>", choose)
    tree.bind("<Return>", choose)
    filter_entry.bind("<Return>", choose)
    dialog.bind("<Escape>", lambda _e: dialog.destroy())
    dialog.protocol("WM_DELETE_WINDOW", dialog.destroy)
    dialog.update_idletasks()
    try:
        parent.upload_app._center_dialog_on_parent(dialog)
    except (AttributeError, tk.TclError):
        pass
    try:
        dialog.lift()
        filter_entry.focus_set()
    except tk.TclError:
        pass
    parent.wait_window(dialog)
    return result["identity"]


class DrawingQueryView(ttk.Frame):
    def __init__(self, master, upload_app, *, service_factory=CaxaQueryService):
        super().__init__(master, padding=10, style="Workspace.TFrame")
        self.upload_app = upload_app
        self._service_factory = service_factory
        self._service = None
        self._events = queue.Queue()
        self._after_id = None
        self._preview_request = 0
        self._lower_request = 0
        self._query_request = 0
        self._doc_generation = 0
        self._navigation = None
        self._root_navigation = None
        self._nav_cache = {}
        self._nav_nodes = {}
        self._nav_request = 0
        self._documents = []
        self._document_by_tree = {}
        self._document_iids = {}
        self._current_document = None
        self._photo = None
        self._preview_source_path = ""
        self._preview_pdf_path = ""
        self._preview_page_index = 0
        self._preview_page_count = 1
        self._preview_rotation = 0
        self._preview_label_suffix = ""
        self._preview_pil_image = None
        self._preview_document_obj = None
        self._preview_zoom_mode = "fit"
        self._preview_scale = 1.0
        self._preview_canvas = None
        self._preview_zoom_var = None
        self._preview_page_var = None
        self._preview_rot_var = None
        self._preview_page_prev_btn = None
        self._preview_page_next_btn = None
        self._preview_resize_after_id = None
        self._doc_trees = {}
        self._doc_action_buttons = []
        self._part_props_button = None
        self.export_button = None
        self._lower_mode_buttons = {}
        self._active_lower_mode = "preview"
        self._query_busy = False
        self._lower_busy = False
        self._closed = False
        self._config = config.load()
        self._fixture_root = fixture_root()
        self._fixture_mode = self._fixture_root is not None
        self._pane_initialized = False
        self._preconnect_started_key = None
        self._recent_queries = []
        self._history = []
        self._history_index = -1
        self._build_ui()

    def _build_ui(self):
        style = ttk.Style(self)
        style.configure(
            "QuerySection.TLabel",
            background="#ffffff",
            foreground="#142c49",
            font=("Segoe UI", 10, "bold"),
        )
        style.configure(
            "QueryBadge.TLabel",
            background="#e6f2f8",
            foreground="#00668a",
            padding=(8, 3),
            font=("Segoe UI", 9, "bold"),
        )
        style.configure(
            "QueryFixtureBadge.TLabel",
            background="#e6f4ea",
            foreground="#1d6f42",
            padding=(8, 3),
            font=("Segoe UI", 9, "bold"),
        )
        style.configure(
            "QueryWarnBadge.TLabel",
            background="#fef3c7",
            foreground="#92400e",
            padding=(8, 3),
            font=("Segoe UI", 9, "bold"),
        )
        style.configure(
            "QueryMini.TButton",
            padding=(8, 3),
            foreground="#182d44",
            background="#f2f6fa",
            bordercolor="#c5d2df",
            lightcolor="#f2f6fa",
            darkcolor="#f2f6fa",
        )
        style.map(
            "QueryMini.TButton",
            background=[
                ("disabled", "#f4f6f9"),
                ("pressed", "#d7e6f1"),
                ("active", "#e3eef6"),
            ],
            foreground=[("disabled", "#95a5b5")],
        )
        style.configure(
            "QueryMiniActive.TButton",
            padding=(8, 3),
            foreground="#005775",
            background="#d8edf7",
            bordercolor="#7fb8d4",
            lightcolor="#d8edf7",
            darkcolor="#d8edf7",
            font=("Segoe UI", 9, "bold"),
        )
        style.map(
            "QueryMiniActive.TButton",
            background=[("disabled", "#edf0f4"), ("active", "#c9e5f3")],
            foreground=[("disabled", "#95a5b5")],
        )

        self.columnconfigure(0, weight=1)
        self.rowconfigure(2, weight=1)

        # --- Top search & connection toolbar ---
        query_bar = ttk.Frame(self, style="Panel.TFrame", padding=(10, 8))
        query_bar.grid(row=0, column=0, sticky="ew", pady=(0, 7))
        query_bar.columnconfigure(2, weight=1)

        nav_hist_frame = ttk.Frame(query_bar, style="Panel.TFrame")
        nav_hist_frame.grid(row=0, column=0, sticky="w", padx=(0, 8))
        self.back_button = ttk.Button(
            nav_hist_frame,
            text="←",
            width=3,
            command=self._history_back,
            style="QueryMini.TButton",
            state="disabled",
        )
        self.back_button.pack(side="left", padx=(0, 3))
        self.forward_button = ttk.Button(
            nav_hist_frame,
            text="→",
            width=3,
            command=self._history_forward,
            style="QueryMini.TButton",
            state="disabled",
        )
        self.forward_button.pack(side="left")

        ttk.Label(
            query_bar, text="图号 / 名称", style="QuerySection.TLabel"
        ).grid(row=0, column=1, sticky="w", padx=(0, 8))

        self.identity_var = tk.StringVar()
        self.identity_entry = ttk.Combobox(
            query_bar,
            textvariable=self.identity_var,
            values=(),
        )
        self.identity_entry.grid(row=0, column=2, sticky="ew")
        self.identity_entry.bind("<Return>", lambda _event: self.search())
        self.identity_entry.bind(
            "<<ComboboxSelected>>", lambda _event: self.search()
        )

        self.clear_button = ttk.Button(
            query_bar,
            text="×",
            width=3,
            command=self._clear_search_input,
            style="QueryMini.TButton",
        )
        self.clear_button.grid(row=0, column=3, padx=(4, 0))

        self.search_button = ttk.Button(
            query_bar,
            text="查询",
            command=self.search,
            style="Upload.TButton",
        )
        self.search_button.grid(row=0, column=4, padx=(8, 0))

        self.mode_badge_var = tk.StringVar()
        self.mode_badge = ttk.Label(
            query_bar,
            textvariable=self.mode_badge_var,
            style="QueryBadge.TLabel",
        )
        self.mode_badge.grid(row=0, column=5, padx=(10, 0))

        self.reuse_var = tk.BooleanVar(
            value=bool(self._config.get("query_reuse_upload_config", True))
        )
        self.reuse_check = ttk.Checkbutton(
            query_bar,
            text="复用上传页配置",
            variable=self.reuse_var,
            command=self._refresh_config_mode,
            style="Panel.TCheckbutton",
        )
        self.reuse_check.grid(row=0, column=6, padx=(8, 0))

        self.settings_button = ttk.Button(
            query_bar,
            text="连接配置",
            command=self._toggle_settings,
            style="Toolbar.TButton",
        )
        self.settings_button.grid(row=0, column=7, padx=(8, 0))

        # --- Collapsible connection config strip ---
        self.config_frame = ttk.Frame(
            self, padding=(10, 7), style="Panel.TFrame"
        )
        self.config_frame.grid(row=1, column=0, sticky="ew", pady=(0, 7))
        self.config_frame.columnconfigure(0, weight=2)
        self.config_frame.columnconfigure(1, weight=0, minsize=90)
        self.config_frame.columnconfigure(2, weight=1)
        self.config_frame.columnconfigure(3, weight=1)
        self.config_frame.columnconfigure(4, weight=0)

        self.reuse_summary_var = tk.StringVar()
        self.reuse_summary = ttk.Label(
            self.config_frame,
            textvariable=self.reuse_summary_var,
            style="Panel.TLabel",
        )
        self.reuse_summary.grid(row=0, column=0, columnspan=5, sticky="w")

        self.query_ip_var = tk.StringVar(
            value=str(self._config.get("query_caxa_server_ip") or "")
        )
        self.query_port_var = tk.StringVar(
            value=str(self._config.get("query_caxa_server_port") or "8900")
        )
        self.query_user_var = tk.StringVar(
            value=str(self._config.get("query_caxa_user") or "")
        )
        self.query_password_var = tk.StringVar(
            value=config.get_password(
                {
                    "caxa_password_enc": self._config.get(
                        "query_caxa_password_enc", ""
                    )
                }
            )
        )
        independent_widgets = [
            self._config_field(
                self.config_frame, 0, "独立服务器", self.query_ip_var
            ),
            self._config_field(
                self.config_frame, 1, "端口", self.query_port_var
            ),
            self._config_field(
                self.config_frame, 2, "用户名", self.query_user_var
            ),
            self._config_field(
                self.config_frame,
                3,
                "密码",
                self.query_password_var,
                show="*",
            ),
        ]
        self.save_query_config_button = ttk.Button(
            self.config_frame,
            text="保存独立查询配置",
            command=self._save_independent_config,
            style="Toolbar.TButton",
        )
        self.save_query_config_button.grid(row=0, column=4, sticky="se")
        self._independent_widgets = independent_widgets + [
            self.save_query_config_button
        ]

        # --- Main split workspace ---
        self.main_pane = ttk.Panedwindow(self, orient="horizontal")
        self.main_pane.grid(row=2, column=0, sticky="nsew")

        # Left panel: finite assembly context tree
        left = ttk.Frame(
            self.main_pane,
            padding=(8, 8, 6, 8),
            style="Panel.TFrame",
        )
        left.columnconfigure(0, weight=1)
        left.columnconfigure(1, weight=0)
        left.rowconfigure(1, weight=1)
        self.nav_title_var = tk.StringVar(value="装配关系（仅直接层级）")
        nav_header = ttk.Frame(left, style="Panel.TFrame")
        nav_header.grid(row=0, column=0, columnspan=2, sticky="ew", pady=(0, 6))
        nav_header.columnconfigure(0, weight=1)
        ttk.Label(
            nav_header,
            textvariable=self.nav_title_var,
            style="QuerySection.TLabel",
        ).grid(row=0, column=0, sticky="w")
        self.export_button = ttk.Button(
            nav_header,
            text="打包导出…",
            command=self._open_export_dialog_for_current,
            style="QueryMini.TButton",
            state="disabled",
        )
        self.export_button.grid(row=0, column=1, sticky="e", padx=(6, 0))

        self.nav_tree = ttk.Treeview(
            left,
            columns=("kind",),
            show="tree headings",
            selectmode="browse",
            style="Drawings.Treeview",
        )
        self.nav_tree.heading("#0", text="ProductFolder / Product / Part")
        self.nav_tree.heading("kind", text="类型")
        self.nav_tree.column("#0", width=330, minwidth=220)
        self.nav_tree.column(
            "kind", width=84, minwidth=64, stretch=False, anchor="center"
        )
        nav_y = ttk.Scrollbar(
            left, orient="vertical", command=self.nav_tree.yview
        )
        nav_x = ttk.Scrollbar(
            left, orient="horizontal", command=self.nav_tree.xview
        )
        self.nav_tree.configure(
            yscrollcommand=nav_y.set, xscrollcommand=nav_x.set
        )
        self.nav_tree.grid(row=1, column=0, sticky="nsew")
        nav_y.grid(row=1, column=1, sticky="ns")
        nav_x.grid(row=2, column=0, sticky="ew")

        self.nav_tree.tag_configure("folder", foreground="#53697d")
        self.nav_tree.tag_configure(
            "product", foreground="#125c78", font=("Segoe UI", 9, "bold")
        )
        self.nav_tree.tag_configure(
            "part",
            foreground="#005775",
            background="#eaf5fa",
            font=("Segoe UI", 9, "bold"),
        )
        self.nav_tree.tag_configure("parent", foreground="#4d6072")
        self.nav_tree.tag_configure("child_own", foreground="#1d6f42")
        self.nav_tree.tag_configure("child_borrow", foreground="#9a5b13")
        self.nav_tree.bind("<<TreeviewSelect>>", self._on_navigation_select)
        self.nav_tree.bind("<Double-1>", self._on_navigation_double_click)
        self.nav_tree.bind("<Button-3>", self._show_nav_menu)

        self.nav_menu = tk.Menu(self, tearoff=False)
        self.nav_menu.add_command(
            label="以此零件重新查询",
            command=self._requery_selected_nav_part,
        )
        self.nav_menu.add_command(
            label="打包导出图纸…",
            command=self._open_export_dialog_for_nav,
        )
        self.nav_menu.add_separator()
        self.nav_menu.add_command(
            label="复制图号",
            command=lambda: self._copy_nav_text("code"),
        )
        self.nav_menu.add_command(
            label="复制图号和名称",
            command=lambda: self._copy_nav_text("label"),
        )
        self.nav_menu.add_command(
            label="复制目录路径",
            command=lambda: self._copy_nav_text("folder"),
        )

        self.main_pane.add(left, weight=1)

        # Right pane: top document tabs, bottom preview/details
        right = ttk.Panedwindow(self.main_pane, orient="vertical")
        self.right_vertical_pane = right

        document_frame = ttk.Frame(
            right, padding=(8, 8, 8, 6), style="Panel.TFrame"
        )
        document_frame.columnconfigure(0, weight=1)
        document_frame.rowconfigure(0, weight=1)
        self.document_notebook = ttk.Notebook(document_frame)
        self.document_notebook.grid(row=0, column=0, sticky="nsew")

        headings = {
            "index": ("序号", 44),
            "name": ("名称", 220),
            "file_state": ("文件状态", 70),
            "file_type": ("文件类型", 66),
            "file_size": ("文件大小", 78),
            "redline": ("红线批注", 70),
            "creation_date": ("创建时间", 128),
            "creator": ("创建人", 72),
        }
        for category, label in query_logic.DOCUMENT_TABS:
            frame = ttk.Frame(self.document_notebook, style="Panel.TFrame")
            frame.columnconfigure(0, weight=1)
            frame.rowconfigure(0, weight=1)
            tree = ttk.Treeview(
                frame,
                columns=query_logic.DOCUMENT_COLUMNS,
                show="headings",
                selectmode="browse",
                style="Drawings.Treeview",
            )
            for column in query_logic.DOCUMENT_COLUMNS:
                title, width = headings[column]
                tree.heading(column, text=title)
                anchor = "w"
                if column in ("index", "file_state", "file_type"):
                    anchor = "center"
                elif column == "file_size":
                    anchor = "e"
                tree.column(
                    column,
                    width=width,
                    minwidth=min(width, 48),
                    stretch=(column == "name"),
                    anchor=anchor,
                )
            tree.tag_configure("odd", background="#ffffff")
            tree.tag_configure("even", background="#f7fafd")
            tree.tag_configure("state_released", foreground="#1d6f42")
            tree.tag_configure("state_design", foreground="#0b5ea8")
            tree.tag_configure("state_review", foreground="#9a5b13")

            _bind_zebra_and_sort(
                tree,
                headings,
                numeric_columns={"index"},
                value_key=lambda iid, col, cat=category: self._doc_sort_key(
                    cat, iid, col
                ),
            )

            y_scroll = ttk.Scrollbar(
                frame, orient="vertical", command=tree.yview
            )
            x_scroll = ttk.Scrollbar(
                frame, orient="horizontal", command=tree.xview
            )
            tree.configure(
                yscrollcommand=y_scroll.set,
                xscrollcommand=x_scroll.set,
            )
            tree.grid(row=0, column=0, sticky="nsew")
            y_scroll.grid(row=0, column=1, sticky="ns")
            x_scroll.grid(row=1, column=0, sticky="ew")
            tree.bind("<<TreeviewSelect>>", self._on_document_select)
            tree.bind("<Double-1>", self._on_document_double_click)
            tree.bind("<Button-3>", self._show_document_menu)
            tree.bind("<Control-c>", self._copy_selected_document)
            tree.bind("<Control-C>", self._copy_selected_document)
            self.document_notebook.add(frame, text=label)
            self._doc_trees[category] = tree

        self.document_menu = tk.Menu(self, tearoff=False)
        self.document_menu.add_command(
            label="查看", command=lambda: self._document_action("view")
        )
        self.document_menu.add_command(
            label="工作版本", command=lambda: self._document_action("versions")
        )
        self.document_menu.add_command(
            label="流程", command=lambda: self._document_action("workflows")
        )
        self.document_menu.add_separator()
        self.document_menu.add_command(
            label="复制图纸",
            command=self._copy_selected_document,
        )
        right.add(document_frame, weight=1)

        # Lower right panel: quick action bar + preview/tables
        lower = ttk.Frame(
            right,
            padding=(8, 8, 8, 8),
            style="Panel.TFrame",
        )
        lower.columnconfigure(0, weight=1)
        lower.rowconfigure(1, weight=1)

        lower_header = ttk.Frame(lower, style="Panel.TFrame")
        lower_header.grid(row=0, column=0, sticky="ew", pady=(0, 6))
        lower_header.columnconfigure(0, weight=1)
        self.lower_title_var = tk.StringVar(value="预览")
        ttk.Label(
            lower_header,
            textvariable=self.lower_title_var,
            style="QuerySection.TLabel",
        ).grid(row=0, column=0, sticky="w")

        quick_bar = ttk.Frame(lower_header, style="Panel.TFrame")
        quick_bar.grid(row=0, column=1, sticky="e")

        self._part_props_button = ttk.Button(
            quick_bar,
            text="零件属性",
            command=self._show_selected_part_properties_action,
            style="QueryMini.TButton",
            state="disabled",
        )
        self._part_props_button.pack(side="left", padx=(0, 4))
        self._lower_mode_buttons["props"] = self._part_props_button

        for mode_key, text, command in (
            ("preview", "预览", self._preview_current_document),
            ("versions", "工作版本", lambda: self._document_action("versions")),
            ("workflows", "流程", lambda: self._document_action("workflows")),
            ("view", "外部查看", lambda: self._document_action("view")),
            ("copy", "复制图纸", self._copy_selected_document),
        ):
            btn = ttk.Button(
                quick_bar,
                text=text,
                command=command,
                style="QueryMini.TButton",
                state="disabled",
            )
            btn.pack(side="left", padx=(0, 4 if mode_key != "copy" else 0))
            self._doc_action_buttons.append(btn)
            if mode_key in ("preview", "versions", "workflows"):
                self._lower_mode_buttons[mode_key] = btn

        self.lower_content = ttk.Frame(lower, style="Panel.TFrame")
        self.lower_content.grid(row=1, column=0, sticky="nsew")
        self.lower_content.columnconfigure(0, weight=1)
        self.lower_content.rowconfigure(0, weight=1)
        right.add(lower, weight=2)
        self.main_pane.add(right, weight=3)

        # --- Footer status bar with activity progressbar ---
        self.status_var = tk.StringVar(
            value=(
                "离线夹具模式：只读取 %s。" % self._fixture_root
                if self._fixture_mode
                else "只读查询：不会上传、创建或修改 CAXA 对象。"
            )
        )
        footer = ttk.Frame(self, padding=(10, 6), style="Panel.TFrame")
        footer.grid(row=3, column=0, sticky="ew", pady=(7, 0))
        footer.columnconfigure(0, weight=1)
        ttk.Label(
            footer,
            textvariable=self.status_var,
            anchor="w",
            style="Panel.TLabel",
        ).grid(row=0, column=0, sticky="ew")
        self.progress_bar = ttk.Progressbar(
            footer,
            mode="indeterminate",
            length=130,
            style="Horizontal.TProgressbar",
        )
        self.progress_bar.grid(row=0, column=1, sticky="e", padx=(10, 0))
        self.progress_bar.grid_remove()

        self._refresh_config_mode(initial=True)
        self._show_placeholder(
            "请输入图号、图号前缀、名称片段，或直接粘贴 PDF 文件名后按回车或点击“查询”。"
        )
        self.main_pane.bind("<Configure>", self._on_pane_configured)
        self.after_idle(self._set_initial_pane_split)

    def _on_pane_configured(self, _event=None):
        if not self._pane_initialized:
            self._set_initial_pane_split()

    def _set_initial_pane_split(self):
        if self._pane_initialized:
            return
        try:
            total_w = self.main_pane.winfo_width()
            total_h = self.right_vertical_pane.winfo_height()
            if total_w < 300 or total_h < 240:
                return
            left_target = max(310, min(430, int(total_w * 0.30)))
            self.main_pane.sashpos(0, left_target)
            lower_minimum = 280
            right_target = max(
                150,
                min(total_h - lower_minimum, int(total_h * 0.35)),
            )
            self.right_vertical_pane.sashpos(0, right_target)
            self._pane_initialized = True
        except tk.TclError:
            pass

    def _config_field(self, parent, column, label, variable, show=""):
        frame = ttk.Frame(parent, style="Panel.TFrame")
        frame.grid(row=0, column=column, sticky="ew", padx=(0, 8))
        frame.columnconfigure(0, weight=1)
        ttk.Label(frame, text=label, style="Panel.TLabel").grid(
            row=0, column=0, sticky="w"
        )
        entry = ttk.Entry(frame, textvariable=variable, show=show)
        entry.grid(row=1, column=0, sticky="ew", pady=(2, 0))
        frame._entry = entry
        return frame

    def _toggle_settings(self):
        if self._fixture_mode:
            return
        if self.config_frame.winfo_manager():
            self.config_frame.grid_remove()
            self.settings_button.configure(text="连接配置")
        else:
            self.config_frame.grid()
            self.settings_button.configure(text="收起连接配置")
            self._refresh_config_mode()

    def _refresh_config_mode(self, *, initial: bool = False):
        if self._fixture_mode:
            self.config_frame.grid_remove()
            self.settings_button.configure(text="离线夹具", state="disabled")
            self.reuse_check.configure(text="离线夹具模式", state="disabled")
            self.mode_badge_var.set("离线夹具模式")
            self.mode_badge.configure(style="QueryFixtureBadge.TLabel")
            self.reuse_summary_var.set("离线夹具：%s" % self._fixture_root)
            self.reuse_summary.grid()
            self.save_query_config_button.grid_remove()
            for widget in self._independent_widgets:
                try:
                    if widget is not self.save_query_config_button:
                        widget.grid_remove()
                except tk.TclError:
                    pass
            self._set_query_controls()
            return

        reuse = bool(self.reuse_var.get())
        if reuse:
            try:
                summary = "%s:%s / %s" % (
                    self.upload_app.ip_var.get().strip() or "未填写服务器",
                    self.upload_app.port_var.get().strip() or "8900",
                    self.upload_app.user_var.get().strip() or "未填写用户名",
                )
            except (AttributeError, tk.TclError):
                summary = "使用上传页 CAXA 配置"
            self.reuse_summary_var.set("当前共用上传页连接：" + summary)
            self.mode_badge_var.set("共用上传页")
            self.mode_badge.configure(style="QueryBadge.TLabel")
            self.reuse_summary.grid()
            self.save_query_config_button.grid_remove()
            for widget in self._independent_widgets:
                try:
                    if widget is not self.save_query_config_button:
                        widget.grid_remove()
                except tk.TclError:
                    pass
            if initial:
                self.config_frame.grid_remove()
                self.settings_button.configure(text="连接配置")
            else:
                self.settings_button.configure(
                    text="收起连接配置"
                    if self.config_frame.winfo_manager()
                    else "连接配置"
                )
        else:
            self.config_frame.grid()
            self.settings_button.configure(text="收起连接配置")
            self.mode_badge_var.set("独立查询配置")
            self.mode_badge.configure(style="QueryWarnBadge.TLabel")
            self.reuse_summary.grid_remove()
            for widget in self._independent_widgets:
                widget.grid()
        self._set_query_controls()

    def _settings(self) -> dict:
        if self._fixture_mode:
            return fixture_settings()
        if self.reuse_var.get():
            try:
                server_ip = self.upload_app.ip_var.get().strip()
                server_port = self.upload_app.port_var.get().strip()
                user = self.upload_app.user_var.get().strip()
                password = self.upload_app.password_var.get()
            except (AttributeError, tk.TclError) as exc:
                raise QueryServiceError("无法读取上传页配置：%s" % exc) from exc
        else:
            server_ip = self.query_ip_var.get().strip()
            server_port = self.query_port_var.get().strip()
            user = self.query_user_var.get().strip()
            password = self.query_password_var.get()
        try:
            port = int(server_port or 0)
        except ValueError as exc:
            raise QueryServiceError("CAXA 端口必须是数字") from exc
        if not server_ip or port <= 0 or not user:
            raise QueryServiceError("请填写完整的 CAXA 服务器、端口和用户名")
        return {
            "server_ip": server_ip,
            "server_port": port,
            "user": user,
            "password": password,
        }

    def _save_independent_config(self):
        try:
            settings = {
                "query_reuse_upload_config": False,
                "query_caxa_server_ip": self.query_ip_var.get().strip(),
                "query_caxa_server_port": self.query_port_var.get().strip(),
                "query_caxa_user": self.query_user_var.get().strip(),
                "query_caxa_password_enc": config._protect(
                    self.query_password_var.get()
                ),
            }
            cfg = config.load()
            cfg.update(settings)
            config.save(cfg)
            self._config = cfg
            self.status_var.set("独立查询配置已保存；上传页配置未被修改。")
        except Exception as exc:
            messagebox.showerror(
                "保存查询配置失败",
                "%s: %s" % (type(exc).__name__, exc),
                parent=self,
            )

    def _service_instance(self):
        if self._closed:
            raise QueryServiceError("图纸查询窗口已关闭")
        if self._service is None:
            self._service = self._service_factory(
                log=lambda message: self._events.put(("log", message))
            )
        return self._service

    def on_tab_selected(self):
        if self._closed:
            return
        self.after_idle(self._set_initial_pane_split)
        try:
            settings = self._settings()
        except QueryServiceError:
            return
        key = (
            settings["server_ip"],
            int(settings["server_port"]),
            settings["user"],
            settings["password"],
        )
        if key == self._preconnect_started_key:
            return
        self._preconnect_started_key = key
        threading.Thread(
            target=self._preconnect_worker,
            args=(key, settings),
            daemon=True,
        ).start()

    def _preconnect_worker(self, key, settings):
        try:
            self._service_instance().connect(settings)
            self._events.put(("preconnect_done", key))
        except Exception as exc:
            self._events.put(("preconnect_error", (key, exc)))

    def _clear_search_input(self):
        self.identity_var.set("")
        try:
            self.identity_entry.focus_set()
        except tk.TclError:
            pass

    def _record_recent_query(self, identity: str):
        text = str(identity or "").strip()
        if not text:
            return
        updated = [text] + [q for q in self._recent_queries if q.casefold() != text.casefold()]
        self._recent_queries = updated[:20]
        try:
            self.identity_entry.configure(values=tuple(self._recent_queries))
        except tk.TclError:
            pass

    def _push_history(self, identity: str):
        text = str(identity or "").strip()
        if not text:
            return
        if 0 <= self._history_index < len(self._history):
            if self._history[self._history_index].casefold() == text.casefold():
                self._update_history_buttons()
                return
            self._history = self._history[: self._history_index + 1]
        self._history.append(text)
        if len(self._history) > 50:
            self._history = self._history[-50:]
        self._history_index = len(self._history) - 1
        self._update_history_buttons()

    def _update_history_buttons(self):
        can_back = (not self._query_busy) and self._history_index > 0
        can_forward = (
            (not self._query_busy)
            and 0 <= self._history_index < len(self._history) - 1
        )
        try:
            self.back_button.configure(state="normal" if can_back else "disabled")
            self.forward_button.configure(
                state="normal" if can_forward else "disabled"
            )
        except tk.TclError:
            pass

    def _history_back(self):
        if self._query_busy or self._history_index <= 0:
            return
        target_index = self._history_index - 1
        target = self._history[target_index]
        self.identity_var.set(target)
        if self.search(push_history=False):
            self._history_index = target_index
            self._update_history_buttons()

    def _history_forward(self):
        if self._query_busy or not (0 <= self._history_index < len(self._history) - 1):
            return
        target_index = self._history_index + 1
        target = self._history[target_index]
        self.identity_var.set(target)
        if self.search(push_history=False):
            self._history_index = target_index
            self._update_history_buttons()

    def search(self, *, push_history: bool = True) -> bool:
        self._refresh_config_mode()
        query_text = self.identity_var.get().strip()
        if not query_text:
            messagebox.showwarning(
                "图纸查询",
                "请输入图号、图纸文件名或名称片段。",
                parent=self,
            )
            return False
        try:
            settings = self._settings()
        except QueryServiceError as exc:
            messagebox.showwarning("图纸查询", str(exc), parent=self)
            return False
        self._query_request += 1
        self._nav_request += 1
        self._lower_request += 1
        self._preview_request = self._lower_request
        request_id = self._query_request
        self._set_query_busy(True)
        self.status_var.set(
            (
                "正在读取离线夹具并查询 %s…"
                if self._fixture_mode
                else "正在连接 CAXA 并查询 %s…"
            )
            % query_text
        )
        self._show_placeholder("正在匹配图号或文件名…")
        threading.Thread(
            target=self._search_worker,
            args=(request_id, query_text, settings, push_history),
            daemon=True,
        ).start()
        return True

    def _search_worker(self, request_id, query_text, settings, push_history=True):
        try:
            service = self._service_instance()
            service.connect(settings)
            result = service.search_parts(query_text)
            matches = result["matches"]
            identities = {row["identity"] for row in matches}
            if not matches:
                raise QueryServiceError("未找到匹配的零件")
            parsed = result["query"]
            if parsed.get("has_display_name") and parsed.get("code"):
                exact_matches = [
                    row
                    for row in matches
                    if row["identity"] == parsed["code"]
                ]
                if len(exact_matches) == 1:
                    matches = exact_matches
            if len(identities) == 1 and len(matches) > 1:
                raise QueryServiceError(
                    "图号 %s 对应多个 Part，请先人工清理重复零件"
                    % next(iter(identities))
                )
            if len(matches) > 1:
                self._events.put(
                    (
                        "search_choices",
                        (request_id, query_text, matches, push_history),
                    )
                )
                return
            identity = matches[0]["identity"]
            navigation = service.navigate(identity)
            documents = service.documents(navigation["part"]["object_id"])
            self._events.put(
                (
                    "search_done",
                    (request_id, identity, navigation, documents, push_history),
                )
            )
        except Exception as exc:
            self._events.put(("search_error", (request_id, query_text, exc)))

    def _on_search_choices(self, payload):
        if len(payload) == 4:
            request_id, query_text, matches, push_history = payload
        else:
            request_id, query_text, matches = payload
            push_history = True
        if request_id != self._query_request:
            return
        self._set_query_busy(False)
        selected = choose_part_search_result(self, query_text, matches)
        if not selected:
            self.status_var.set(
                "查询匹配到 %d 个零件，已取消选择。" % len(matches)
            )
            return
        self._set_query_busy(True)
        self.status_var.set("正在加载 %s…" % selected)
        self._show_placeholder("正在加载所选零件的装配关系和文档…")
        threading.Thread(
            target=self._load_search_identity_worker,
            args=(request_id, selected, push_history),
            daemon=True,
        ).start()

    def _load_search_identity_worker(self, request_id, identity, push_history=True):
        try:
            service = self._service_instance()
            navigation = service.navigate(identity)
            documents = service.documents(navigation["part"]["object_id"])
            self._events.put(
                (
                    "search_done",
                    (request_id, identity, navigation, documents, push_history),
                )
            )
        except Exception as exc:
            self._events.put(("search_error", (request_id, identity, exc)))

    def _cache_part_result(self, navigation: dict, documents: list[dict]):
        part = navigation.get("part") or {}
        part_id = int(part.get("object_id") or 0)
        identity = str(part.get("identity") or "").strip().casefold()
        entry = (navigation, documents)
        if part_id > 0:
            self._nav_cache[("id", part_id)] = entry
        if identity:
            self._nav_cache[("code", identity)] = entry

    def _lookup_cached_part(self, part_id: int, identity: str):
        if part_id > 0 and ("id", part_id) in self._nav_cache:
            return self._nav_cache[("id", part_id)]
        code_key = str(identity or "").strip().casefold()
        if code_key and ("code", code_key) in self._nav_cache:
            return self._nav_cache[("code", code_key)]
        return None

    def _on_search_done(self, payload):
        if len(payload) == 5:
            request_id, identity, navigation, documents, push_history = payload
        else:
            request_id, identity, navigation, documents = payload
            push_history = True
        if request_id != self._query_request:
            return
        self._nav_cache.clear()
        self._cache_part_result(navigation, documents)
        self._root_navigation = navigation
        self._navigation = navigation
        self._documents = documents
        self._current_document = None
        self._set_query_busy(False)
        self._set_lower_busy(False)
        self._fill_navigation(navigation)
        self._fill_documents(documents)
        self._set_initial_pane_split()

        part = navigation["part"]
        resolved_code = str(part.get("identity") or identity).strip()
        self._record_recent_query(resolved_code)
        if push_history:
            self._push_history(resolved_code)
        self._update_doc_action_buttons()

        self.status_var.set(
            "查询完成：%s %s；%d 个文档，%d 个直接子项。%s"
            % (
                resolved_code,
                part.get("name") or "",
                len(documents),
                len(navigation.get("children") or []),
                (
                    " " + "；".join(navigation.get("warnings") or [])
                    if navigation.get("warnings")
                    else ""
                ),
            )
        )
        first_document = documents[0] if documents else None
        if first_document:
            self._select_document_in_tree(first_document)
            self._preview_document(first_document)
        else:
            self._show_part_properties(navigation)
        if any(not document.get("file_size") for document in documents):
            self.status_var.set(
                "查询完成，正在后台补齐文档当前版本文件大小…"
            )
            threading.Thread(
                target=self._document_sizes_worker,
                args=(self._doc_generation, list(documents)),
                daemon=True,
            ).start()

    def _select_document_in_tree(self, document):
        key = (
            int(document.get("class_id") or 0),
            int(document.get("object_id") or 0),
        )
        table_key = self._document_iids.get(key)
        if table_key is None:
            return
        category, iid = table_key
        tree = self._doc_trees.get(category)
        if tree is None:
            return
        try:
            tree.selection_set(iid)
            tree.focus(iid)
            tree.see(iid)
        except tk.TclError:
            pass

    def _fill_navigation(self, navigation):
        self._nav_nodes.clear()
        for item in self.nav_tree.get_children():
            self.nav_tree.delete(item)
        kind_labels = {
            "folder": "目录",
            "product": "产品",
            "parent": "归属上级",
            "part": "原件",
            "child_own": "归属子项",
            "child_borrow": "借用子项",
        }
        rows = query_logic.build_navigation_rows(navigation)
        root_iid = ""
        for row in rows:
            self.nav_tree.insert(
                row["parent"],
                "end",
                iid=row["iid"],
                text=row["text"],
                values=(kind_labels.get(row["kind"], ""),),
                tags=row["tags"],
                open=True,
            )
            self._nav_nodes[row["iid"]] = row
            if row["kind"] == "part" and not root_iid:
                root_iid = row["iid"]
        if root_iid:
            try:
                self.nav_tree.see(root_iid)
            except tk.TclError:
                pass
        children = navigation.get("children") or []
        own_count = sum(not bool(c.get("reference")) for c in children)
        borrow_count = len(children) - own_count
        parent_count = len(navigation.get("own_parents") or [])
        self.nav_title_var.set(
            "装配关系 · 上级 %d · 直接子项 %d（归属 %d / 借用 %d）"
            % (parent_count, len(children), own_count, borrow_count)
        )

    def _on_navigation_select(self, _event=None):
        selection = self.nav_tree.selection()
        if not selection:
            return
        row = self._nav_nodes.get(selection[0])
        if row is None:
            return
        kind = row.get("kind")
        data = row.get("data") or {}
        if kind == "folder":
            self._lower_request += 1
            self._preview_request = self._lower_request
            self._set_lower_busy(False)
            self._update_doc_action_buttons()
            self._show_property_table(
                "目录属性 · " + str(data.get("path") or ""),
                [
                    ("类型", "ProductFolder"),
                    ("路径", data.get("path") or ""),
                ],
            )
            return
        if kind == "product":
            self._lower_request += 1
            self._preview_request = self._lower_request
            self._set_lower_busy(False)
            self._update_doc_action_buttons()
            self._show_property_table(
                "产品属性 · %s %s"
                % (
                    data.get("product_identity") or "",
                    data.get("product_name") or "",
                ),
                [
                    ("产品代号", data.get("product_identity") or ""),
                    ("产品名称", data.get("product_name") or ""),
                    ("Product ID", data.get("product_id") or ""),
                    (
                        "ProductFolder",
                        " / ".join(data.get("folder_paths") or []),
                    ),
                ],
            )
            return

        part_id = 0
        identity = ""
        if kind == "part":
            part_id = int(data.get("object_id") or 0)
            identity = str(data.get("identity") or "").strip()
        elif kind == "parent":
            part_id = int(data.get("parent_id") or 0)
            identity = str(data.get("parent_identity") or "").strip()
        elif kind in ("child_own", "child_borrow"):
            part_id = int(data.get("child_id") or 0)
            identity = str(data.get("child_identity") or "").strip()
        if not identity:
            return

        self._lower_request += 1
        self._preview_request = self._lower_request
        self._current_document = None

        cached = self._lookup_cached_part(part_id, identity)
        if cached is not None:
            cached_nav, cached_docs = cached
            already_showing_same = (
                self._navigation is not None
                and int(self._navigation["part"].get("object_id") or 0)
                == int(cached_nav["part"].get("object_id") or 0)
            )
            self._navigation = cached_nav
            if not already_showing_same:
                self._documents = cached_docs
                self._fill_documents(cached_docs)
            self._set_lower_busy(False)
            self._show_part_properties(cached_nav)
            self._update_doc_action_buttons()
            self.status_var.set(
                "已选择 %s %s：%d 个文档，%d 个直接子项。"
                % (
                    cached_nav["part"].get("identity") or identity,
                    cached_nav["part"].get("name") or "",
                    len(cached_docs),
                    len(cached_nav.get("children") or []),
                )
            )
            if not already_showing_same and any(
                not doc.get("file_size") for doc in cached_docs
            ):
                threading.Thread(
                    target=self._document_sizes_worker,
                    args=(self._doc_generation, list(cached_docs)),
                    daemon=True,
                ).start()
            return

        self._nav_request += 1
        request_id = self._nav_request
        self._set_lower_busy(True)
        self._update_doc_action_buttons()
        self.status_var.set("正在读取 %s 的零件属性与文档…" % identity)
        self._show_placeholder("正在读取所选零件属性与文档…")
        threading.Thread(
            target=self._nav_part_worker,
            args=(request_id, identity),
            daemon=True,
        ).start()

    def _on_navigation_double_click(self, event):
        region = self.nav_tree.identify_region(event.x, event.y)
        if region not in ("tree", "cell"):
            return
        element = self.nav_tree.identify_element(event.x, event.y)
        if "indicator" in str(element or ""):
            return
        iid = self.nav_tree.identify_row(event.y)
        if not iid:
            return
        row = self._nav_nodes.get(iid)
        if not row:
            return
        identity = self._nav_row_part_identity(row)
        if identity and row.get("kind") in ("parent", "child_own", "child_borrow"):
            self.identity_var.set(identity)
            self.search(push_history=True)
            return "break"

    def _nav_row_part_identity(self, row: dict) -> str:
        kind = row.get("kind")
        data = row.get("data") or {}
        if kind == "part":
            return str(data.get("identity") or "").strip()
        if kind == "parent":
            return str(data.get("parent_identity") or "").strip()
        if kind in ("child_own", "child_borrow"):
            return str(data.get("child_identity") or "").strip()
        if kind == "product":
            return str(data.get("product_identity") or "").strip()
        return ""

    def _nav_row_part_name(self, row: dict) -> str:
        kind = row.get("kind")
        data = row.get("data") or {}
        if kind == "part":
            return str(data.get("name") or "").strip()
        if kind == "parent":
            return str(data.get("parent_name") or "").strip()
        if kind in ("child_own", "child_borrow"):
            return str(data.get("child_name") or "").strip()
        if kind == "product":
            return str(data.get("product_name") or "").strip()
        return ""

    def _selected_nav_row(self):
        selection = self.nav_tree.selection()
        if not selection:
            return None
        return self._nav_nodes.get(selection[0])

    def _show_nav_menu(self, event):
        iid = self.nav_tree.identify_row(event.y)
        if iid:
            self.nav_tree.selection_set(iid)
            self.nav_tree.focus(iid)
        row = self._selected_nav_row()
        if not row:
            return
        kind = row.get("kind")
        is_part = kind in ("part", "parent", "child_own", "child_borrow")
        is_folder = kind == "folder"
        has_code = bool(self._nav_row_part_identity(row))
        self.nav_menu.entryconfigure(
            "以此零件重新查询",
            state="normal"
            if (is_part and kind != "part" and has_code)
            else "disabled",
        )
        self.nav_menu.entryconfigure(
            "打包导出图纸…",
            state="normal" if (is_part and has_code) else "disabled",
        )
        self.nav_menu.entryconfigure(
            "复制图号", state="normal" if has_code else "disabled"
        )
        self.nav_menu.entryconfigure(
            "复制图号和名称", state="normal" if has_code else "disabled"
        )
        self.nav_menu.entryconfigure(
            "复制目录路径", state="normal" if is_folder else "disabled"
        )
        try:
            self.nav_menu.tk_popup(event.x_root, event.y_root)
        finally:
            self.nav_menu.grab_release()

    def _requery_selected_nav_part(self):
        row = self._selected_nav_row()
        if not row:
            return
        identity = self._nav_row_part_identity(row)
        if not identity:
            return
        self.identity_var.set(identity)
        self.search(push_history=True)

    def _copy_nav_text(self, mode: str):
        row = self._selected_nav_row()
        if not row:
            return
        if mode == "folder":
            text = str((row.get("data") or {}).get("path") or "").strip()
        elif mode == "code":
            text = self._nav_row_part_identity(row)
        else:
            code = self._nav_row_part_identity(row)
            name = self._nav_row_part_name(row)
            text = " ".join(part for part in (code, name) if part)
        if not text:
            return
        self._copy_text_to_clipboard(text)
        self.status_var.set("已复制：%s" % text)

    def _copy_text_to_clipboard(self, text: str):
        try:
            root = self.winfo_toplevel()
            root.clipboard_clear()
            root.clipboard_append(text)
        except tk.TclError:
            pass

    def _nav_part_worker(self, request_id, identity):
        try:
            service = self._service_instance()
            navigation = service.navigate(identity)
            documents = service.documents(navigation["part"]["object_id"])
            self._events.put(
                ("nav_part_done", (request_id, identity, navigation, documents))
            )
        except Exception as exc:
            self._events.put(("nav_part_error", (request_id, identity, exc)))

    def _on_nav_part_done(self, payload):
        request_id, identity, navigation, documents = payload
        if request_id != self._nav_request:
            return
        self._set_lower_busy(False)
        self._cache_part_result(navigation, documents)
        self._navigation = navigation
        self._documents = documents
        self._fill_documents(documents)
        self._show_part_properties(navigation)
        self._update_doc_action_buttons()
        self.status_var.set(
            "已选择 %s %s：%d 个文档，%d 个直接子项。"
            % (
                navigation["part"].get("identity") or identity,
                navigation["part"].get("name") or "",
                len(documents),
                len(navigation.get("children") or []),
            )
        )
        if any(not document.get("file_size") for document in documents):
            threading.Thread(
                target=self._document_sizes_worker,
                args=(self._doc_generation, list(documents)),
                daemon=True,
            ).start()

    def _show_selected_part_properties_action(self):
        if self._navigation is None:
            return
        self._lower_request += 1
        self._preview_request = self._lower_request
        self._set_lower_busy(False)
        self._show_part_properties(self._navigation)

    def _show_part_properties(self, navigation):
        part = navigation["part"]
        products = navigation.get("products") or []
        product_text = " / ".join(
            " ".join(
                value
                for value in (
                    str(product.get("product_identity") or "").strip(),
                    str(product.get("product_name") or "").strip(),
                )
                if value
            )
            for product in products
        )
        folder_text = " / ".join(
            sorted(
                {
                    str(path).strip()
                    for product in products
                    for path in product.get("folder_paths") or []
                    if str(path).strip()
                }
            )
        )
        parent_text = " / ".join(
            " ".join(
                value
                for value in (
                    str(parent.get("parent_identity") or "").strip(),
                    str(parent.get("parent_name") or "").strip(),
                )
                if value
            )
            for parent in navigation.get("own_parents") or []
        )
        children = navigation.get("children") or []
        own_children = sum(not bool(child.get("reference")) for child in children)
        borrow_children = len(children) - own_children
        rows = [
            ("图号", part.get("identity") or ""),
            ("名称", part.get("name") or ""),
            ("对象类型", "Part"),
            ("Object ID", part.get("object_id") or ""),
            ("物料编码", part.get("MaterialNo") or ""),
            ("所属产品", product_text),
            ("ProductFolder", folder_text),
            ("真实归属上级", parent_text),
            (
                "直接子项",
                "共 %d 项（归属 %d，借用 %d）"
                % (len(children), own_children, borrow_children),
            ),
            ("描述", part.get("description") or ""),
            ("创建人", part.get("creator") or ""),
            ("创建时间", part.get("creationdate") or ""),
            ("最后修改人", part.get("lastmodifier") or ""),
            ("最后修改时间", part.get("lastmodifydate") or ""),
        ]
        self._set_active_lower_mode("props")
        self._show_property_table(
            "所选零件属性 · %s %s"
            % (part.get("identity") or "", part.get("name") or ""),
            rows,
        )

    def _show_property_table(self, title, rows):
        self._clear_lower()
        self.lower_title_var.set(title)
        tree = ttk.Treeview(
            self.lower_content,
            columns=("property", "value"),
            show="headings",
            selectmode="browse",
            style="Drawings.Treeview",
        )
        tree.heading("property", text="属性")
        tree.heading("value", text="值")
        tree.column("property", width=130, minwidth=95, stretch=False)
        tree.column("value", width=520, minwidth=240, stretch=True)
        tree.tag_configure("odd", background="#ffffff")
        tree.tag_configure("even", background="#f7fafd")
        for index, (name, value) in enumerate(rows):
            tree.insert(
                "",
                "end",
                iid=str(index),
                values=(name, value if value not in (None, "") else "-"),
                tags=("even" if index % 2 else "odd",),
            )
        y_scroll = ttk.Scrollbar(
            self.lower_content, orient="vertical", command=tree.yview
        )
        x_scroll = ttk.Scrollbar(
            self.lower_content, orient="horizontal", command=tree.xview
        )
        tree.configure(
            yscrollcommand=y_scroll.set, xscrollcommand=x_scroll.set
        )
        tree.grid(row=0, column=0, sticky="nsew")
        y_scroll.grid(row=0, column=1, sticky="ns")
        x_scroll.grid(row=1, column=0, sticky="ew")

        prop_menu = tk.Menu(tree, tearoff=False)

        def copy_prop(mode="value", _event=None):
            sel = tree.selection()
            if not sel:
                return "break"
            vals = tree.item(sel[0], "values")
            if not vals or len(vals) < 2:
                return "break"
            text = str(vals[1]) if mode == "value" else "%s: %s" % (vals[0], vals[1])
            self._copy_text_to_clipboard(text)
            self.status_var.set("已复制：%s" % text)
            return "break"

        prop_menu.add_command(
            label="复制属性值", command=lambda: copy_prop("value")
        )
        prop_menu.add_command(
            label="复制属性与值", command=lambda: copy_prop("pair")
        )

        def popup_prop(event):
            iid = tree.identify_row(event.y)
            if iid:
                tree.selection_set(iid)
                tree.focus(iid)
            if tree.selection():
                try:
                    prop_menu.tk_popup(event.x_root, event.y_root)
                finally:
                    prop_menu.grab_release()

        tree.bind("<Button-3>", popup_prop)
        tree.bind("<Control-c>", lambda e: copy_prop("value", e))
        tree.bind("<Control-C>", lambda e: copy_prop("value", e))

    def _doc_sort_key(self, category: str, iid: str, column: str):
        doc = self._document_by_tree.get((category, iid))
        if doc is None:
            return None
        if column == "file_size":
            size = int(doc.get("file_size") or 0)
            return (1 if size <= 0 else 0, size)
        return None

    def _document_state_tag(self, state_text: str) -> str:
        text = str(state_text or "").strip()
        if "发布" in text:
            return "state_released"
        if "设计" in text:
            return "state_design"
        if any(token in text for token in ("审", "校", "签", "批")):
            return "state_review"
        return ""

    def _fill_documents(self, documents):
        self._doc_generation += 1
        for tree in self._doc_trees.values():
            for item in tree.get_children():
                tree.delete(item)
        self._document_by_tree.clear()
        self._document_iids.clear()
        grouped = query_logic.documents_by_category(documents)
        for category, label in query_logic.DOCUMENT_TABS:
            tree = self._doc_trees[category]
            rows = grouped.get(category, [])
            for index, document in enumerate(rows, 1):
                iid = "%s:%s" % (category, index)
                tags = ["even" if (index - 1) % 2 else "odd"]
                state_tag = self._document_state_tag(
                    document.get("file_state") or ""
                )
                if state_tag:
                    tags.append(state_tag)
                tree.insert(
                    "",
                    "end",
                    iid=iid,
                    values=(
                        index,
                        document.get("name") or document.get("file_name"),
                        document.get("file_state") or "",
                        document.get("file_type") or "",
                        query_logic.format_file_size(document.get("file_size")),
                        document.get("redline") or "",
                        document.get("creation_date") or "",
                        document.get("creator") or "",
                    ),
                    tags=tuple(tags),
                )
                self._document_by_tree[(category, iid)] = document
                self._document_iids[
                    (
                        int(document.get("class_id") or 0),
                        int(document.get("object_id") or 0),
                    )
                ] = (category, iid)
            tab_index = [
                key for key, _tab_label in query_logic.DOCUMENT_TABS
            ].index(category)
            self.document_notebook.tab(
                tab_index, text="%s (%d)" % (label, len(rows))
            )
        for category, _label in query_logic.DOCUMENT_TABS:
            tree = self._doc_trees[category]
            children = tree.get_children()
            if children:
                tab_index = [
                    key for key, _tab_label in query_logic.DOCUMENT_TABS
                ].index(category)
                self.document_notebook.select(tab_index)
                break

    def _document_sizes_worker(self, doc_generation, documents):
        service = self._service_instance()
        for document in documents:
            if self._closed or doc_generation != self._doc_generation:
                return
            if document.get("file_size"):
                continue
            try:
                path = service.download_version(document)
                size = os.path.getsize(path)
            except Exception:
                continue
            self._events.put(
                (
                    "document_size",
                    (
                        doc_generation,
                        int(document.get("class_id") or 0),
                        int(document.get("object_id") or 0),
                        size,
                    ),
                )
            )

    def _apply_document_size(self, payload):
        doc_generation, class_id, object_id, size = payload
        if doc_generation != self._doc_generation:
            return
        key = (class_id, object_id)
        table_key = self._document_iids.get(key)
        if table_key is None:
            return
        category, iid = table_key
        document = self._document_by_tree.get((category, iid))
        if document is None:
            return
        document["file_size"] = int(size)
        tree = self._doc_trees.get(category)
        if tree is not None and iid in tree.get_children():
            tree.set(
                iid,
                "file_size",
                query_logic.format_file_size(size),
            )

    def _active_document_tree(self):
        selected = self.document_notebook.select()
        if not selected:
            return None
        for category, tree in self._doc_trees.items():
            if str(tree.master) == str(selected):
                return category, tree
        return None

    def _document_from_event(self, event=None):
        active = self._active_document_tree()
        if active is None:
            return None
        category, tree = active
        if event is not None and event.widget is not tree:
            return None
        selection = tree.selection()
        if not selection:
            return None
        return self._document_by_tree.get((category, selection[0]))

    def _on_document_select(self, event):
        document = self._document_from_event(event)
        if document is None:
            return
        if (
            document is self._current_document
            and self._active_lower_mode == "preview"
        ):
            return
        self._preview_document(document)

    def _on_document_double_click(self, event):
        tree = event.widget
        if tree.identify_region(event.x, event.y) != "cell":
            return
        row = tree.identify_row(event.y)
        if not row:
            return
        tree.selection_set(row)
        tree.focus(row)
        document = self._document_from_event(event)
        if document is None:
            return
        self._current_document = document
        self._update_doc_action_buttons()
        self._view_document(document)

    def _show_document_menu(self, event):
        tree = event.widget
        row = tree.identify_row(event.y)
        if row:
            tree.selection_set(row)
            tree.focus(row)
        document = self._document_from_event(event)
        if document is None:
            return
        self._current_document = document
        self._update_doc_action_buttons()
        try:
            self.document_menu.tk_popup(event.x_root, event.y_root)
        finally:
            self.document_menu.grab_release()

    def _document_action(self, action):
        document = self._current_document
        if document is None:
            document = self._document_from_event()
        if document is None:
            messagebox.showwarning("图纸查询", "请先选择一条文档。", parent=self)
            return
        self._current_document = document
        self._update_doc_action_buttons()
        if action == "view":
            self._view_document(document)
        elif action == "versions":
            self._show_versions(document)
        elif action == "workflows":
            self._show_workflows(document)

    def _preview_current_document(self):
        document = self._current_document or self._document_from_event()
        if document is None:
            messagebox.showwarning("图纸查询", "请先选择一条文档。", parent=self)
            return
        self._preview_document(document)

    def _copy_selected_document(self, _event=None):
        document = self._document_from_event()
        if document is None:
            document = self._current_document
        if document is None:
            return "break"
        self.status_var.set(
            "正在准备图纸文件：%s…"
            % (document.get("name") or document.get("file_name") or "")
        )
        threading.Thread(
            target=self._copy_file_worker,
            args=(document,),
            daemon=True,
        ).start()
        return "break"

    def _copy_file_worker(self, document, version_object_id=None):
        try:
            path = self._service_instance().download_version(
                document, version_object_id=version_object_id
            )
            clipboard_files.set_file_clipboard([path])
            self._events.put(("copy_file_ready", (document, path)))
        except Exception as exc:
            self._events.put(("copy_file_error", (document, exc)))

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

    def _show_versions(self, document):
        if self._navigation is None:
            return
        part_id = int(self._navigation["part"]["object_id"])
        self._set_active_lower_mode("versions")
        self._lower_request += 1
        self._preview_request = self._lower_request
        request_id = self._lower_request
        self._set_lower_busy(True)
        self.lower_title_var.set("工作版本 · " + (document.get("name") or ""))
        self._show_placeholder("正在读取版本历史并下载各版本文件…")
        threading.Thread(
            target=self._versions_worker,
            args=(request_id, part_id, document),
            daemon=True,
        ).start()

    def _versions_worker(self, request_id, part_id, document):
        try:
            versions, errors = self._service_instance().work_versions(
                part_id, document
            )
            self._events.put(
                ("versions_done", (request_id, document, versions, errors))
            )
        except Exception as exc:
            self._events.put(("versions_error", (request_id, document, exc)))

    def _show_workflows(self, document):
        self._set_active_lower_mode("workflows")
        self._lower_request += 1
        self._preview_request = self._lower_request
        request_id = self._lower_request
        self._set_lower_busy(True)
        self.lower_title_var.set("流程 · " + (document.get("name") or ""))
        self._show_placeholder("正在反查 DocumentOfWFInstance…")
        threading.Thread(
            target=self._workflows_worker,
            args=(request_id, document),
            daemon=True,
        ).start()

    def _workflows_worker(self, request_id, document):
        try:
            workflows = self._service_instance().workflows(document)
            self._events.put(("workflows_done", (request_id, document, workflows)))
        except Exception as exc:
            self._events.put(("workflows_error", (request_id, document, exc)))

    def _view_document(self, document, *, version_object_id=None):
        self.status_var.set(
            "正在下载供外部查看：%s…" % (document.get("name") or "")
        )
        threading.Thread(
            target=self._view_worker,
            args=(document, version_object_id),
            daemon=True,
        ).start()

    def _view_worker(self, document, version_object_id=None):
        try:
            path = self._service_instance().download_version(
                document, version_object_id=version_object_id
            )
            self._events.put(("view_ready", (document, path)))
        except Exception as exc:
            self._events.put(("view_error", (document, exc)))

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

    def _show_versions_table(self, document, versions, errors):
        self._clear_lower()
        self._set_active_lower_mode("versions")
        self.lower_content.columnconfigure(0, weight=1)
        self.lower_content.rowconfigure(0, weight=1)
        self.lower_content.rowconfigure(1, weight=0)

        tree = ttk.Treeview(
            self.lower_content,
            columns=query_logic.VERSION_COLUMNS,
            show="headings",
            selectmode="browse",
            style="Drawings.Treeview",
        )
        headings = {
            "index": ("序号", 44),
            "iterator_no": ("版本/版次号", 84),
            "creator": ("创建人", 74),
            "creation_date": ("创建时间", 126),
            "description": ("描述", 180),
            "file_size": ("文件大小", 78),
            "baseline": ("基线", 68),
        }
        for column in query_logic.VERSION_COLUMNS:
            title, width = headings[column]
            tree.heading(column, text=title)
            anchor = "w"
            if column in ("index", "iterator_no", "baseline"):
                anchor = "center"
            elif column == "file_size":
                anchor = "e"
            tree.column(
                column,
                width=width,
                minwidth=min(width, 48),
                stretch=(column == "description"),
                anchor=anchor,
            )
        tree.tag_configure("odd", background="#ffffff")
        tree.tag_configure("even", background="#f7fafd")

        version_rows = {}
        for index, row in enumerate(versions, 1):
            iid = str(index)
            version_rows[iid] = row
            tree.insert(
                "",
                "end",
                iid=iid,
                values=(
                    index,
                    row.get("iterator_no") or "",
                    row.get("creator") or "",
                    row.get("creation_date") or "",
                    row.get("description") or "",
                    query_logic.format_file_size(row.get("file_size")),
                    row.get("baseline") or "",
                ),
                tags=("even" if (index - 1) % 2 else "odd",),
            )

        _bind_zebra_and_sort(
            tree,
            headings,
            numeric_columns={"index"},
            value_key=lambda iid, col: (
                (
                    1 if int(version_rows[iid].get("file_size") or 0) <= 0 else 0,
                    int(version_rows[iid].get("file_size") or 0),
                )
                if col == "file_size" and iid in version_rows
                else None
            ),
        )

        y_scroll = ttk.Scrollbar(
            self.lower_content, orient="vertical", command=tree.yview
        )
        x_scroll = ttk.Scrollbar(
            self.lower_content, orient="horizontal", command=tree.xview
        )
        tree.configure(
            yscrollcommand=y_scroll.set, xscrollcommand=x_scroll.set
        )
        tree.grid(row=0, column=0, sticky="nsew")
        y_scroll.grid(row=0, column=1, sticky="ns")
        x_scroll.grid(row=1, column=0, sticky="ew")

        def selected_version_row():
            sel = tree.selection()
            if not sel:
                return None
            return version_rows.get(sel[0])

        def open_selected_version(event=None):
            if (
                event is not None
                and tree.identify_region(event.x, event.y) != "cell"
            ):
                return
            row = selected_version_row()
            if not row:
                return
            vid = int(row.get("object_id") or 0) or None
            self._view_document(document, version_object_id=vid)

        def copy_selected_version():
            row = selected_version_row()
            if not row:
                return
            vid = int(row.get("object_id") or 0) or None
            self.status_var.set(
                "正在准备版本文件 %s…" % (row.get("iterator_no") or "")
            )
            threading.Thread(
                target=self._copy_file_worker,
                args=(document, vid),
                daemon=True,
            ).start()

        def preview_selected_version():
            row = selected_version_row()
            if not row:
                return
            vid = int(row.get("object_id") or 0) or None
            itr = row.get("iterator_no") or ""
            suffix = (" [%s]" % itr) if itr else ""
            self._preview_document(
                document, version_object_id=vid, label_suffix=suffix
            )

        version_menu = tk.Menu(tree, tearoff=False)
        version_menu.add_command(label="查看此版本", command=open_selected_version)
        version_menu.add_command(
            label="复制此版本文件", command=copy_selected_version
        )
        if query_logic.is_pdf_document(document):
            version_menu.add_command(
                label="预览此版本", command=preview_selected_version
            )

        def popup_version(event):
            if tree.identify_region(event.x, event.y) != "cell":
                return
            iid = tree.identify_row(event.y)
            if iid:
                tree.selection_set(iid)
                tree.focus(iid)
            if tree.selection():
                try:
                    version_menu.tk_popup(event.x_root, event.y_root)
                finally:
                    version_menu.grab_release()

        tree.bind("<Double-1>", open_selected_version)
        tree.bind("<Button-3>", popup_version)

        self.lower_title_var.set("工作版本 · " + (document.get("name") or ""))
        status = "工作版本读取完成：%d 个版本。" % len(versions)
        if errors:
            status += " 有 %d 个版本文件未能下载，大小留空。" % len(errors)
        self.status_var.set(status)

    def _show_workflows_table(self, document, workflows):
        self._clear_lower()
        self._set_active_lower_mode("workflows")
        self.lower_content.columnconfigure(0, weight=1)
        self.lower_content.rowconfigure(0, weight=1)
        self.lower_content.rowconfigure(1, weight=0)

        tree = ttk.Treeview(
            self.lower_content,
            columns=query_logic.WORKFLOW_COLUMNS,
            show="headings",
            selectmode="browse",
            style="Drawings.Treeview",
        )
        headings = {
            "index": ("序号", 44),
            "name": ("名称", 150),
            "description": ("描述", 180),
            "state": ("状态", 82),
            "creator": ("创建人", 74),
            "creation_date": ("创建时间", 126),
            "template": ("模板", 80),
        }
        for column in query_logic.WORKFLOW_COLUMNS:
            title, width = headings[column]
            tree.heading(column, text=title)
            anchor = "center" if column in ("index", "state", "template") else "w"
            tree.column(
                column,
                width=width,
                minwidth=min(width, 48),
                stretch=(column in ("name", "description")),
                anchor=anchor,
            )
        tree.tag_configure("odd", background="#ffffff")
        tree.tag_configure("even", background="#f7fafd")
        tree.tag_configure("wf_running", foreground="#9a5b13")
        tree.tag_configure("wf_done", foreground="#1d6f42")

        for index, row in enumerate(workflows, 1):
            name = row.get("name") or row.get("process_instance_id") or ""
            state_label = str(row.get("state") or "")
            tags = ["even" if (index - 1) % 2 else "odd"]
            if "运行" in state_label:
                tags.append("wf_running")
            elif "完成" in state_label:
                tags.append("wf_done")
            tree.insert(
                "",
                "end",
                iid=str(index),
                values=(
                    index,
                    name,
                    row.get("description") or "",
                    state_label,
                    row.get("creator") or "",
                    row.get("creation_date") or "",
                    row.get("template") or "",
                ),
                tags=tuple(tags),
            )

        _bind_zebra_and_sort(tree, headings, numeric_columns={"index"})

        y_scroll = ttk.Scrollbar(
            self.lower_content, orient="vertical", command=tree.yview
        )
        x_scroll = ttk.Scrollbar(
            self.lower_content, orient="horizontal", command=tree.xview
        )
        tree.configure(
            yscrollcommand=y_scroll.set, xscrollcommand=x_scroll.set
        )
        tree.grid(row=0, column=0, sticky="nsew")
        y_scroll.grid(row=0, column=1, sticky="ns")
        x_scroll.grid(row=1, column=0, sticky="ew")
        self.lower_title_var.set("流程 · " + (document.get("name") or ""))
        self.status_var.set("流程读取完成：%d 个流程实例。" % len(workflows))

    def _set_active_lower_mode(self, mode: str):
        self._active_lower_mode = mode
        for key, btn in self._lower_mode_buttons.items():
            try:
                btn.configure(
                    style="QueryMiniActive.TButton"
                    if key == mode
                    else "QueryMini.TButton"
                )
            except tk.TclError:
                pass

    def _update_doc_action_buttons(self):
        has_doc = self._current_document is not None
        doc_state = "normal" if has_doc else "disabled"
        for btn in self._doc_action_buttons:
            try:
                btn.configure(state=doc_state)
            except tk.TclError:
                pass
        if self._part_props_button is not None:
            try:
                self._part_props_button.configure(
                    state="normal" if self._navigation is not None else "disabled"
                )
            except tk.TclError:
                pass
        if self.export_button is not None:
            try:
                self.export_button.configure(
                    state="normal"
                    if (self._navigation is not None and not self._query_busy)
                    else "disabled"
                )
            except tk.TclError:
                pass

    def _update_progress_bar(self):
        active = self._query_busy or self._lower_busy
        try:
            if active:
                self.progress_bar.grid()
                self.progress_bar.start(12)
            else:
                self.progress_bar.stop()
                self.progress_bar.grid_remove()
        except tk.TclError:
            pass

    def _set_query_busy(self, busy):
        self._query_busy = bool(busy)
        self._set_query_controls()
        self._update_history_buttons()
        self._update_progress_bar()

    def _set_lower_busy(self, busy):
        self._lower_busy = bool(busy)
        self._update_progress_bar()

    def _set_query_controls(self):
        state = "disabled" if self._query_busy else "normal"
        for widget in (
            self.identity_entry,
            self.search_button,
            self.clear_button,
        ):
            try:
                widget.configure(state=state)
            except tk.TclError:
                pass
        connection_state = (
            "disabled"
            if self._query_busy or self._fixture_mode
            else "normal"
        )
        for widget in (self.settings_button, self.reuse_check):
            try:
                widget.configure(state=connection_state)
            except tk.TclError:
                pass
        independent_state = (
            "normal"
            if (
                not self._fixture_mode
                and not self._query_busy
                and not self.reuse_var.get()
            )
            else "disabled"
        )
        for widget in self._independent_widgets:
            try:
                target = getattr(widget, "_entry", widget)
                target.configure(state=independent_state)
            except tk.TclError:
                pass

    def poll_events_once(self):
        if self._closed:
            return
        try:
            while True:
                kind, payload = self._events.get_nowait()
                if kind == "log":
                    self.status_var.set(str(payload))
                elif kind == "preconnect_done":
                    if self._navigation is None:
                        self.status_var.set("已预连接 CAXA，可开始只读查询。")
                elif kind == "preconnect_error":
                    key, _exc = payload
                    if self._preconnect_started_key == key:
                        self._preconnect_started_key = None
                elif kind == "search_done":
                    self._on_search_done(payload)
                elif kind == "search_choices":
                    self._on_search_choices(payload)
                elif kind == "search_error":
                    request_id, identity, exc = payload
                    if request_id != self._query_request:
                        continue
                    self._set_query_busy(False)
                    self._set_lower_busy(False)
                    self.status_var.set("查询失败：%s" % exc)
                    self._show_placeholder("查询失败。")
                    messagebox.showerror(
                        "图纸查询失败",
                        "%s\n\n%s" % (identity, exc),
                        parent=self,
                    )
                elif kind == "nav_part_done":
                    self._on_nav_part_done(payload)
                elif kind == "nav_part_error":
                    request_id, identity, exc = payload
                    if request_id != self._nav_request:
                        continue
                    self._set_lower_busy(False)
                    self._show_placeholder("读取所选零件属性失败：%s" % exc)
                    self.status_var.set("读取所选零件失败：%s" % identity)
                elif kind == "preview_done":
                    if len(payload) == 7:
                        (
                            request_id,
                            document,
                            pdf_path,
                            preview_path,
                            label_suffix,
                            page_index,
                            page_count,
                        ) = payload
                    elif len(payload) == 5:
                        request_id, document, pdf_path, preview_path, label_suffix = payload
                        page_index, page_count = 0, 1
                    else:
                        request_id, document, pdf_path, preview_path = payload
                        label_suffix, page_index, page_count = "", 0, 1
                    if request_id == self._lower_request:
                        self._set_lower_busy(False)
                        preserve = (
                            self._preview_document_obj is document
                            and self._preview_canvas is not None
                        )
                        self._show_preview_image(
                            preview_path,
                            document,
                            label_suffix=label_suffix,
                            pdf_path=pdf_path,
                            page_index=page_index,
                            page_count=page_count,
                            preserve_view=preserve,
                        )
                elif kind == "preview_error":
                    request_id, document, exc = payload
                    if request_id == self._lower_request:
                        self._set_lower_busy(False)
                        self._show_placeholder(
                            "PDF 预览失败：%s\n可右键选择“查看”。" % exc
                        )
                        self.status_var.set(
                            "预览失败：%s" % (document.get("name") or "")
                        )
                elif kind == "document_size":
                    self._apply_document_size(payload)
                elif kind == "versions_done":
                    if len(payload) == 4:
                        request_id, document, versions, errors = payload
                        if request_id != self._lower_request:
                            continue
                    else:
                        document, versions, errors = payload
                    self._set_lower_busy(False)
                    self._show_versions_table(document, versions, errors)
                elif kind == "versions_error":
                    if len(payload) == 3:
                        request_id, _document, exc = payload
                        if request_id != self._lower_request:
                            continue
                    else:
                        _document, exc = payload
                    self._set_lower_busy(False)
                    self._show_placeholder("读取工作版本失败：%s" % exc)
                    self.status_var.set("工作版本读取失败")
                elif kind == "workflows_done":
                    if len(payload) == 3:
                        request_id, document, workflows = payload
                        if request_id != self._lower_request:
                            continue
                    else:
                        document, workflows = payload
                    self._set_lower_busy(False)
                    self._show_workflows_table(document, workflows)
                elif kind == "workflows_error":
                    if len(payload) == 3:
                        request_id, _document, exc = payload
                        if request_id != self._lower_request:
                            continue
                    else:
                        _document, exc = payload
                    self._set_lower_busy(False)
                    self._show_placeholder("读取流程失败：%s" % exc)
                    self.status_var.set("流程读取失败")
                elif kind == "view_ready":
                    document, path = payload
                    try:
                        os.startfile(path)
                    except Exception as exc:
                        messagebox.showerror(
                            "无法打开文件",
                            "Windows 文件关联打开失败：%s\n\n文件：%s"
                            % (exc, path),
                            parent=self,
                        )
                    else:
                        self.status_var.set(
                            "已交给 Windows 文件关联打开：%s"
                            % (document.get("name") or path)
                        )
                elif kind == "view_error":
                    _document, exc = payload
                    messagebox.showerror(
                        "查看文件失败", str(exc), parent=self
                    )
                elif kind == "copy_file_ready":
                    document, path = payload
                    self.status_var.set(
                        "已复制图纸文件：%s（可在资源管理器或邮件中粘贴）"
                        % os.path.basename(path)
                    )
                    self._current_document = document
                elif kind == "copy_file_error":
                    _document, exc = payload
                    self.status_var.set("复制图纸文件失败")
                    messagebox.showerror(
                        "复制图纸失败", str(exc), parent=self
                    )
        except queue.Empty:
            pass
        except Exception as exc:
            traceback.print_exc()
            try:
                self.status_var.set("查询界面事件异常：%s" % exc)
            except tk.TclError:
                pass

    def shutdown(self):
        self._closed = True
        if self._preview_resize_after_id is not None:
            try:
                self.after_cancel(self._preview_resize_after_id)
            except tk.TclError:
                pass
            self._preview_resize_after_id = None
        if self._preview_pil_image is not None:
            try:
                self._preview_pil_image.close()
            except Exception:
                pass
            self._preview_pil_image = None
        if self._service is not None:
            service = self._service
            self._service = None
            threading.Thread(
                target=service.close,
                name="caxa-query-shutdown",
                daemon=True,
            ).start()

    def _open_export_dialog_for_current(self):
        if self._navigation is None:
            return
        part = self._navigation.get("part") or {}
        identity = str(part.get("identity") or "").strip()
        name = str(part.get("name") or "").strip()
        if identity:
            self._open_export_dialog(identity, name)

    def _open_export_dialog_for_nav(self):
        row = self._selected_nav_row()
        if not row:
            return
        identity = self._nav_row_part_identity(row)
        name = self._nav_row_part_name(row)
        if identity:
            self._open_export_dialog(identity, name)

    def _open_export_dialog(self, root_identity: str, root_name: str = ""):
        try:
            settings = self._settings()
        except QueryServiceError as exc:
            messagebox.showwarning("打包导出图纸", str(exc), parent=self)
            return
        ExportDrawingsDialog(
            self,
            self,
            root_identity=root_identity,
            root_name=root_name,
            settings=settings,
        )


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
