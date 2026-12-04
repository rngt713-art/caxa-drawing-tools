"""Shared constants and resource helpers for the Qt6 frontend."""

from __future__ import annotations

import os
import sys
from pathlib import Path

import drawing_bundle


LIGHT_PALETTE = {
    "workspace_bg": "#edf2f8",
    "panel_bg": "#ffffff",
    "panel_alt_bg": "#f7fafd",
    "border": "#d6e0eb",
    "input_border": "#c5d2df",
    "text_primary": "#182d44",
    "text_heading": "#142c49",
    "text_muted": "#495e74",
    "text_disabled": "#7c8e9f",
    "menu_disabled": "#8ea0b2",
    "primary": "#00668a",
    "primary_hover": "#005775",
    "primary_pressed": "#004a64",
    "primary_fg": "#ffffff",
    "primary_disabled_bg": "#d8e3ed",
    "primary_disabled_fg": "#52677d",
    "toolbar_bg": "#f2f6fa",
    "toolbar_hover": "#e3eef6",
    "toolbar_hover_border": "#9bb8d0",
    "toolbar_pressed": "#d7e6f1",
    "toolbar_disabled_bg": "#edf0f4",
    "toolbar_disabled_border": "#d7dee6",
    "active_bg": "#d8edf7",
    "active_fg": "#005775",
    "active_border": "#7fb8d4",
    "tab_bg": "#dde6f0",
    "tab_fg": "#35506b",
    "tab_hover_bg": "#e8f0f8",
    "subtab_bg": "#eef3f8",
    "input_disabled_bg": "#f4f6f9",
    "input_disabled_fg": "#6b7d8f",
    "gridline": "#eef3f8",
    "header_bg": "#e6edf5",
    "selection_bg": "#cce7f5",
    "selection_fg": "#122d46",
    "badge_info_bg": "#e6f2f8",
    "badge_info_fg": "#00668a",
    "badge_fixture_bg": "#e6f4ea",
    "badge_fixture_fg": "#1d6f42",
    "badge_warn_bg": "#fef3c7",
    "badge_warn_fg": "#92400e",
    "success": "#1d6f42",
    "warning": "#9a5b13",
    "danger": "#b42318",
    "info_blue": "#0b5ea8",
    "preview_canvas_bg": "#eef3f8",
    "tree_folder": "#52697d",
    "tree_product": "#125c78",
    "tree_part": "#245d36",
    "tree_nav_part": "#005775",
    "tree_parent": "#4d6072",
    "tree_borrow": "#9a5b13",
    "tree_cycle": "#b42318",
    "tree_muted": "#7a8794",
    "tree_highlight_bg": "#eaf5fa",
    "planned_node_fg": "#6d28d9",
    "planned_node_bg": "#f3e8ff",
    "drop_target_bg": "#d4effb",
    "drag_badge_bg": "#eef7ff",
    "drag_badge_border": "#00668a",
    "drag_badge_fg": "#17324d",
    "inline_sel_bg": "#7cc4df",
    "inline_sel_fg": "#102331",
    "scrollbar_track": "#edf2f8",
    "scrollbar_handle": "#c2d0de",
    "scrollbar_handle_hover": "#9cb2c7",
    "tooltip_bg": "#ffffff",
    "tooltip_fg": "#182d44",
    "tooltip_border": "#c5d2df",
}

