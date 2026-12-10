"""Shared QTreeWidget expansion/selection presenter for design-tree panels.

Only handles tree-item expansion along a target ancestor path while preserving
already-expanded sibling branches. Does not own queries, caches, or business
overlays.
"""

from __future__ import annotations

from typing import Any, Callable

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QAbstractItemView, QTreeWidget, QTreeWidgetItem


def snapshot_expanded_node_ids(tree: QTreeWidget) -> set[str]:
    """Collect ``node_id`` values of all currently expanded tree items."""
    expanded: set[str] = set()

    def _visit(item: QTreeWidgetItem) -> None:
        row = item.data(0, Qt.ItemDataRole.UserRole)
        if item.isExpanded() and isinstance(row, dict):
            nid = str(row.get("node_id") or "")
            if nid:
                expanded.add(nid)
        for idx in range(item.childCount()):
            _visit(item.child(idx))

    for idx in range(tree.topLevelItemCount()):
        _visit(tree.topLevelItem(idx))
    return expanded


def expand_target_chain_preserving_others(
    *,
    tree: QTreeWidget,
    ancestor_rows: list[dict[str, Any]],
    target_node_id: str,
    nodes_map: dict[str, QTreeWidgetItem],
    has_real_children: Callable[[QTreeWidgetItem], bool],
    load_cached_children: Callable[[QTreeWidgetItem], bool],
    render_tree: Callable[[], None],
    item_for_row: Callable[[dict[str, Any], QTreeWidgetItem], QTreeWidgetItem | None]
    | None = None,
    find_top_level_fallback: Callable[[dict[str, Any]], QTreeWidgetItem | None]
    | None = None,
    on_parent_ready: Callable[[QTreeWidgetItem], None] | None = None,
    resolve_final_target: Callable[[], QTreeWidgetItem | None] | None = None,
    expand_target_if_has_children: bool = True,
    force_expand_target: bool = False,
) -> tuple[QTreeWidgetItem | None, dict[str, Any] | None]:
    """Expand only the chain in ``ancestor_rows`` without collapsing other branches.

    Returns ``(target_item, missing_step_row)``.
    """
    if not ancestor_rows:
        return (None, None)

    tree.blockSignals(True)
    target_item: QTreeWidgetItem | None = None
    try:
        parent_item: QTreeWidgetItem | None = None
        for row in ancestor_rows:
            cid = str(row.get("node_id") or "")
            item = nodes_map.get(cid)
            if item is None and parent_item is not None:
                if has_real_children(parent_item) and item_for_row is not None:
                    item = item_for_row(row, parent_item)
                else:
                    load_cached_children(parent_item)
                    item = nodes_map.get(cid)
            if item is None and parent_item is None and find_top_level_fallback is not None:
                item = find_top_level_fallback(row)
            if item is None:
                render_tree()
                item = nodes_map.get(cid)
            if item is None:
                return (None, row)

            if not has_real_children(item):
                has_cached = load_cached_children(item)
            else:
                has_cached = True
                if on_parent_ready is not None:
                    on_parent_ready(item)

            if (
                cid != target_node_id
                or force_expand_target
                or (expand_target_if_has_children and has_cached)
            ):
                item.setExpanded(True)
            parent_item = item

        if resolve_final_target is not None:
            target_item = resolve_final_target()
        else:
            target_item = nodes_map.get(target_node_id)

        if target_item is not None:
            cur = target_item.parent()
            while cur is not None:
                cur.setExpanded(True)
                cur = cur.parent()
    finally:
        tree.blockSignals(False)

    if target_item is not None:
        tree.setCurrentItem(target_item)
        tree.scrollToItem(
            target_item,
            QAbstractItemView.ScrollHint.PositionAtCenter,
        )
    return (target_item, None)
