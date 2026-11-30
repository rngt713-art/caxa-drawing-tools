"""Shared ttk styling and custom checkmark indicator setup."""

from __future__ import annotations

import tkinter as tk
from tkinter import ttk


def install_checkmark_style(root, style: ttk.Style):
    """Replace clam's default X checkbutton mark with a crisp checkmark."""
    try:
        scaling = float(root.tk.call("tk", "scaling"))
    except (tk.TclError, TypeError, ValueError):
        scaling = 1.0
    size = max(16, min(22, int(round(16 * max(1.0, scaling / 1.333)))))

    def _build_images_with_pil():
        from PIL import Image, ImageDraw, ImageTk

        scale = 4
        s = size * scale
        radius = max(8, s // 5)
        border_w = max(4, s // 14)
        tick_w = max(6, round(s * 0.12))
        p1 = (round(s * 0.23), round(s * 0.52))
        p2 = (round(s * 0.42), round(s * 0.72))
        p3 = (round(s * 0.78), round(s * 0.29))

        def make_box(fill, border, draw_tick):
            img = Image.new("RGBA", (s, s), (0, 0, 0, 0))
            draw = ImageDraw.Draw(img)
            draw.rounded_rectangle(
                (border_w, border_w, s - border_w - 1, s - border_w - 1),
                radius=radius,
                fill=fill,
                outline=border,
                width=border_w,
            )
            if draw_tick:
                draw.line((p1, p2, p3), fill="#ffffff", width=tick_w, joint="curve")
                cap = tick_w // 2
                for px, py in (p1, p2, p3):
                    draw.ellipse(
                        (px - cap, py - cap, px + cap, py + cap),
                        fill="#ffffff",
                    )
            resized = img.resize((size, size), Image.Resampling.LANCZOS)
            return ImageTk.PhotoImage(resized, master=root)

        return (
            make_box("#ffffff", "#8fa3b8", False),
            make_box("#f2f8fc", "#00668a", False),
            make_box("#00668a", "#00668a", True),
            make_box("#005775", "#005775", True),
            make_box("#edf0f4", "#bcc8d4", False),
            make_box("#9ab8c7", "#9ab8c7", True),
        )

    def _build_images_tk():
        def make_box(fill, border, draw_tick):
            img = tk.PhotoImage(master=root, width=size, height=size)
            rows = []
            for y in range(size):
                row = []
                for x in range(size):
                    on_edge = x in (0, size - 1) or y in (0, size - 1)
                    row.append(border if on_edge else fill)
                rows.append("{" + " ".join(row) + "}")
            img.put(" ".join(rows))
            if draw_tick:
                pts = [
                    (round(size * 0.23), round(size * 0.52)),
                    (round(size * 0.42), round(size * 0.72)),
                    (round(size * 0.78), round(size * 0.29)),
                ]
                for (x0, y0), (x1, y1) in ((pts[0], pts[1]), (pts[1], pts[2])):
                    steps = max(abs(x1 - x0), abs(y1 - y0), 1) * 2
                    for step in range(steps + 1):
                        px = round(x0 + (x1 - x0) * step / steps)
                        py = round(y0 + (y1 - y0) * step / steps)
                        for dy in (0, 1):
                            if 1 <= px < size - 1 and 1 <= py + dy < size - 1:
                                img.put("#ffffff", (px, py + dy))
            return img

        return (
            make_box("#ffffff", "#8fa3b8", False),
            make_box("#f2f8fc", "#00668a", False),
            make_box("#00668a", "#00668a", True),
            make_box("#005775", "#005775", True),
            make_box("#edf0f4", "#bcc8d4", False),
            make_box("#9ab8c7", "#9ab8c7", True),
        )

    try:
        images = _build_images_with_pil()
    except Exception:
        images = _build_images_tk()

    root._checkbutton_images = images
    (
        unchecked,
        unchecked_active,
        checked,
        checked_active,
        disabled_unchecked,
        disabled_checked,
    ) = images

    try:
        if "Checkmark.indicator" not in style.element_names():
            style.element_create(
                "Checkmark.indicator",
                "image",
                unchecked,
                ("disabled", "selected", disabled_checked),
                ("disabled", disabled_unchecked),
                ("selected", "active", checked_active),
                ("selected", checked),
                ("active", unchecked_active),
                width=size + 6,
                sticky="w",
            )
        layout = [
            (
                "Checkbutton.padding",
                {
                    "sticky": "nswe",
                    "children": [
                        ("Checkmark.indicator", {"side": "left", "sticky": ""}),
                        (
                            "Checkbutton.focus",
                            {
                                "side": "left",
                                "sticky": "w",
                                "children": [
                                    ("Checkbutton.label", {"sticky": "nswe"}),
                                ],
                            },
                        ),
                    ],
                },
            )
        ]
        style.layout("TCheckbutton", layout)
        style.layout("Panel.TCheckbutton", layout)
    except tk.TclError:
        pass

    style.configure(
        "Panel.TCheckbutton",
        background="#ffffff",
        foreground="#182d44",
        indicatormargin=0,
    )
    style.map(
        "Panel.TCheckbutton",
        background=[("active", "#ffffff"), ("disabled", "#ffffff")],
        foreground=[("disabled", "#7c8e9f")],
    )
    return images


def apply_query_styles(style: ttk.Style):
    """Configure ttk styles used by the drawing query view."""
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


def apply_app_styles(root, style: ttk.Style | None = None):
    """Configure all shared ttk styles for the application."""
    if style is None:
        style = ttk.Style(root)
    style.theme_use("clam")
    style.configure("Workspace.TFrame", background="#edf2f8")
    style.configure("Panel.TFrame", background="#ffffff")
    style.configure("Panel.TLabel", background="#ffffff", foreground="#182d44")
    style.configure(
        "Title.TLabel",
        background="#ffffff",
        foreground="#142c49",
        font=("Segoe UI", 16, "bold"),
    )
    style.configure("Source.TLabel", background="#ffffff", foreground="#495e74")
    style.configure(
        "Toolbar.TButton",
        padding=(10, 6),
        foreground="#182d44",
        background="#f2f6fa",
        bordercolor="#c5d2df",
        lightcolor="#f2f6fa",
        darkcolor="#f2f6fa",
    )
    style.map(
        "Toolbar.TButton",
        background=[
            ("disabled", "#edf0f4"),
            ("pressed", "#d7e6f1"),
            ("active", "#e3eef6"),
        ],
        foreground=[("disabled", "#52677d")],
    )
    style.configure(
        "Upload.TButton",
        padding=(14, 6),
        foreground="#ffffff",
        background="#00668a",
        bordercolor="#00668a",
        lightcolor="#00668a",
        darkcolor="#00668a",
    )
    style.map(
        "Upload.TButton",
        background=[
            ("disabled", "#d8e3ed"),
            ("pressed", "#004a64"),
            ("active", "#005775"),
        ],
        foreground=[("disabled", "#52677d"), ("!disabled", "#ffffff")],
    )
    style.configure("Panel.TCheckbutton", background="#ffffff")
    images = install_checkmark_style(root, style)
    style.configure(
        "Drawings.Treeview",
        background="#ffffff",
        fieldbackground="#ffffff",
        foreground="#182d44",
        rowheight=28,
    )
    style.configure(
        "Drawings.Treeview.Heading",
        background="#e6edf5",
        foreground="#182d44",
        padding=(6, 5),
        bordercolor="#c5d2df",
        lightcolor="#e6edf5",
        darkcolor="#e6edf5",
    )
    style.map(
        "Drawings.Treeview",
        background=[("selected", "#cce7f5")],
        foreground=[("selected", "#122d46")],
    )
    style.configure(
        "TNotebook",
        background="#edf2f8",
        borderwidth=0,
        tabmargins=(12, 8, 12, 0),
    )
    style.configure(
        "TNotebook.Tab",
        padding=(18, 7),
        background="#dde6f0",
        foreground="#35506b",
        bordercolor="#c5d2df",
        lightcolor="#dde6f0",
        darkcolor="#dde6f0",
        font=("Segoe UI", 10),
    )
    style.map(
        "TNotebook.Tab",
        background=[("selected", "#ffffff"), ("active", "#e8f0f8")],
        foreground=[("selected", "#00668a"), ("active", "#142c49")],
        expand=[("selected", (1, 2, 1, 0))],
    )
    style.configure("TPanedwindow", background="#edf2f8")
    style.configure("Sash", sashthickness=6, gripcount=8, sashrelief="flat")
    style.configure(
        "Horizontal.TProgressbar",
        troughcolor="#e6edf5",
        background="#00668a",
        bordercolor="#c5d2df",
        lightcolor="#00668a",
        darkcolor="#00668a",
    )
    apply_query_styles(style)
    return images
