"""Shared UI package for the CAXA drawing uploader and read-only query view."""

from __future__ import annotations

import sys

import drawing_bundle

KIND_LABEL = drawing_bundle.ITEM_KIND_LABELS
KIND_VALUE = {label: kind for kind, label in KIND_LABEL.items()}
LINK_TYPE_LABEL = {"own": "归属", "borrow": "借用"}

SOURCE_LABEL = {
    "drag": "本批拖拽",
    "code_prefix": "图号自动匹配",
    "manual": "手工指定",
    "z03_bom": "Z03明细表",
}
UPLOAD_COLUMN = "upload_sel"
UPGRADE_ONLY_COLUMN = "upgrade_only"


def resolve_upload_main_attr(name: str, fallback):
    """Resolve an attribute from ``upload_main`` when loaded as a module.

    Unit/acceptance tests patch globals directly on ``upload_main`` (for
    example ``patch.object(ui, "messagebox", ...)`` or ``patch.object(ui.tk,
    "Menu", ...)``). Looking up through ``sys.modules.get("upload_main")``
    preserves those patch points across extracted ``app/ui/`` submodules.
    """
    module = sys.modules.get("upload_main")
    if module is not None and hasattr(module, name):
        return getattr(module, name)
    return fallback
