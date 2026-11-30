"""Shared modal selection dialogs for recovery and part search."""

from __future__ import annotations

import tkinter as tk
from tkinter import messagebox, ttk

import upload_ui_logic as ui_logic
from ui import resolve_upload_main_attr
from ui.widgets import bind_zebra_and_sort


def choose_pending_recovery_action(parent, pending_tasks):
    """Show every pending operation in one window and return one batch action."""
    tk_mod = resolve_upload_main_attr("tk", tk)
    msgbox = resolve_upload_main_attr("messagebox", messagebox)
    logic = resolve_upload_main_attr("ui_logic", ui_logic)

    dialog = tk_mod.Toplevel(parent)
    dialog.title(
        "核实待定结果（%d 项）" % sum(len(rows) for _, rows in pending_tasks)
    )
    dialog.transient(parent)
    dialog.grab_set()
    dialog.resizable(True, True)

    frame = ttk.Frame(dialog, padding=12)
    frame.pack(fill="both", expand=True)
    ttk.Label(
        frame,
        text=(
            "所有待核实操作已合并到本窗口。可多选后回读 CAXA 或确认未写入；"
            "确认未写入后原操作允许重新执行。"
        ),
    ).grid(row=0, column=0, columnspan=2, sticky="w", pady=(0, 8))

    columns = ("task", "kind", "subject", "stage", "status")
    tree = ttk.Treeview(
        frame,
        columns=columns,
        show="headings",
        selectmode="extended",
        height=min(14, max(5, sum(len(rows) for _, rows in pending_tasks))),
    )
    headings = {
        "task": "任务",
        "kind": "操作",
        "subject": "业务对象",
        "stage": "阶段",
        "status": "记录状态",
    }
    widths = {
        "task": 170,
        "kind": 110,
        "subject": 220,
        "stage": 150,
        "status": 90,
    }
    for column in columns:
        tree.heading(column, text=headings[column])
        tree.column(
            column,
            width=widths[column],
            minwidth=70,
            stretch=column in ("subject", "stage"),
        )
    tree.grid(row=1, column=0, sticky="nsew")
    scroll = ttk.Scrollbar(frame, orient="vertical", command=tree.yview)
    scroll.grid(row=1, column=1, sticky="ns")
    tree.configure(yscrollcommand=scroll.set)

    detail = tk_mod.Text(frame, height=7, wrap="word")
    detail.grid(row=2, column=0, columnspan=2, sticky="nsew", pady=(8, 0))
    detail.configure(state="disabled")
    frame.rowconfigure(1, weight=1)
    frame.rowconfigure(2, weight=1)
    frame.columnconfigure(0, weight=1)

    rows = []
    for task, operations in pending_tasks:
        for operation in operations:
            iid = str(len(rows))
            rows.append((task, operation))
            tree.insert(
                "",
                "end",
                iid=iid,
                values=(
                    task.get("task_id") or "",
                    logic.recovery_kind_label(operation.get("kind")),
                    logic.recovery_operation_subject(operation),
                    logic.recovery_phase_label(
                        operation.get("kind"), operation.get("phase")
                    ),
                    operation.get("status") or "待核实",
                ),
            )

    def show_details(_event=None):
        selected = [rows[int(iid)] for iid in tree.selection()]
        lines = []
        for task, operation in selected[:8]:
            lines.append(
                "任务 %s\n%s\n错误：%s"
                % (
                    task.get("task_id") or "",
                    logic.recovery_operation_text(operation),
                    operation.get("error") or "-",
                )
            )
        if len(selected) > 8:
            lines.append("其余 %d 项请缩小选择范围查看。" % (len(selected) - 8))
        detail.configure(state="normal")
        detail.delete("1.0", "end")
        detail.insert("1.0", "\n\n".join(lines))
        detail.configure(state="disabled")

    tree.bind("<<TreeviewSelect>>", show_details)
    children = tree.get_children()
    if children:
        tree.selection_set(children)
        tree.focus(children[0])
    show_details()

    result = {"action": "cancel", "selected": []}

    def choose(action, *, all_rows=False):
        selected_ids = list(tree.get_children()) if all_rows else list(tree.selection())
        if not selected_ids:
            msgbox.showwarning(
                "待核实结果", "请先选择至少一项待核实操作。", parent=dialog
            )
            return
        result["action"] = action
        result["selected"] = [rows[int(iid)] for iid in selected_ids]
        dialog.destroy()

    buttons = ttk.Frame(frame)
    buttons.grid(row=3, column=0, columnspan=2, sticky="e", pady=(10, 0))
    ttk.Button(
        buttons,
        text="自动回读所选并确认成功",
        command=lambda: choose("verify"),
    ).pack(side="left", padx=(0, 6))
    ttk.Button(
        buttons,
        text="确认所选未写入",
        command=lambda: choose("no_write"),
    ).pack(side="left", padx=(0, 6))
    ttk.Button(
        buttons,
        text="全部确认未写入并重新上传",
        command=lambda: choose("no_write_retry", all_rows=True),
    ).pack(side="left", padx=(0, 6))
    ttk.Button(
        buttons,
        text="关闭",
        command=dialog.destroy,
    ).pack(side="left")

    dialog.protocol("WM_DELETE_WINDOW", dialog.destroy)
    dialog.update_idletasks()
    try:
        parent._center_dialog_on_parent(dialog)
    except (AttributeError, tk.TclError):
        pass
    parent.wait_window(dialog)
    return result["action"], result["selected"]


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

    bind_zebra_and_sort(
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
