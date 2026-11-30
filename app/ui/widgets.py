"""Reusable Tk/ttk widget helpers."""

from __future__ import annotations

import tkinter as tk
from tkinter import ttk


class PlaceholderEntry(ttk.Entry):
    """ttk entry with a grey hint that is never stored in the bound value."""

    def __init__(
        self,
        master,
        *,
        textvariable: tk.StringVar,
        placeholder: str,
        placeholder_color: str = "#777777",
        **kwargs,
    ):
        self._value_var = textvariable
        self._display_var = tk.StringVar(master=master)
        self._placeholder = str(placeholder or "")
        self._placeholder_color = placeholder_color
        self._normal_color = ""
        self._showing_placeholder = False
        self._syncing = False
        super().__init__(master, textvariable=self._display_var, **kwargs)
        try:
            self._normal_color = str(self.cget("foreground"))
        except tk.TclError:
            self._normal_color = ""
        self.bind("<FocusIn>", self._on_focus_in, add="+")
        self.bind("<FocusOut>", self._on_focus_out, add="+")
        self._display_var.trace_add("write", self._on_display_changed)
        self._value_var.trace_add("write", self._on_value_changed)
        self._render()

    def _has_focus(self) -> bool:
        try:
            return self.focus_get() is self
        except (AttributeError, tk.TclError):
            return False

    def _show_placeholder(self):
        if not self._placeholder or self._value_var.get():
            return
        self._syncing = True
        try:
            self._display_var.set(self._placeholder)
            self.configure(foreground=self._placeholder_color)
        finally:
            self._syncing = False
        self._showing_placeholder = True

    def _show_value(self):
        value = self._value_var.get()
        self._syncing = True
        try:
            self._display_var.set(value)
            self.configure(foreground=self._normal_color)
        finally:
            self._syncing = False
        self._showing_placeholder = False

    def _render(self):
        if self._value_var.get():
            self._show_value()
        elif self._has_focus():
            self._show_value()
        else:
            self._show_placeholder()

    def _on_focus_in(self, _event=None):
        if self._showing_placeholder:
            self._show_value()

    def _on_focus_out(self, _event=None):
        if not self._value_var.get():
            self._show_placeholder()
        else:
            self._show_value()

    def _on_display_changed(self, *_args):
        if self._syncing or self._showing_placeholder:
            return
        value = self._display_var.get()
        if self._value_var.get() != value:
            self._value_var.set(value)

    def _on_value_changed(self, *_args):
        if self._syncing:
            return
        if self._value_var.get():
            self._show_value()
        elif not self._has_focus():
            self._show_placeholder()
        else:
            self._show_value()

    def get_value(self) -> str:
        return self._value_var.get()

    @property
    def placeholder_visible(self) -> bool:
        return self._showing_placeholder


def bind_zebra_and_sort(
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
