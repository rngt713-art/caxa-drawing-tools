"""Shared constants and resource helpers for the Qt6 frontend."""

from __future__ import annotations

import os
import sys
from pathlib import Path

import drawing_bundle


PALETTE = {
    "workspace_bg": "#edf2f8",
    "panel_bg": "#ffffff",
    "panel_alt_bg": "#f7fafd",
    "border": "#d6e0eb",
    "input_border": "#c5d2df",
    "text_primary": "#182d44",
    "text_heading": "#142c49",
    "text_muted": "#495e74",
    "primary": "#00668a",
    "primary_hover": "#005775",
    "primary_pressed": "#004a64",
    "toolbar_bg": "#f2f6fa",
    "toolbar_hover": "#e3eef6",
    "toolbar_pressed": "#d7e6f1",
    "header_bg": "#e6edf5",
    "selection_bg": "#cce7f5",
    "selection_fg": "#122d46",
    "success": "#1d6f42",
    "warning": "#9a5b13",
    "danger": "#b42318",
}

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