DARK_PALETTE = {
    "workspace_bg": "#11161d",
    "panel_bg": "#18202a",
    "panel_alt_bg": "#1d2633",
    "border": "#2c3849",
    "input_border": "#364558",
    "text_primary": "#e2e8f0",
    "text_heading": "#f1f5f9",
    "text_muted": "#94a3b8",
    "text_disabled": "#64748b",
    "menu_disabled": "#64748b",
    "primary": "#2892b8",
    "primary_hover": "#35a3cb",
    "primary_pressed": "#1e7a9b",
    "primary_fg": "#ffffff",
    "primary_disabled_bg": "#243242",
    "primary_disabled_fg": "#64748b",
    "toolbar_bg": "#212b38",
    "toolbar_hover": "#2a3748",
    "toolbar_hover_border": "#4a617d",
    "toolbar_pressed": "#314155",
    "toolbar_disabled_bg": "#1a222c",
    "toolbar_disabled_border": "#263140",
    "active_bg": "#183e54",
    "active_fg": "#7dd3fc",
    "active_border": "#38bdf8",
    "tab_bg": "#171f29",
    "tab_fg": "#94a3b8",
    "tab_hover_bg": "#222d3b",
    "subtab_bg": "#161d26",
    "input_disabled_bg": "#141a22",
    "input_disabled_fg": "#64748b",
    "gridline": "#25303f",
    "header_bg": "#202a37",
    "selection_bg": "#1f4e6b",
    "selection_fg": "#f0f9ff",
    "badge_info_bg": "#143548",
    "badge_info_fg": "#7dd3fc",
    "badge_fixture_bg": "#133929",
    "badge_fixture_fg": "#6ee7b7",
    "badge_warn_bg": "#422a0f",
    "badge_warn_fg": "#fcd34d",
    "success": "#4ade80",
    "warning": "#fbbf24",
    "danger": "#f87171",
    "info_blue": "#60a5fa",
    "preview_canvas_bg": "#131921",
    "tree_folder": "#94a3b8",
    "tree_product": "#5eead4",
    "tree_part": "#6ee7b7",
    "tree_nav_part": "#7dd3fc",
    "tree_parent": "#9fb1c4",
    "tree_borrow": "#fbbf24",
    "tree_cycle": "#f87171",
    "tree_muted": "#7c8ea4",
    "tree_highlight_bg": "#1b3446",
    "planned_node_fg": "#c4b5fd",
    "planned_node_bg": "#2e1f4d",
    "drop_target_bg": "#1d455e",
    "drag_badge_bg": "#1d2d3d",
    "drag_badge_border": "#38bdf8",
    "drag_badge_fg": "#e2e8f0",
    "inline_sel_bg": "#2b6b8f",
    "inline_sel_fg": "#f8fafc",
    "scrollbar_track": "#141a22",
    "scrollbar_handle": "#344356",
    "scrollbar_handle_hover": "#495d75",
    "tooltip_bg": "#1f2937",
    "tooltip_fg": "#e2e8f0",
    "tooltip_border": "#38465a",
}

# Mutated in-place by set_active_palette so existing `from qt_ui import PALETTE` bindings stay live.
PALETTE = dict(LIGHT_PALETTE)
_ACTIVE_THEME = "light"


def current_theme_name() -> str:
    return _ACTIVE_THEME


def set_active_palette(theme_name: str) -> dict[str, str]:
    global _ACTIVE_THEME
    resolved = "dark" if str(theme_name or "").strip().lower() == "dark" else "light"
    _ACTIVE_THEME = resolved
    target = DARK_PALETTE if resolved == "dark" else LIGHT_PALETTE
    PALETTE.clear()
    PALETTE.update(target)
    return PALETTE

KIND_LABEL = drawing_bundle.ITEM_KIND_LABELS
LINK_TYPE_LABEL = {
    "own": "归属子件",
    "borrow": "借用",
}
SOURCE_LABEL = {
    "bundle": "上传包",
    "auto": "图号",
    "manual": "人工",
    "caxa_existing": "CAXA已有",
}
UPLOAD_COLUMN = "upload"
UPGRADE_ONLY_COLUMN = "upgrade_only"


def resource_path(relative_path: str) -> str:
    """Resolve bundled or repository-local app resource path."""
    base = getattr(sys, "_MEIPASS", None)
    if base:
        return os.path.join(base, relative_path)
    app_dir = Path(__file__).resolve().parents[1]
    return os.path.join(str(app_dir), relative_path)
