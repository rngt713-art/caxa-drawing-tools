"""Independent read-only drawing and assembly query tab."""

from __future__ import annotations

import os
import queue
import threading
import tkinter as tk
import traceback
from tkinter import messagebox, ttk

import config
import clipboard_files
import query_logic
from query_service import (
    CaxaQueryService,
    QueryServiceError,
    fixture_root,
    fixture_settings,
)


def choose_part_search_result(parent, query_text, matches):
    dialog = tk.Toplevel(parent)
    dialog.title("选择查询结果（%d 项）" % len(matches))
    dialog.transient(parent.winfo_toplevel())
    dialog.grab_set()
    dialog.resizable(True, True)
    try:
        dialog.attributes("-topmost", True)
    except tk.TclError:
        pass

    frame = ttk.Frame(dialog, padding=12, style="Panel.TFrame")
    frame.pack(fill="both", expand=True)
    frame.columnconfigure(0, weight=1)
    frame.rowconfigure(1, weight=1)
    ttk.Label(
        frame,
        text="查询“%s”匹配到多个零件，请选择要查看的原件。" % query_text,
        style="Panel.TLabel",
    ).grid(row=0, column=0, columnspan=2, sticky="w", pady=(0, 8))

    tree = ttk.Treeview(
        frame,
        columns=("index", "name", "identity"),
        show="headings",
        selectmode="browse",
        style="Drawings.Treeview",
        height=min(20, max(8, len(matches))),
    )
    for column, title, width, stretch in (
        ("index", "序号", 50, False),
        ("name", "名称", 220, True),
        ("identity", "代号", 230, True),
    ):
        tree.heading(column, text=title)
        tree.column(
            column,
            width=width,
            minwidth=50,
            stretch=stretch,
        )
    for index, match in enumerate(matches, 1):
        tree.insert(
            "",
            "end",
            iid=str(index),
            values=(
                index,
                match.get("name") or "",
                match.get("identity") or "",
            ),
        )
    y_scroll = ttk.Scrollbar(
        frame, orient="vertical", command=tree.yview
    )
    tree.configure(yscrollcommand=y_scroll.set)
    tree.grid(row=1, column=0, sticky="nsew")
    y_scroll.grid(row=1, column=1, sticky="ns")
    children = tree.get_children()
    if children:
        tree.selection_set(children[0])
        tree.focus(children[0])

    result = {"identity": ""}
    button_row = ttk.Frame(frame, style="Panel.TFrame")
    button_row.grid(
        row=2, column=0, columnspan=2, sticky="e", pady=(10, 0)
    )

    def choose(_event=None):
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
    dialog.protocol("WM_DELETE_WINDOW", dialog.destroy)
    dialog.update_idletasks()
    try:
        parent.upload_app._center_dialog_on_parent(dialog)
    except (AttributeError, tk.TclError):
        pass
    try:
        dialog.lift()
        dialog.focus_force()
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
        self._query_request = 0
        self._navigation = None
        self._nav_nodes = {}
        self._nav_request = 0
        self._documents = []
        self._document_by_tree = {}
        self._document_iids = {}
        self._current_document = None
        self._photo = None
        self._doc_trees = {}
        self._query_busy = False
        self._closed = False
        self._config = config.load()
        self._fixture_root = fixture_root()
        self._fixture_mode = self._fixture_root is not None
        self._pane_initialized = False
        self._preconnect_started_key = None
        self._build_ui()

    def _build_ui(self):
        style = ttk.Style(self)
        style.configure(
            "QuerySection.TLabel",
            background="#ffffff",
            foreground="#142c49",
            font=("Segoe UI", 10, "bold"),
        )
        self.columnconfigure(0, weight=1)
        self.rowconfigure(2, weight=1)

        query_bar = ttk.Frame(
            self, style="Panel.TFrame", padding=(10, 8)
        )
        query_bar.grid(row=0, column=0, sticky="ew", pady=(0, 7))
        query_bar.columnconfigure(1, weight=1)
        ttk.Label(
            query_bar, text="Part 图号", style="Panel.TLabel"
        ).grid(
            row=0, column=0, sticky="w", padx=(0, 8)
        )
        self.identity_var = tk.StringVar()
        self.identity_entry = ttk.Entry(
            query_bar, textvariable=self.identity_var
        )
        self.identity_entry.grid(row=0, column=1, sticky="ew")
        self.identity_entry.bind("<Return>", lambda _event: self.search())
        self.search_button = ttk.Button(
            query_bar,
            text="查询",
            command=self.search,
            style="Upload.TButton",
        )
        self.search_button.grid(row=0, column=2, padx=(8, 0))
        self.settings_button = ttk.Button(
            query_bar,
            text="连接配置",
            command=self._toggle_settings,
            style="Toolbar.TButton",
        )
        self.settings_button.grid(row=0, column=3, padx=(6, 0))
        self.reuse_var = tk.BooleanVar(
            value=bool(
                self._config.get("query_reuse_upload_config", True)
            )
        )
        self.reuse_check = ttk.Checkbutton(
            query_bar,
            text="复用上传页配置",
            variable=self.reuse_var,
            command=self._refresh_config_mode,
            style="Panel.TCheckbutton",
        )
        self.reuse_check.grid(row=0, column=4, padx=(10, 0))

        self.config_frame = ttk.Frame(
            self, padding=(10, 7), style="Panel.TFrame"
        )
        self.config_frame.grid(row=1, column=0, sticky="ew", pady=(0, 7))
        self.config_frame.columnconfigure(1, weight=1)
        self.config_frame.columnconfigure(3, weight=1)
        self.config_frame.columnconfigure(5, weight=1)
        self.reuse_summary_var = tk.StringVar()
        self.reuse_summary = ttk.Label(
            self.config_frame,
            textvariable=self.reuse_summary_var,
            style="Panel.TLabel",
        )
        self.reuse_summary.grid(
            row=0, column=0, columnspan=6, sticky="w"
        )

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
                self.config_frame, 2, "端口", self.query_port_var
            ),
            self._config_field(
                self.config_frame, 4, "用户名", self.query_user_var
            ),
            self._config_field(
                self.config_frame,
                6,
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
        self.save_query_config_button.grid(
            row=1, column=7, sticky="e", padx=(8, 0)
        )
        self._independent_widgets = independent_widgets + [
            self.save_query_config_button
        ]

        self.main_pane = ttk.Panedwindow(self, orient="horizontal")
        self.main_pane.grid(row=2, column=0, sticky="nsew")

        left = ttk.Frame(
            self.main_pane,
            padding=(8, 8, 5, 8),
            style="Panel.TFrame",
        )
        left.columnconfigure(0, weight=1)
        left.rowconfigure(1, weight=1)
        ttk.Label(
            left,
            text="装配关系（仅直接层级）",
            style="QuerySection.TLabel",
        ).grid(
            row=0, column=0, sticky="w", pady=(0, 5)
        )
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
        self.nav_tree.column("kind", width=80, minwidth=60, stretch=False)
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
            "part", foreground="#102f4b", font=("Segoe UI", 9, "bold")
        )
        self.nav_tree.tag_configure("parent", foreground="#4d6072")
        self.nav_tree.tag_configure("child_own", foreground="#245d36")
        self.nav_tree.tag_configure("child_borrow", foreground="#8a4a13")
        self.nav_tree.bind(
            "<<TreeviewSelect>>", self._on_navigation_select
        )
        self.main_pane.add(left, weight=1)

        right = ttk.Panedwindow(self.main_pane, orient="vertical")
        self.right_vertical_pane = right
        document_frame = ttk.Frame(
            right, padding=(5, 0, 0, 0), style="Panel.TFrame"
        )
        document_frame.columnconfigure(0, weight=1)
        document_frame.rowconfigure(0, weight=1)
        self.document_notebook = ttk.Notebook(document_frame)
        self.document_notebook.grid(row=0, column=0, sticky="nsew")
        for category, label in query_logic.DOCUMENT_TABS:
            frame = ttk.Frame(
                self.document_notebook, style="Panel.TFrame"
            )
            frame.columnconfigure(0, weight=1)
            frame.rowconfigure(0, weight=1)
            tree = ttk.Treeview(
                frame,
                columns=query_logic.DOCUMENT_COLUMNS,
                show="headings",
                selectmode="browse",
                style="Drawings.Treeview",
            )
            headings = {
                "index": ("序号", 44),
                "name": ("名称", 205),
                "file_state": ("文件状态", 66),
                "file_type": ("文件类型", 66),
                "file_size": ("文件大小", 76),
                "redline": ("红线批注", 70),
                "creation_date": ("创建时间", 124),
                "creator": ("创建人", 70),
            }
            for column in query_logic.DOCUMENT_COLUMNS:
                title, width = headings[column]
                tree.heading(column, text=title)
                tree.column(
                    column,
                    width=width,
                    minwidth=min(width, 60),
                    stretch=column == "name",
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

        lower = ttk.Frame(
            right,
            padding=(5, 7, 0, 0),
            style="Panel.TFrame",
        )
        lower.columnconfigure(0, weight=1)
        lower.rowconfigure(1, weight=1)
        self.lower_title_var = tk.StringVar(value="预览")
        ttk.Label(
            lower,
            textvariable=self.lower_title_var,
            style="QuerySection.TLabel",
        ).grid(row=0, column=0, sticky="w", pady=(0, 5))
        self.lower_content = ttk.Frame(lower, style="Panel.TFrame")
        self.lower_content.grid(row=1, column=0, sticky="nsew")
        self.lower_content.columnconfigure(0, weight=1)
        self.lower_content.rowconfigure(0, weight=1)
        right.add(lower, weight=2)
        self.main_pane.add(right, weight=3)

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

        self._refresh_config_mode()
        self._show_placeholder("输入完整图号后查询")
        self.after_idle(self._set_initial_pane_split)

    def _set_initial_pane_split(self):
        if self._pane_initialized:
            return
        try:
            height = self.right_vertical_pane.winfo_height()
            if height < 240:
                return
            lower_minimum = 260
            target = max(
                150,
                min(height - lower_minimum, int(height * 0.38)),
            )
            self.right_vertical_pane.sashpos(0, target)
            self._pane_initialized = True
        except tk.TclError:
            pass

    def _config_field(self, parent, column, label, variable, show=""):
        frame = ttk.Frame(parent, style="Panel.TFrame")
        frame.grid(row=0, column=column, columnspan=2, sticky="ew", padx=(0, 8))
        frame.columnconfigure(0, weight=1)
        ttk.Label(
            frame, text=label, style="Panel.TLabel"
        ).grid(row=0, column=0, sticky="w")
        entry = ttk.Entry(frame, textvariable=variable, show=show)
        entry.grid(row=1, column=0, sticky="ew")
        frame._entry = entry
        return frame

    def _toggle_settings(self):
        if self.config_frame.winfo_manager():
            self.config_frame.grid_remove()
            self.settings_button.configure(text="连接配置")
        else:
            self.config_frame.grid()
            self.settings_button.configure(text="收起连接配置")
            self._refresh_config_mode()

    def _refresh_config_mode(self):
        if self._fixture_mode:
            self.config_frame.grid()
            self.settings_button.configure(
                text="离线夹具", state="disabled"
            )
            self.reuse_check.configure(
                text="离线夹具模式",
                state="disabled",
            )
            self.reuse_summary_var.set(
                "离线夹具：%s" % self._fixture_root
            )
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
        if not reuse and not self.config_frame.winfo_manager():
            self.config_frame.grid()
            self.settings_button.configure(text="收起连接配置")
        if reuse:
            try:
                summary = "%s:%s / %s" % (
                    self.upload_app.ip_var.get().strip() or "未填写服务器",
                    self.upload_app.port_var.get().strip() or "8900",
                    self.upload_app.user_var.get().strip() or "未填写用户名",
                )
            except (AttributeError, tk.TclError):
                summary = "使用上传页 CAXA 配置"
            self.reuse_summary_var.set("共用上传页：" + summary)
            self.reuse_summary.grid()
            self.save_query_config_button.grid_remove()
            for widget in self._independent_widgets:
                try:
                    if widget is not self.save_query_config_button:
                        widget.grid_remove()
                except tk.TclError:
                    pass
        else:
            self.reuse_summary.grid_remove()
            independent = [
                widget
                for widget in self._independent_widgets
                if widget is not self.save_query_config_button
            ]
            for widget in independent:
                widget.grid()
            self.save_query_config_button.grid()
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

    def search(self):
        self._refresh_config_mode()
        query_text = self.identity_var.get().strip()
        if not query_text:
            messagebox.showwarning(
                "图纸查询",
                "请输入图号、图纸文件名或名称片段。",
                parent=self,
            )
            return
        try:
            settings = self._settings()
        except QueryServiceError as exc:
            messagebox.showwarning("图纸查询", str(exc), parent=self)
            return
        self._query_request += 1
        self._nav_request += 1
        self._preview_request += 1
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
            args=(request_id, query_text, settings),
            daemon=True,
        ).start()

    def _search_worker(self, request_id, query_text, settings):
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
                        (request_id, query_text, matches),
                    )
                )
                return
            identity = matches[0]["identity"]
            navigation = service.navigate(identity)
            documents = service.documents(navigation["part"]["object_id"])
            self._events.put(
                ("search_done", (request_id, identity, navigation, documents))
            )
        except Exception as exc:
            self._events.put(
                ("search_error", (request_id, query_text, exc))
            )

    def _on_search_choices(self, payload):
        request_id, query_text, matches = payload
        if request_id != self._query_request:
            return
        self._set_query_busy(False)
        selected = choose_part_search_result(
            self,
            query_text,
            matches,
        )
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
            args=(request_id, selected),
            daemon=True,
        ).start()

    def _load_search_identity_worker(self, request_id, identity):
        try:
            service = self._service_instance()
            navigation = service.navigate(identity)
            documents = service.documents(navigation["part"]["object_id"])
            self._events.put(
                ("search_done", (request_id, identity, navigation, documents))
            )
        except Exception as exc:
            self._events.put(
                ("search_error", (request_id, identity, exc))
            )

    def _on_search_done(self, payload):
        request_id, identity, navigation, documents = payload
        if request_id != self._query_request:
            return
        self._navigation = navigation
        self._documents = documents
        self._set_query_busy(False)
        self._fill_navigation(navigation)
        self._fill_documents(documents)
        self.after_idle(self._set_initial_pane_split)
        part = navigation["part"]
        self.status_var.set(
            "查询完成：%s %s；%d 个文档，%d 个直接子项。%s"
            % (
                part.get("identity") or identity,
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
            self._preview_document(first_document)
        else:
            self._show_placeholder("该原件没有可显示的文档。")
        if any(not document.get("file_size") for document in documents):
            self.status_var.set(
                "查询完成，正在后台补齐文档当前版本文件大小…"
            )
            threading.Thread(
                target=self._document_sizes_worker,
                args=(self._query_request, list(documents)),
                daemon=True,
            ).start()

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
        for row in query_logic.build_navigation_rows(navigation):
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
            self._show_property_table(
                "目录属性 · " + str(data.get("path") or ""),
                [
                    ("类型", "ProductFolder"),
                    ("路径", data.get("path") or ""),
                ],
            )
            return
        if kind == "product":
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

        self._preview_request += 1
        self._current_document = None
        if (
            self._navigation is not None
            and int(self._navigation["part"].get("object_id") or 0)
            == part_id
        ):
            self._show_part_properties(self._navigation)
            return

        self._nav_request += 1
        request_id = self._nav_request
        self.status_var.set("正在读取 %s 的零件属性与文档…" % identity)
        self._show_placeholder("正在读取所选零件属性与文档…")
        threading.Thread(
            target=self._nav_part_worker,
            args=(request_id, identity),
            daemon=True,
        ).start()

    def _nav_part_worker(self, request_id, identity):
        try:
            service = self._service_instance()
            navigation = service.navigate(identity)
            documents = service.documents(
                navigation["part"]["object_id"]
            )
            self._events.put(
                (
                    "nav_part_done",
                    (request_id, identity, navigation, documents),
                )
            )
        except Exception as exc:
            self._events.put(
                ("nav_part_error", (request_id, identity, exc))
            )

    def _on_nav_part_done(self, payload):
        request_id, identity, navigation, documents = payload
        if request_id != self._nav_request:
            return
        self._navigation = navigation
        self._documents = documents
        self._fill_documents(documents)
        self._show_part_properties(navigation)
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
                args=(self._query_request, list(documents)),
                daemon=True,
            ).start()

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
        own_children = sum(
            not bool(child.get("reference")) for child in children
        )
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
            style="Drawings.Treeview",
        )
        tree.heading("property", text="属性")
        tree.heading("value", text="值")
        tree.column("property", width=120, minwidth=90, stretch=False)
        tree.column("value", width=500, minwidth=240, stretch=True)
        for index, (name, value) in enumerate(rows):
            tree.insert(
                "",
                "end",
                iid=str(index),
                values=(name, value if value not in (None, "") else "-"),
            )
        y_scroll = ttk.Scrollbar(
            self.lower_content, orient="vertical", command=tree.yview
        )
        tree.configure(yscrollcommand=y_scroll.set)
        tree.grid(row=0, column=0, sticky="nsew")
        y_scroll.grid(row=0, column=1, sticky="ns")

    def _fill_documents(self, documents):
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

    def _document_sizes_worker(self, request_id, documents):
        service = self._service_instance()
        for document in documents:
            if (
                self._closed
                or request_id != self._query_request
            ):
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
                        request_id,
                        int(document.get("class_id") or 0),
                        int(document.get("object_id") or 0),
                        size,
                    ),
                )
            )

    def _apply_document_size(self, payload):
        request_id, class_id, object_id, size = payload
        if request_id != self._query_request:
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
        self._preview_document(document)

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
        try:
            self.document_menu.tk_popup(event.x_root, event.y_root)
        finally:
            self.document_menu.grab_release()

    def _document_action(self, action):
        document = self._current_document
        if document is None:
            document = self._document_from_event()
        if document is None:
            messagebox.showwarning(
                "图纸查询", "请先选择一条文档。", parent=self
            )
            return
        self._current_document = document
        if action == "view":
            self._view_document(document)
        elif action == "versions":
            self._show_versions(document)
        elif action == "workflows":
            self._show_workflows(document)

    def _copy_selected_document(self, _event=None):
        document = self._document_from_event()
        if document is None:
            document = self._current_document
        if document is None:
            return "break"
        if not document:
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

    def _copy_file_worker(self, document):
        try:
            path = self._service_instance().download_version(document)
            clipboard_files.set_file_clipboard([path])
            self._events.put(("copy_file_ready", (document, path)))
        except Exception as exc:
            self._events.put(("copy_file_error", (document, exc)))

    def _preview_document(self, document):
        self._current_document = document
        if not query_logic.is_pdf_document(document):
            self._show_placeholder(
                "当前文件不是 PDF，无法嵌入预览。\n"
                "请右键选择“查看”，由 Windows 文件关联打开。"
            )
            return
        self._preview_request += 1
        request_id = self._preview_request
        self.lower_title_var.set("预览 · " + (document.get("name") or ""))
        self._show_placeholder("正在下载 PDF 并渲染第一页…")
        threading.Thread(
            target=self._preview_worker,
            args=(request_id, document),
            daemon=True,
        ).start()

    def _preview_worker(self, request_id, document):
        try:
            service = self._service_instance()
            pdf_path = service.download_version(document)
            preview_path = service.render_pdf_preview(pdf_path)
            self._events.put(
                (
                    "preview_done",
                    (request_id, document, pdf_path, preview_path),
                )
            )
        except Exception as exc:
            self._events.put(("preview_error", (request_id, document, exc)))

    def _show_versions(self, document):
        if self._navigation is None:
            return
        part_id = int(self._navigation["part"]["object_id"])
        self.lower_title_var.set(
            "工作版本 · " + (document.get("name") or "")
        )
        self._show_placeholder("正在读取版本历史并下载各版本文件…")
        threading.Thread(
            target=self._versions_worker,
            args=(part_id, document),
            daemon=True,
        ).start()

    def _versions_worker(self, part_id, document):
        try:
            versions, errors = self._service_instance().work_versions(
                part_id, document
            )
            self._events.put(("versions_done", (document, versions, errors)))
        except Exception as exc:
            self._events.put(("versions_error", (document, exc)))

    def _show_workflows(self, document):
        self.lower_title_var.set(
            "流程 · " + (document.get("name") or "")
        )
        self._show_placeholder("正在反查 DocumentOfWFInstance…")
        threading.Thread(
            target=self._workflows_worker,
            args=(document,),
            daemon=True,
        ).start()

    def _workflows_worker(self, document):
        try:
            workflows = self._service_instance().workflows(document)
            self._events.put(("workflows_done", (document, workflows)))
        except Exception as exc:
            self._events.put(("workflows_error", (document, exc)))

    def _view_document(self, document):
        self.status_var.set(
            "正在下载供外部查看：%s…" % (document.get("name") or "")
        )
        threading.Thread(
            target=self._view_worker,
            args=(document,),
            daemon=True,
        ).start()

    def _view_worker(self, document):
        try:
            path = self._service_instance().download_version(document)
            self._events.put(("view_ready", (document, path)))
        except Exception as exc:
            self._events.put(("view_error", (document, exc)))

    def _clear_lower(self):
        for child in self.lower_content.winfo_children():
            child.destroy()
        self._photo = None

    def _show_placeholder(self, message):
        self._clear_lower()
        ttk.Label(
            self.lower_content,
            text=message,
            justify="center",
            anchor="center",
            wraplength=680,
            style="Panel.TLabel",
        ).grid(row=0, column=0, sticky="nsew", padx=16, pady=16)

    def _show_preview_image(self, preview_path, document):
        self._clear_lower()
        try:
            from PIL import Image, ImageTk

            image = Image.open(preview_path)
            max_width = max(540, self.lower_content.winfo_width() - 30)
            max_height = max(260, self.lower_content.winfo_height() - 30)
            image.thumbnail((max_width, max_height), Image.Resampling.LANCZOS)
            photo = ImageTk.PhotoImage(image)
            label = ttk.Label(
                self.lower_content,
                image=photo,
                style="Panel.TLabel",
            )
            label.grid(row=0, column=0)
            self._photo = photo
        except Exception:
            try:
                photo = tk.PhotoImage(file=preview_path)
                label = ttk.Label(
                    self.lower_content,
                    image=photo,
                    style="Panel.TLabel",
                )
                label.grid(row=0, column=0)
                self._photo = photo
            except Exception as exc:
                self._show_placeholder("PDF 预览载入失败：%s" % exc)
                return
        self.lower_title_var.set(
            "预览（PDF 第一页）· " + (document.get("name") or "")
        )
        self.status_var.set("PDF 第一页预览已载入。")

    def _show_versions_table(self, document, versions, errors):
        self._clear_lower()
        tree = ttk.Treeview(
            self.lower_content,
            columns=query_logic.VERSION_COLUMNS,
            show="headings",
            style="Drawings.Treeview",
        )
        headings = {
            "index": ("序号", 44),
            "iterator_no": ("版本/版次号", 78),
            "creator": ("创建人", 70),
            "creation_date": ("创建时间", 122),
            "description": ("描述", 170),
            "file_size": ("文件大小", 74),
            "baseline": ("基线", 64),
        }
        for column in query_logic.VERSION_COLUMNS:
            title, width = headings[column]
            tree.heading(column, text=title)
            tree.column(
                column,
                width=width,
                stretch=column == "description",
            )
        for index, row in enumerate(versions, 1):
            tree.insert(
                "",
                "end",
                values=(
                    index,
                    row.get("iterator_no") or "",
                    row.get("creator") or "",
                    row.get("creation_date") or "",
                    row.get("description") or "",
                    query_logic.format_file_size(row.get("file_size")),
                    row.get("baseline") or "",
                ),
            )
        y_scroll = ttk.Scrollbar(
            self.lower_content, orient="vertical", command=tree.yview
        )
        tree.configure(yscrollcommand=y_scroll.set)
        tree.grid(row=0, column=0, sticky="nsew")
        y_scroll.grid(row=0, column=1, sticky="ns")
        self.lower_title_var.set(
            "工作版本 · " + (document.get("name") or "")
        )
        status = "工作版本读取完成：%d 个版本。" % len(versions)
        if errors:
            status += " 有 %d 个版本文件未能下载，大小留空。" % len(errors)
        self.status_var.set(status)

    def _show_workflows_table(self, document, workflows):
        self._clear_lower()
        tree = ttk.Treeview(
            self.lower_content,
            columns=query_logic.WORKFLOW_COLUMNS,
            show="headings",
            style="Drawings.Treeview",
        )
        headings = {
            "index": ("序号", 44),
            "name": ("名称", 145),
            "description": ("描述", 170),
            "state": ("状态", 82),
            "creator": ("创建人", 70),
            "creation_date": ("创建时间", 122),
            "template": ("模板", 76),
        }
        for column in query_logic.WORKFLOW_COLUMNS:
            title, width = headings[column]
            tree.heading(column, text=title)
            tree.column(
                column,
                width=width,
                stretch=column in ("name", "description"),
            )
        for index, row in enumerate(workflows, 1):
            name = row.get("name") or row.get("process_instance_id") or ""
            tree.insert(
                "",
                "end",
                values=(
                    index,
                    name,
                    row.get("description") or "",
                    row.get("state") or "",
                    row.get("creator") or "",
                    row.get("creation_date") or "",
                    row.get("template") or "",
                ),
            )
        y_scroll = ttk.Scrollbar(
            self.lower_content, orient="vertical", command=tree.yview
        )
        tree.configure(yscrollcommand=y_scroll.set)
        tree.grid(row=0, column=0, sticky="nsew")
        y_scroll.grid(row=0, column=1, sticky="ns")
        self.lower_title_var.set(
            "流程 · " + (document.get("name") or "")
        )
        self.status_var.set("流程读取完成：%d 个流程实例。" % len(workflows))

    def _set_query_busy(self, busy):
        self._query_busy = bool(busy)
        self._set_query_controls()

    def _set_query_controls(self):
        state = "disabled" if self._query_busy else "normal"
        for widget in (
            self.identity_entry,
            self.search_button,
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
            if not self._query_busy and not self.reuse_var.get()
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
                        self.status_var.set(
                            "已预连接 CAXA，可开始只读查询。"
                        )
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
                    self._show_placeholder(
                        "读取所选零件属性失败：%s" % exc
                    )
                    self.status_var.set(
                        "读取所选零件失败：%s" % identity
                    )
                elif kind == "preview_done":
                    request_id, document, _pdf_path, preview_path = payload
                    if request_id == self._preview_request:
                        self._show_preview_image(preview_path, document)
                elif kind == "preview_error":
                    request_id, document, exc = payload
                    if request_id == self._preview_request:
                        self._show_placeholder(
                            "PDF 预览失败：%s\n可右键选择“查看”。" % exc
                        )
                        self.status_var.set(
                            "预览失败：%s" % (document.get("name") or "")
                        )
                elif kind == "document_size":
                    self._apply_document_size(payload)
                elif kind == "versions_done":
                    document, versions, errors = payload
                    self._show_versions_table(document, versions, errors)
                elif kind == "versions_error":
                    _document, exc = payload
                    self._show_placeholder("读取工作版本失败：%s" % exc)
                    self.status_var.set("工作版本读取失败")
                elif kind == "workflows_done":
                    document, workflows = payload
                    self._show_workflows_table(document, workflows)
                elif kind == "workflows_error":
                    _document, exc = payload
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
        if self._service is not None:
            service = self._service
            self._service = None
            threading.Thread(
                target=service.close,
                name="caxa-query-shutdown",
                daemon=True,
            ).start()
