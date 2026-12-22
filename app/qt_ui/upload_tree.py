"""Qt6 drawing hierarchy tree with drag-and-drop, inline edit, and context menu."""

from __future__ import annotations

import json

import drawing_bundle
import upload_ui_logic as ui_logic
from PySide6.QtCore import QEvent, QMimeData, QRect, Qt, Signal
from PySide6.QtGui import QBrush, QColor, QDrag, QFont, QPainter, QPainterPath, QPen, QPixmap
from PySide6.QtWidgets import (
    QAbstractItemView,
    QHeaderView,
    QLineEdit,
    QMenu,
    QTreeWidget,
    QTreeWidgetItem,
)

from qt_ui import KIND_LABEL, LINK_TYPE_LABEL, PALETTE, SOURCE_LABEL
from upload_core import collect_machine_targets

COL_CODE = 0
COL_NAME = 1
COL_KIND = 2
COL_RELATION = 3
COL_SOURCE = 4
COL_PARENT = 5
COL_UPGRADE_ONLY = 6
COL_STATUS = 7
COL_TARGET = 8
COL_UPLOAD = 9

HEADERS = [
    "图号 / 产品目录",
    "名称",
    "文件/类型",
    "关系",
    "来源",
    "预计挂接上级",
    "只升版",
    "状态",
    "文件名/目标",
    "上传",
]

COLUMN_WIDTHS = {
    COL_CODE: 210,
    COL_NAME: 130,
    COL_KIND: 110,
    COL_RELATION: 140,
    COL_SOURCE: 95,
    COL_PARENT: 230,
    COL_UPGRADE_ONLY: 104,
    COL_STATUS: 105,
    COL_TARGET: 220,
    COL_UPLOAD: 64,
}

NODE_DATA_ROLE = Qt.ItemDataRole.UserRole + 1
INTERNAL_ROW_MIME = "application/x-caxa-upload-rows"

RELATION_SOURCE_LABELS = {
    **SOURCE_LABEL,
    "drag": "本批拖拽",
    "code_prefix": "图号自动匹配",
    "z03_bom": "Z03明细表",
}


def series_product_items(items: list[dict], code: str) -> list[dict]:
    """Return all 03 machine drawings and 03 process docs belonging to ``code``."""
    norm_code = drawing_bundle.normalize_code(code)
    if not norm_code.startswith("03."):
        return []
    return [
        item
        for item in items
        if (
            str(item.get("kind") or "") == "machine_drawing"
            and drawing_bundle.normalize_code(item.get("code")) == norm_code
        )
        or (
            str(item.get("kind") or "") == "process_doc"
            and drawing_bundle.normalize_code(item.get("machine")) == norm_code
        )
    ]


def series_product_plan_item(items: list[dict], code: str) -> dict | None:
    """Return the preferred 03 plan item carrying product name/folder metadata."""
    members = series_product_items(items, code)
    drawing = next(
        (
            item
            for item in members
            if str(item.get("kind") or "") == "machine_drawing"
        ),
        None,
    )
    return drawing or (members[0] if members else None)


class UploadTreeWidget(QTreeWidget):
    """Upload plan tree supporting external OS drops, internal reparenting, and inline edit."""

    externalFilesDropped = Signal(list, str, str)
    rowsReparented = Signal(list, str)
    uploadToggled = Signal(object, bool)
    upgradeOnlyToggled = Signal(object, bool)
    inlineFilenameCommitted = Signal(object, str)
    inlineProductCommitted = Signal(str, str)
    inlineMachinePartCommitted = Signal(str, str)
    inlineSeriesCommitted = Signal(str, str)
    editItemRequested = Signal(object, str)
    addRelationRequested = Signal(str)
    toggleRelationTypeRequested = Signal(object)
    removeRelationRequested = Signal(object, str)
    undoBatchBorrowRequested = Signal(object)
    normalizeRequested = Signal()
    deleteDrawingsRequested = Signal(list)
    locateInUploadDesignTreeRequested = Signal(str)
    viewUploadedVersionRequested = Signal(object)
    viewPendingEvidenceRequested = Signal(object)
    removeExternalNodeRequested = Signal(str)
    warningRequested = Signal(str, str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._items: list[dict] = []
        self._relations: list[dict] = []
        self._external_nodes: dict[str, dict] = {}
        self._node_meta: dict[int, dict] = {}
        self._next_node_id = 0
        self._busy = False
        self._refreshing = False
        self._drop_target_item: QTreeWidgetItem | None = None
        self._inline_editor: QLineEdit | None = None
        self._inline_mode = ""
        self._inline_target: object = None
        self._committing_inline = False

        self.setColumnCount(len(HEADERS))
        self.setHeaderLabels(HEADERS)
        self.setAlternatingRowColors(True)
        self.setUniformRowHeights(False)
        self.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.setExpandsOnDoubleClick(False)
        self.setAllColumnsShowFocus(True)
        self.setDragEnabled(True)
        self.setAcceptDrops(True)
        self.setDropIndicatorShown(False)
        self.setDragDropMode(QAbstractItemView.DragDropMode.DragDrop)
        self.setDefaultDropAction(Qt.DropAction.CopyAction)

        header = self.header()
        header.setStretchLastSection(False)
        for col, width in COLUMN_WIDTHS.items():
            header.setSectionResizeMode(col, QHeaderView.ResizeMode.Interactive)
            self.setColumnWidth(col, width)

        self.itemChanged.connect(self._on_item_changed)

    # ------------------------------------------------------------------
    # State helpers
    # ------------------------------------------------------------------

    def set_busy(self, busy: bool) -> None:
        self._busy = bool(busy)
        if self._busy:
            self._close_inline_editor()
            self.set_drop_target_item(None)
        self.setSelectionMode(
            QAbstractItemView.SelectionMode.NoSelection
            if self._busy
            else QAbstractItemView.SelectionMode.ExtendedSelection
        )
        self.setDragEnabled(not self._busy)
        self.setAcceptDrops(not self._busy)

    def _set_node_meta(self, tree_item: QTreeWidgetItem, meta: dict) -> None:
        self._next_node_id += 1
        node_id = self._next_node_id
        self._node_meta[node_id] = meta
        tree_item.setData(COL_CODE, NODE_DATA_ROLE, node_id)

    def node_meta(self, tree_item: QTreeWidgetItem | None) -> dict:
        if tree_item is None:
            return {}
        try:
            node_id = tree_item.data(COL_CODE, NODE_DATA_ROLE)
        except RuntimeError:
            return {}
        if isinstance(node_id, int):
            return self._node_meta.get(node_id, {})
        return {}

    def selected_drawing_items(self) -> list[dict]:
        selected: list[dict] = []
        seen_ids: set[int] = set()
        for tree_item in self.selectedItems():
            item_dict = self.node_meta(tree_item).get("item")
            if item_dict is not None and id(item_dict) not in seen_ids:
                seen_ids.add(id(item_dict))
                selected.append(item_dict)
        return selected

    def selected_relation(self) -> dict | None:
        for tree_item in self.selectedItems():
            relation = self.node_meta(tree_item).get("relation")
            if relation is not None:
                return relation
        return self.node_meta(self.currentItem()).get("relation")

    def selected_code(self) -> str:
        items = self.selectedItems()
        target = items[0] if items else self.currentItem()
        return str(self.node_meta(target).get("code") or "")

    def find_tree_items(
        self,
        *,
        code: str = "",
        product_code: str = "",
        machine_code: str = "",
        series_path: str = "",
    ) -> list[QTreeWidgetItem]:
        """Find tree rows matching a code, product, machine, or series path."""
        matches: list[QTreeWidgetItem] = []

        def walk(node: QTreeWidgetItem) -> None:
            meta = self.node_meta(node)
            if code and meta.get("code") == code:
                matches.append(node)
            elif product_code and meta.get("product_code") == product_code:
                matches.append(node)
            elif machine_code and meta.get("machine_code") == machine_code:
                matches.append(node)
            elif series_path and meta.get("series_path") == series_path:
                matches.append(node)
            for idx in range(node.childCount()):
                walk(node.child(idx))

        for i in range(self.topLevelItemCount()):
            walk(self.topLevelItem(i))
        return matches

    def select_machine_code(self, code: str, *, target: str = "product") -> None:
        norm_code = drawing_bundle.normalize_code(code)
        if not norm_code:
            return
        if target == "machine":
            candidates = self.find_tree_items(machine_code=norm_code)
        else:
            candidates = self.find_tree_items(product_code=norm_code)
        if not candidates:
            candidates = self.find_tree_items(code=norm_code)
        if not candidates:
            def walk_process(node: QTreeWidgetItem) -> QTreeWidgetItem | None:
                meta = self.node_meta(node)
                item = meta.get("item")
                if (
                    item is not None
                    and str(item.get("kind") or "") == "process_doc"
                    and drawing_bundle.normalize_code(item.get("machine")) == norm_code
                ):
                    return node
                for idx in range(node.childCount()):
                    found = walk_process(node.child(idx))
                    if found is not None:
                        return found
                return None

            for i in range(self.topLevelItemCount()):
                found = walk_process(self.topLevelItem(i))
                if found is not None:
                    candidates = [found]
                    break
        if candidates:
            target = candidates[0]
            self.clearSelection()
            target.setSelected(True)
            self.setCurrentItem(target)
            self.scrollToItem(target)

    # ------------------------------------------------------------------
    # Population & Refresh
    # ------------------------------------------------------------------

    def populate(
        self,
        items: list[dict],
        relations: list[dict],
        *,
        series_product_required_codes: set[str] | None = None,
        external_nodes: dict[str, dict] | None = None,
    ) -> None:
        self._items = items
        self._relations = relations
        self._external_nodes = {
            drawing_bundle.normalize_code(k): dict(v)
            for k, v in (external_nodes or {}).items()
            if drawing_bundle.normalize_code(k) and isinstance(v, dict)
        }
        required_codes = set(series_product_required_codes or ())

        selected_codes: set[str] = set()
        selected_products: set[str] = set()
        selected_machines: set[str] = set()
        for tw_item in self.selectedItems():
            meta = self.node_meta(tw_item)
            if meta.get("product_code"):
                selected_products.add(meta["product_code"])
            if meta.get("machine_code"):
                selected_machines.add(meta["machine_code"])
            elif meta.get("code"):
                selected_codes.add(meta["code"])

        collapsed_codes: set[str] = set()

        def collect_collapsed(node: QTreeWidgetItem) -> None:
            meta = self.node_meta(node)
            code = meta.get("code")
            if node.parent() is not None and code and not node.isExpanded():
                collapsed_codes.add(code)
            for idx in range(node.childCount()):
                collect_collapsed(node.child(idx))

        for i in range(self.topLevelItemCount()):
            collect_collapsed(self.topLevelItem(i))

        self._close_inline_editor()
        self._drop_target_item = None
        self._refreshing = True
        try:
            self._node_meta.clear()
            self._next_node_id = 0
            self.clear()

            batch: dict[str, dict] = {}
            item_diagnostics: dict[int, tuple[list[str], list[str]]] = {}
            for item in items:
                problems = drawing_bundle.item_problems(item, check_content=False)
                warnings = drawing_bundle.filename_warnings(item)
                item["filename_valid"] = not problems
                item["filename_warnings"] = warnings
                if problems:
                    item["filename_error"] = "；".join(problems)
                    item["upload_sel"] = False
                    if item.get("status") in ("", "待上传", "待上传（次级条目）"):
                        item["status"] = "文件名不符合"
                else:
                    item["filename_error"] = "；".join(warnings)
                    if item.get("status") == "文件名不符合":
                        item["status"] = (
                            "待上传（次级条目）" if item.get("borrow") else "待上传"
                        )
                        item["upload_sel"] = True
                item_diagnostics[id(item)] = (problems, warnings)
                code = drawing_bundle.normalize_code(item.get("code"))
                if code:
                    batch.setdefault(code, item)

            machine_targets = {
                target["machine"]: target
                for target in collect_machine_targets(items)
                if target.get("family") == "03"
            }

            grouped: dict[str, list[dict]] = {}
            for relation in relations:
                parent = drawing_bundle.normalize_code(relation.get("parent_code"))
                child = drawing_bundle.normalize_code(relation.get("child_code"))
                if parent and child:
                    grouped.setdefault(parent, []).append(relation)
            planned_parents = ui_logic.relation_parent_preview_by_code(
                items, relations
            )

            child_codes = {
                drawing_bundle.normalize_code(rel.get("child_code"))
                for rel in relations
                if drawing_bundle.normalize_code(rel.get("child_code"))
            }
            root_codes = list(
                dict.fromkeys(
                    drawing_bundle.normalize_code(item.get("code"))
                    for item in items
                    if drawing_bundle.normalize_code(item.get("code")) not in child_codes
                )
            )
            for ext_code in self._external_nodes:
                if ext_code not in batch and ext_code not in child_codes and ext_code not in root_codes:
                    root_codes.append(ext_code)
            for parent in sorted(grouped):
                if parent not in batch and parent not in child_codes and parent not in root_codes:
                    root_codes.append(parent)

            rendered_codes: set[str] = set()
            folder_groups: dict[str, QTreeWidgetItem] = {}
            product_nodes: dict[str, QTreeWidgetItem] = {}
            machine_nodes: dict[str, QTreeWidgetItem] = {}

            bold_font = QFont(self.font())
            bold_font.setBold(True)
            danger_brush = QBrush(QColor(PALETTE["danger"]))
            warning_brush = QBrush(QColor(PALETTE["warning"]))
            success_brush = QBrush(QColor(PALETTE["success"]))
            muted_brush = QBrush(QColor(PALETTE["text_muted"]))

            def attach_item(
                tw_item: QTreeWidgetItem, parent_tw: QTreeWidgetItem | None
            ) -> None:
                if parent_tw is None:
                    self.addTopLevelItem(tw_item)
                else:
                    parent_tw.addChild(tw_item)

            def insert_product_group(
                folder_path: str, parent_tw: QTreeWidgetItem | None = None
            ) -> QTreeWidgetItem:
                folder_name = folder_path.rsplit("/", 1)[-1]
                row_values = [""] * len(HEADERS)
                row_values[COL_CODE] = "产品目录 %s" % folder_name
                row_values[COL_KIND] = "系列目录"
                row_values[COL_RELATION] = "产品父级"
                row_values[COL_SOURCE] = "CAXA 产品目录"
                row_values[COL_PARENT] = folder_path
                row_values[COL_STATUS] = "待关联"
                row_values[COL_TARGET] = folder_path
                row_values[COL_UPLOAD] = "—"
                tw_item = QTreeWidgetItem(row_values)
                tw_item.setFont(COL_CODE, bold_font)
                self._set_node_meta(
                    tw_item,
                    {
                        "kind": "product_group",
                        "code": "",
                        "item": None,
                        "relation": None,
                        "product_code": "",
                        "series_path": folder_path,
                    },
                )
                attach_item(tw_item, parent_tw)
                tw_item.setExpanded(True)
                return tw_item

            def insert_product_node(
                folder_tw: QTreeWidgetItem, code: str, plan_item: dict
            ) -> QTreeWidgetItem:
                product_name = str(plan_item.get("series_product_name") or "").strip()
                required = code in required_codes
                status_text = (
                    "必填"
                    if required and not product_name
                    else ("已命名" if product_name else "名称待填写")
                )
                row_values = [""] * len(HEADERS)
                row_values[COL_CODE] = "系列产品 %s" % (product_name or "（未命名）")
                row_values[COL_NAME] = product_name
                row_values[COL_KIND] = "系列产品"
                row_values[COL_RELATION] = "产品父级"
                row_values[COL_SOURCE] = "CAXA 产品"
                row_values[COL_PARENT] = code
                row_values[COL_STATUS] = status_text
                row_values[COL_TARGET] = product_name or "（双击填写产品名称）"
                row_values[COL_UPLOAD] = "—"
                tw_item = QTreeWidgetItem(row_values)
                tw_item.setFont(COL_CODE, bold_font)
                if required and not product_name:
                    tw_item.setForeground(COL_STATUS, danger_brush)
                    tw_item.setForeground(COL_TARGET, warning_brush)
                elif product_name:
                    tw_item.setForeground(COL_STATUS, success_brush)
                else:
                    tw_item.setForeground(COL_STATUS, warning_brush)
                    tw_item.setForeground(COL_TARGET, muted_brush)
                self._set_node_meta(
                    tw_item,
                    {
                        "kind": "product_node",
                        "code": "",
                        "item": None,
                        "relation": None,
                        "product_code": code,
                        "series_path": "",
                    },
                )
                attach_item(tw_item, folder_tw)
                tw_item.setExpanded(True)
                return tw_item

            def ensure_product_node(code: str) -> QTreeWidgetItem:
                norm_code = drawing_bundle.normalize_code(code)
                if norm_code in product_nodes:
                    return product_nodes[norm_code]
                target = machine_targets.get(norm_code) or {}
                plan_item = series_product_plan_item(items, norm_code) or {}
                folder_name = (
                    str(target.get("series_product_folder") or "").strip()
                    or str(plan_item.get("series_product_folder") or "").strip()
                    or drawing_bundle.series_product_folder(norm_code)
                    or "未指定系列"
                )
                plan_item["series_product_folder"] = folder_name
                parent_group: QTreeWidgetItem | None = None
                parts = [
                    part.strip()
                    for part in folder_name.replace("\\", "/").split("/")
                    if part.strip()
                ]
                for idx in range(len(parts)):
                    folder_path = "/".join(parts[: idx + 1])
                    group_tw = folder_groups.get(folder_path)
                    if group_tw is None:
                        group_tw = insert_product_group(folder_path, parent_group)
                        folder_groups[folder_path] = group_tw
                    parent_group = group_tw
                product_tw = insert_product_node(parent_group, norm_code, plan_item)
                product_nodes[norm_code] = product_tw
                return product_tw

            def create_machine_placeholder(
                product_tw: QTreeWidgetItem,
                code: str,
                plan_item: dict,
            ) -> QTreeWidgetItem:
                norm_code = drawing_bundle.normalize_code(code)
                if norm_code in machine_nodes:
                    return machine_nodes[norm_code]
                part_name = str(
                    plan_item.get("machine_part_name_inferred")
                    or plan_item.get("machine_part_name")
                    or plan_item.get("machine_part_name_resolved")
                    or ""
                ).strip()
                name_required = bool(
                    plan_item.get("machine_part_name_required")
                ) and not part_name
                status_text = (
                    "必填"
                    if name_required
                    else ("已命名" if part_name else "名称待填写")
                )
                product_name = str(
                    plan_item.get("series_product_name") or ""
                ).strip()
                row_values = [""] * len(HEADERS)
                row_values[COL_CODE] = norm_code
                row_values[COL_NAME] = part_name
                row_values[COL_KIND] = "整机零件"
                row_values[COL_RELATION] = "系列产品子级"
                row_values[COL_SOURCE] = "上传计划"
                row_values[COL_PARENT] = (
                    "系列产品 %s" % (product_name or norm_code)
                )
                row_values[COL_STATUS] = status_text
                row_values[COL_TARGET] = (
                    part_name or "（双击填写整机零件名称）"
                )
                row_values[COL_UPLOAD] = "—"
                tw_item = QTreeWidgetItem(row_values)
                tw_item.setFont(COL_CODE, bold_font)
                if name_required:
                    tw_item.setForeground(COL_STATUS, danger_brush)
                    tw_item.setForeground(COL_TARGET, warning_brush)
                elif part_name:
                    tw_item.setForeground(COL_STATUS, success_brush)
                else:
                    tw_item.setForeground(COL_STATUS, warning_brush)
                    tw_item.setForeground(COL_TARGET, muted_brush)
                if plan_item.get("machine_part_name_locked"):
                    tw_item.setToolTip(
                        COL_NAME,
                        "CAXA 中已有整机零件，并带现有名称",
                    )
                self._set_node_meta(
                    tw_item,
                    {
                        "kind": "machine_node",
                        "code": norm_code,
                        "item": None,
                        "plan_item": plan_item,
                        "relation": None,
                        "product_code": "",
                        "machine_code": norm_code,
                        "series_path": "",
                    },
                )
                attach_item(tw_item, product_tw)
                tw_item.setExpanded(norm_code not in collapsed_codes)
                machine_nodes[norm_code] = tw_item
                return tw_item

            def insert_node(
                code: str,
                parent_tw: QTreeWidgetItem | None = None,
                relation: dict | None = None,
                ancestors: tuple[str, ...] = (),
                include_children: bool = True,
            ) -> QTreeWidgetItem | None:
                if not code or code in ancestors:
                    return None
                item = batch.get(code)
                row_values = [""] * len(HEADERS)
                if item is not None:
                    problems, warnings = item_diagnostics.get(id(item), ([], []))
                    relation_label = _format_relation_label(
                        relation, has_children=bool(grouped.get(code))
                    )
                    kind_text = _format_item_kind(item)
                    source_text = (
                        _format_relation_source(relation)
                        if relation is not None
                        else str(item.get("source") or "上传包")
                    )
                    planned_parent = planned_parents.get(code)
                    parent_text = ui_logic.format_relation_parent_preview(
                        planned_parent
                    )
                    if not planned_parent:
                        parent_text = (
                            str(relation.get("parent_code") or "")
                            if relation is not None
                            else (
                                str(item.get("machine") or "")
                                or str(item.get("parent_code") or "")
                                or str(item.get("planned_parent_code") or "")
                                or str(item.get("borrow_to") or "")
                            )
                        )
                    upgrade_text, upgrade_checked = _format_upgrade_only(item)
                    target_text = _format_target_note(item)
                    selected = bool(item.get("upload_sel", True))

                    row_values[COL_CODE] = code or str(item.get("source") or "（未命名）")
                    row_values[COL_NAME] = str(item.get("name") or "")
                    row_values[COL_KIND] = kind_text
                    row_values[COL_RELATION] = relation_label
                    row_values[COL_SOURCE] = source_text
                    row_values[COL_PARENT] = parent_text
                    row_values[COL_UPGRADE_ONLY] = upgrade_text
                    row_values[COL_STATUS] = str(item.get("status") or "")
                    row_values[COL_TARGET] = target_text
                    row_values[COL_UPLOAD] = "是" if selected else "否"

                    tw_item = QTreeWidgetItem(row_values)
                    tw_item.setFlags(tw_item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
                    tw_item.setCheckState(
                        COL_UPLOAD,
                        Qt.CheckState.Checked if selected else Qt.CheckState.Unchecked,
                    )
                    if upgrade_checked is not None:
                        tw_item.setCheckState(
                            COL_UPGRADE_ONLY,
                            Qt.CheckState.Checked
                            if upgrade_checked
                            else Qt.CheckState.Unchecked,
                        )
                    if problems:
                        for col in range(len(HEADERS)):
                            tw_item.setForeground(col, danger_brush)
                    elif warnings:
                        tw_item.setForeground(COL_STATUS, warning_brush)
                        tw_item.setForeground(COL_TARGET, warning_brush)
                    elif item.get("status") == ui_logic.ITEM_DONE:
                        tw_item.setForeground(COL_STATUS, success_brush)
                    elif item.get("status") in ("待核实", "部分完成"):
                        tw_item.setForeground(COL_STATUS, warning_brush)
                    elif item.get("status") == "失败":
                        tw_item.setForeground(COL_STATUS, danger_brush)
                    if planned_parent and planned_parent.get("warnings"):
                        tw_item.setForeground(COL_PARENT, warning_brush)

                    tooltip = _build_item_tooltip(item, problems, warnings)
                    if planned_parent and planned_parent.get("warnings"):
                        warning_text = "\n".join(planned_parent["warnings"])
                        tooltip = "\n\n".join(
                            value for value in (tooltip, warning_text) if value
                        )
                        tw_item.setToolTip(COL_PARENT, warning_text)
                    if tooltip:
                        for col in (COL_CODE, COL_NAME, COL_PARENT, COL_TARGET):
                            tw_item.setToolTip(col, tooltip)

                    self._set_node_meta(
                        tw_item,
                        {
                            "kind": "drawing",
                            "code": code,
                            "item": item,
                            "relation": relation,
                            "product_code": "",
                            "series_path": "",
                        },
                    )
                else:
                    ext_info = self._external_nodes.get(code) or {}
                    link_type = str((relation or {}).get("link_type") or "borrow")
                    relation_label = _format_relation_label(
                        relation, has_children=bool(grouped.get(code))
                    )
                    ext_name = str(ext_info.get("name") or "").strip()
                    row_values[COL_CODE] = code
                    row_values[COL_NAME] = ext_name
                    row_values[COL_KIND] = "CAXA已有对象" if ext_info else "外部节点"
                    row_values[COL_RELATION] = relation_label
                    row_values[COL_SOURCE] = (
                        _format_relation_source(relation)
                        if relation
                        else ("设计树" if ext_info else "设计树节点")
                    )
                    row_values[COL_PARENT] = (
                        str((relation or {}).get("parent_code") or "")
                        or (code if code.startswith("03.") else "")
                    )
                    row_values[COL_STATUS] = (
                        str((relation or {}).get("link_status") or "")
                        or ("仅关联（不传图）" if ext_info else "待处理")
                    )
                    ext_folder = str(ext_info.get("series_product_folder") or "").strip()
                    row_values[COL_TARGET] = (
                        str((relation or {}).get("note") or "")
                        or (("目录：" + ext_folder) if ext_folder else "仅建立关系，不传图")
                    )
                    row_values[COL_UPLOAD] = "—"
                    tw_item = QTreeWidgetItem(row_values)
                    if not ext_info:
                        tw_item.setForeground(COL_CODE, muted_brush)
                    tw_item.setForeground(COL_KIND, muted_brush)
                    if link_type == "borrow" and row_values[COL_STATUS] == "待核实":
                        tw_item.setForeground(COL_STATUS, warning_brush)
                    if ext_info:
                        tip_parts = ["CAXA 已有对象：%s %s" % (code, ext_name)]
                        if ext_info.get("series_product_name"):
                            tip_parts.append("产品名称：%s" % ext_info["series_product_name"])
                        if ext_folder:
                            tip_parts.append("系列目录：%s" % ext_folder)
                        tip_parts.append("可直接拖拽到其他节点下借用，或接收其他图纸拖入。")
                        tip_text = "\n".join(tip_parts)
                        for col in (COL_CODE, COL_NAME, COL_TARGET):
                            tw_item.setToolTip(col, tip_text)
                    self._set_node_meta(
                        tw_item,
                        {
                            "kind": "external",
                            "code": code,
                            "item": None,
                            "external_node": ext_info or None,
                            "relation": relation,
                            "product_code": "",
                            "series_path": "",
                        },
                    )

                attach_item(tw_item, parent_tw)
                tw_item.setExpanded(code not in collapsed_codes)
                rendered_codes.add(code)
                if include_children:
                    for child_relation in grouped.get(code, []):
                        child = drawing_bundle.normalize_code(
                            child_relation.get("child_code")
                        )
                        insert_node(
                            child,
                            tw_item,
                            child_relation,
                            ancestors + (code,),
                        )
                return tw_item

            def insert_root(code: str) -> None:
                if not code or code in rendered_codes:
                    return
                item = batch.get(code)
                if code in machine_targets:
                    # The machine drawing itself is the Part node; process
                    # documents attach below it at the same level as component
                    # drawings.  A synthetic Part node is only used when no
                    # machine drawing exists in the batch.
                    return
                elif item is not None and str(item.get("kind") or "") == "process_doc":
                    machine = drawing_bundle.normalize_code(item.get("machine"))
                    if machine in machine_nodes:
                        insert_node(code, machine_nodes[machine])
                    else:
                        insert_node(code)
                else:
                    insert_node(code)

            for machine_code in machine_targets:
                product_tw = ensure_product_node(machine_code)
                machine_item = batch.get(machine_code)
                if (
                    machine_item is not None
                    and str(machine_item.get("kind") or "")
                    == "machine_drawing"
                ):
                    machine_tw = insert_node(machine_code, product_tw)
                    if machine_tw is not None:
                        machine_nodes[machine_code] = machine_tw
                    continue
                plan_item = series_product_plan_item(
                    items, machine_code
                ) or {}
                machine_tw = create_machine_placeholder(
                    product_tw, machine_code, plan_item
                )
                for child_relation in grouped.get(machine_code, []):
                    child = drawing_bundle.normalize_code(
                        child_relation.get("child_code")
                    )
                    insert_node(
                        child,
                        machine_tw,
                        child_relation,
                        ancestors=(machine_code,),
                    )

            for code in root_codes:
                insert_root(code)
            for item in items:
                code = drawing_bundle.normalize_code(item.get("code"))
                if code and code not in rendered_codes:
                    insert_root(code)
                elif not code and item is not None:
                    # Items whose filename could not be parsed into a valid code
                    # still appear at the root so users can see & fix them.
                    problems, warnings = item_diagnostics.get(id(item), ([], []))
                    row_values = [""] * len(HEADERS)
                    row_values[COL_CODE] = str(item.get("source") or "（未识别图号）")
                    row_values[COL_NAME] = str(item.get("name") or "")
                    row_values[COL_KIND] = _format_item_kind(item)
                    row_values[COL_SOURCE] = str(item.get("source") or "本地PDF")
                    row_values[COL_STATUS] = str(item.get("status") or "文件名不符合")
                    row_values[COL_TARGET] = _format_target_note(item)
                    row_values[COL_UPLOAD] = "是" if item.get("upload_sel", False) else "否"
                    tw_item = QTreeWidgetItem(row_values)
                    tw_item.setFlags(tw_item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
                    tw_item.setCheckState(
                        COL_UPLOAD,
                        Qt.CheckState.Checked
                        if item.get("upload_sel", False)
                        else Qt.CheckState.Unchecked,
                    )
                    if problems:
                        for col in range(len(HEADERS)):
                            tw_item.setForeground(col, danger_brush)
                    elif warnings:
                        tw_item.setForeground(COL_STATUS, warning_brush)
                    self._set_node_meta(
                        tw_item,
                        {
                            "kind": "drawing",
                            "code": "",
                            "item": item,
                            "relation": None,
                            "product_code": "",
                            "series_path": "",
                        },
                    )
                    attach_item(tw_item, None)

            restored: list[QTreeWidgetItem] = []

            def collect_restored(node: QTreeWidgetItem) -> None:
                meta = self.node_meta(node)
                if (
                    (
                        meta.get("code") in selected_codes
                        and not meta.get("machine_code")
                    )
                    or meta.get("product_code") in selected_products
                    or meta.get("machine_code") in selected_machines
                ):
                    restored.append(node)
                for idx in range(node.childCount()):
                    collect_restored(node.child(idx))

            for i in range(self.topLevelItemCount()):
                collect_restored(self.topLevelItem(i))
            if restored:
                for node in restored:
                    node.setSelected(True)
                self.setCurrentItem(restored[0])
                self.scrollToItem(restored[0])
        finally:
            self._refreshing = False

    # ------------------------------------------------------------------
    # Mouse / Keyboard / Inline Edit
    # ------------------------------------------------------------------

    def mousePressEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton:
            pos = event.position().toPoint()
            tree_item = self.itemAt(pos)
            col = self.columnAt(pos.x())
            if tree_item is not None and col in (COL_UPLOAD, COL_UPGRADE_ONLY):
                if self._busy:
                    event.accept()
                    return
                meta = self.node_meta(tree_item)
                item_dict = meta.get("item")
                if col == COL_UPLOAD and item_dict is not None:
                    if not item_dict.get("filename_valid", True):
                        self.warningRequested.emit(
                            "文件名不符合",
                            "请先双击修改或点击“规范并预检”修正后再勾选。",
                        )
                        event.accept()
                        return
                    self.uploadToggled.emit(
                        item_dict, not bool(item_dict.get("upload_sel", True))
                    )
                    event.accept()
                    return
                if col == COL_UPGRADE_ONLY and item_dict is not None:
                    if (
                        item_dict.get("existing_original")
                        and str(item_dict.get("kind") or "") == "component"
                    ):
                        self.upgradeOnlyToggled.emit(
                            item_dict, not bool(item_dict.get("upgrade_only"))
                        )
                    event.accept()
                    return
        super().mousePressEvent(event)

    def mouseDoubleClickEvent(self, event) -> None:  # noqa: N802
        if self._busy or event.button() != Qt.MouseButton.LeftButton:
            event.accept()
            return
        pos = event.position().toPoint()
        tree_item = self.itemAt(pos)
        if tree_item is None:
            return
        col = self.columnAt(pos.x())
        if col in (COL_UPLOAD, COL_UPGRADE_ONLY):
            event.accept()
            return
        idx = self.indexAt(pos)
        if col == COL_CODE and idx.isValid():
            # Double-clicking the tree branch indicator arrow only expands/collapses.
            if pos.x() < self.visualRect(idx).left():
                tree_item.setExpanded(not tree_item.isExpanded())
                event.accept()
                return

        meta = self.node_meta(tree_item)
        node_kind = meta.get("kind")
        if node_kind == "machine_node":
            plan_item = meta.get("plan_item") or {}
            if plan_item.get("machine_part_name_locked"):
                self.editItemRequested.emit(plan_item, "")
            else:
                self.begin_inline_edit(tree_item, mode="machine_part")
            event.accept()
            return
        if node_kind == "product_node":
            self.begin_inline_edit(tree_item, mode="product")
            event.accept()
            return
        if node_kind == "product_group":
            self.begin_inline_edit(tree_item, mode="series")
            event.accept()
            return
        if node_kind == "drawing" and meta.get("item") is not None:
            self.editItemRequested.emit(meta["item"], "")
            event.accept()
            return
        if node_kind == "external" and meta.get("relation") is not None:
            self.toggleRelationTypeRequested.emit(meta["relation"])
            event.accept()
            return

    def keyPressEvent(self, event) -> None:  # noqa: N802
        if event.key() == Qt.Key.Key_F2 and not self._busy:
            current = self.currentItem()
            if current is not None:
                meta = self.node_meta(current)
                node_kind = meta.get("kind")
                if node_kind == "product_group":
                    self.begin_inline_edit(current, mode="series")
                    event.accept()
                    return
                if node_kind == "product_node":
                    self.begin_inline_edit(current, mode="product")
                    event.accept()
                    return
                if node_kind == "machine_node":
                    plan_item = meta.get("plan_item") or {}
                    if plan_item.get("machine_part_name_locked"):
                        self.editItemRequested.emit(plan_item, "")
                    else:
                        self.begin_inline_edit(
                            current, mode="machine_part"
                        )
                    event.accept()
                    return
                if node_kind == "drawing":
                    self.begin_inline_edit(current, mode="filename")
                    event.accept()
                    return
        super().keyPressEvent(event)

    def _on_item_changed(self, tree_item: QTreeWidgetItem, col: int) -> None:
        if self._refreshing or self._busy:
            return
        meta = self.node_meta(tree_item)
        item_dict = meta.get("item")
        if item_dict is None:
            return
        if col == COL_UPLOAD:
            if not item_dict.get("filename_valid", True):
                self._refreshing = True
                try:
                    tree_item.setCheckState(COL_UPLOAD, Qt.CheckState.Unchecked)
                finally:
                    self._refreshing = False
                self.warningRequested.emit(
                    "文件名不符合",
                    "请先双击修改或点击“规范并预检”修正后再勾选。",
                )
                return
            checked = tree_item.checkState(COL_UPLOAD) == Qt.CheckState.Checked
            if checked != bool(item_dict.get("upload_sel", True)):
                self.uploadToggled.emit(item_dict, checked)
        elif col == COL_UPGRADE_ONLY:
            if (
                item_dict.get("existing_original")
                and str(item_dict.get("kind") or "") == "component"
            ):
                checked = tree_item.checkState(COL_UPGRADE_ONLY) == Qt.CheckState.Checked
                if checked != bool(item_dict.get("upgrade_only")):
                    self.upgradeOnlyToggled.emit(item_dict, checked)

    def begin_inline_edit(
        self, tree_item: QTreeWidgetItem, mode: str = "filename"
    ) -> None:
        if self._busy or tree_item is None or mode not in (
            "series",
            "product",
            "machine_part",
            "filename",
        ):
            return
        meta = self.node_meta(tree_item)
        product_code = str(meta.get("product_code") or "")
        machine_code = str(meta.get("machine_code") or "")
        series_path = str(meta.get("series_path") or "")
        item_dict = meta.get("item")
        target: object = None
        initial = ""
        placeholder = ""

        if mode == "series":
            if not series_path:
                return
            target = series_path
            initial = series_path
            placeholder = "HW系列"
        elif mode == "product":
            plan_item = series_product_plan_item(self._items, product_code)
            if plan_item is None:
                return
            target = product_code
            initial = str(plan_item.get("series_product_name") or "").strip()
            placeholder = "HW1.5-35(直连/水冷)"
        elif mode == "machine_part":
            plan_item = meta.get("plan_item") or series_product_plan_item(
                self._items, machine_code or product_code
            )
            if plan_item is None:
                return
            if plan_item.get("machine_part_name_locked"):
                return
            target = machine_code or product_code
            initial = str(
                plan_item.get("machine_part_name_inferred")
                or plan_item.get("machine_part_name")
                or plan_item.get("machine_part_name_resolved")
                or ""
            ).strip()
            placeholder = "天然气压缩机系统"
        else:
            if item_dict is None and product_code:
                item_dict = series_product_plan_item(self._items, product_code)
            if item_dict is None:
                return
            target = item_dict
            initial = " ".join(
                value
                for value in (
                    drawing_bundle.normalize_code(item_dict.get("code")),
                    str(item_dict.get("name") or "").strip(),
                )
                if value
            )
            placeholder = "图号 名称"

        self._close_inline_editor()
        self.scrollToItem(tree_item)
        rect = self.visualRect(self.indexFromItem(tree_item, COL_CODE))
        if not rect.isValid() or rect.width() <= 0:
            rect = QRect(4, 4, max(280, self.columnWidth(COL_CODE)), 26)
        width = max(rect.width(), 280)
        avail = max(160, self.viewport().width() - rect.left() - 2)
        editor = QLineEdit(self.viewport())
        editor.setStyleSheet("padding: 1px 4px;")
        editor.setPlaceholderText(placeholder)
        editor.setText(initial)
        editor.selectAll()
        editor.setGeometry(
            rect.left(),
            rect.top(),
            min(width, avail),
            max(rect.height(), 26),
        )
        editor.installEventFilter(self)
        editor.returnPressed.connect(self.commit_inline_edit)
        self._inline_editor = editor
        self._inline_mode = mode
        self._inline_target = target
        editor.show()
        editor.setFocus()

    def eventFilter(self, watched, event) -> bool:  # noqa: N802
        if watched is self._inline_editor and self._inline_editor is not None:
            if event.type() == QEvent.Type.KeyPress:
                if event.key() == Qt.Key.Key_Escape:
                    self.cancel_inline_edit()
                    return True
            elif event.type() == QEvent.Type.FocusOut:
                if not self._committing_inline:
                    self.commit_inline_edit()
                    return True
        return super().eventFilter(watched, event)

    def _close_inline_editor(self) -> None:
        editor = self._inline_editor
        self._inline_editor = None
        self._inline_mode = ""
        self._inline_target = None
        if editor is not None:
            editor.removeEventFilter(self)
            editor.hide()
            editor.deleteLater()

    def cancel_inline_edit(self) -> None:
        self._close_inline_editor()

    def commit_inline_edit(self) -> None:
        editor = self._inline_editor
        if editor is None or self._committing_inline:
            return
        self._committing_inline = True
        try:
            value = editor.text()
            mode = self._inline_mode
            target = self._inline_target
            self._close_inline_editor()
        finally:
            self._committing_inline = False

        if mode == "filename" and isinstance(target, dict):
            self.inlineFilenameCommitted.emit(target, value)
        elif mode == "product" and isinstance(target, str) and target:
            self.inlineProductCommitted.emit(target, value)
        elif mode == "machine_part" and isinstance(target, str) and target:
            self.inlineMachinePartCommitted.emit(target, value)
        elif mode == "series" and isinstance(target, str) and target:
            self.inlineSeriesCommitted.emit(target, value)

    # ------------------------------------------------------------------
    # Context Menu
    # ------------------------------------------------------------------

    def build_context_menu(self, tree_item: QTreeWidgetItem | None) -> QMenu | None:
        """Build the context menu for ``tree_item`` according to node role & guardrails."""
        if tree_item is None:
            return None
        meta = self.node_meta(tree_item)
        item_dict = meta.get("item")
        product_code = str(meta.get("product_code") or "")
        node_kind = str(meta.get("kind") or "")
        series_path = str(meta.get("series_path") or "")
        relation = meta.get("relation")
        code = str(meta.get("code") or "")

        menu = QMenu(self)
        if series_path:
            menu.addAction(
                "修改上传目标系列…",
                lambda ti=tree_item: self.begin_inline_edit(ti, mode="series"),
            )
        elif product_code:
            menu.addAction(
                "修改/新建计划产品名称…",
                lambda ti=tree_item: self.begin_inline_edit(ti, mode="product"),
            )
            menu.addAction(
                "修改完整信息…",
                lambda pc=product_code: self.editItemRequested.emit(None, pc),
            )
        elif node_kind == "machine_node":
            plan_item = meta.get("plan_item") or series_product_plan_item(
                self._items,
                str(meta.get("machine_code") or ""),
            )
            if plan_item is not None and not plan_item.get(
                "machine_part_name_locked"
            ):
                menu.addAction(
                    "修改整机零件名称…",
                    lambda ti=tree_item: self.begin_inline_edit(
                        ti, mode="machine_part"
                    ),
                )
            if plan_item is not None:
                menu.addAction(
                    "修改完整信息…",
                    lambda it=plan_item: self.editItemRequested.emit(it, ""),
                )
        elif item_dict is not None:
            menu.addAction(
                "原地重命名 / 修改文件名…",
                lambda ti=tree_item: self.begin_inline_edit(ti, mode="filename"),
            )
            menu.addAction(
                "修改完整信息…",
                lambda it=item_dict: self.editItemRequested.emit(it, ""),
            )

        if item_dict is not None:
            item_status = str(item_dict.get("status") or "").strip()
            if item_status == ui_logic.ITEM_DONE:
                menu.addAction(
                    "查看本次上传",
                    lambda it=item_dict: self.viewUploadedVersionRequested.emit(it),
                )
            elif item_status == "待核实":
                menu.addAction(
                    "查看现网证据…",
                    lambda it=item_dict, c=code: self.viewPendingEvidenceRequested.emit(
                        {"kind": "upload", "item": it, "code": c}
                    ),
                )

        if code:
            menu.addAction(
                "借用已有零件…",
                lambda c=code: self.addRelationRequested.emit(c),
            )
            menu.addAction(
                "在设计树里定位",
                lambda c=code: self.locateInUploadDesignTreeRequested.emit(c),
            )

        if meta.get("kind") == "external" and code and code in self._external_nodes:
            menu.addAction(
                "从列表移除此外部对象",
                lambda c=code: self.removeExternalNodeRequested.emit(c),
            )

        if item_dict is not None:
            menu.addAction("规范文件名", self.normalizeRequested.emit)
            menu.addSeparator()
            menu.addAction(
                "从列表中删除所选图纸",
                lambda: self.deleteDrawingsRequested.emit(self.selected_drawing_items()),
            )

        if relation is not None:
            menu.addSeparator()
            if str(relation.get("link_status") or "").strip() == "待核实":
                p_code = drawing_bundle.normalize_code(relation.get("parent_code"))
                c_code = drawing_bundle.normalize_code(relation.get("child_code"))
                menu.addAction(
                    "查看现网证据…",
                    lambda r=relation, pc=p_code, cc=c_code: self.viewPendingEvidenceRequested.emit(
                        {
                            "kind": "relation",
                            "relation": r,
                            "parent_code": pc,
                            "child_code": cc,
                        }
                    ),
                )
            menu.addAction(
                "切换 归属子件 / 借用",
                lambda r=relation: self.toggleRelationTypeRequested.emit(r),
            )
            menu.addAction(
                "移除所选关系",
                lambda r=relation: self.removeRelationRequested.emit(r, ""),
            )
            if ui_logic.is_batch_undoable_borrow(relation):
                menu.addAction(
                    "撤回 CAXA 借用（仅限本批）…",
                    lambda r=relation: self.undoBatchBorrowRequested.emit(r),
                )
        elif code and any(
            drawing_bundle.normalize_code(rel.get("parent_code")) == code
            for rel in self._relations
        ):
            menu.addSeparator()
            menu.addAction(
                "移除所选关系",
                lambda c=code: self.removeRelationRequested.emit(None, c),
            )

        return menu if menu.actions() else None

    def contextMenuEvent(self, event) -> None:  # noqa: N802
        if self._busy:
            return
        tree_item = self.itemAt(event.pos())
        if tree_item is None:
            tree_item = self.currentItem()
        if tree_item is None:
            return
        if not tree_item.isSelected():
            self.clearSelection()
            tree_item.setSelected(True)
            self.setCurrentItem(tree_item)
        menu = self.build_context_menu(tree_item)
        if menu is not None:
            menu.exec(event.globalPos())

    # ------------------------------------------------------------------
    # External OS & Internal Row Drag-and-Drop
    # ------------------------------------------------------------------

    def set_drop_target_item(self, tree_item: QTreeWidgetItem | None) -> None:
        if tree_item is self._drop_target_item:
            return
        if self._drop_target_item is not None:
            try:
                for col in range(len(HEADERS)):
                    self._drop_target_item.setBackground(col, QBrush())
            except RuntimeError:
                pass
        self._drop_target_item = tree_item
        if tree_item is not None:
            highlight = QBrush(QColor(PALETTE["drop_target_bg"]))
            try:
                for col in range(len(HEADERS)):
                    tree_item.setBackground(col, highlight)
            except RuntimeError:
                self._drop_target_item = None

    def apply_theme(self) -> None:
        if self._drop_target_item is not None:
            current = self._drop_target_item
            self._drop_target_item = None
            self.set_drop_target_item(current)

    def _is_descendant_code(self, code: str, ancestor: str) -> bool:
        current = drawing_bundle.normalize_code(code)
        target = drawing_bundle.normalize_code(ancestor)
        if not current or not target:
            return False
        parents_by_child: dict[str, list[str]] = {}
        for relation in self._relations:
            child = drawing_bundle.normalize_code(relation.get("child_code"))
            parent = drawing_bundle.normalize_code(relation.get("parent_code"))
            if child and parent:
                parents_by_child.setdefault(child, []).append(parent)
        visited: set[str] = set()
        stack = [current]
        while stack:
            node = stack.pop()
            if node in visited:
                continue
            visited.add(node)
            if node == target:
                return True
            stack.extend(parents_by_child.get(node, ()))
        return False

    def _drag_badge_pixmap(
        self, codes: list[str], first_name: str, *, prefix: str = "PDF"
    ) -> QPixmap:
        if len(codes) > 1:
            text = "%s × %d  %s 等" % (prefix, len(codes), codes[0])
        else:
            label = " ".join(v for v in (codes[0], first_name) if v)
            text = "%s  %s" % (prefix, label)
        metrics = self.fontMetrics()
        width = min(320, max(120, metrics.horizontalAdvance(text) + 24))
        height = metrics.height() + 14
        pix = QPixmap(width, height)
        pix.fill(Qt.GlobalColor.transparent)
        painter = QPainter(pix)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        path = QPainterPath()
        path.addRoundedRect(1, 1, width - 2, height - 2, 5, 5)
        painter.fillPath(path, QColor(PALETTE["drag_badge_bg"]))
        painter.setPen(QPen(QColor(PALETTE["drag_badge_border"]), 1))
        painter.drawPath(path)
        painter.setPen(QColor(PALETTE["drag_badge_fg"]))
        font = QFont(self.font())
        font.setBold(True)
        painter.setFont(font)
        painter.drawText(
            QRect(10, 0, width - 20, height),
            Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
            text,
        )
        painter.end()
        return pix

    def startDrag(self, supportedActions) -> None:  # noqa: N802
        if self._busy:
            return
        codes: list[str] = []
        first_name = ""
        has_local_item = False
        for tw_item in self.selectedItems():
            meta = self.node_meta(tw_item)
            item_dict = meta.get("item")
            ext_dict = meta.get("external_node")
            is_external = meta.get("kind") == "external"
            code = drawing_bundle.normalize_code(meta.get("code"))
            if (item_dict is None and not is_external) or not code:
                continue
            if item_dict is not None:
                has_local_item = True
            if code not in codes:
                codes.append(code)
                if not first_name:
                    first_name = str(
                        (item_dict or ext_dict or {}).get("name") or ""
                    )
        if not codes:
            return
        mime = QMimeData()
        mime.setData(INTERNAL_ROW_MIME, json.dumps(codes).encode("utf-8"))
        drag = QDrag(self)
        drag.setMimeData(mime)
        drag.setPixmap(
            self._drag_badge_pixmap(
                codes,
                first_name,
                prefix="PDF" if has_local_item else "CAXA",
            )
        )
        drag.exec(Qt.DropAction.CopyAction)

    @staticmethod
    def _decode_internal_codes(mime_data: QMimeData) -> list[str]:
        if not mime_data.hasFormat(INTERNAL_ROW_MIME):
            return []
        try:
            raw = bytes(mime_data.data(INTERNAL_ROW_MIME)).decode("utf-8")
            values = json.loads(raw)
        except Exception:
            return []
        if not isinstance(values, list):
            return []
        return [
            drawing_bundle.normalize_code(v)
            for v in values
            if drawing_bundle.normalize_code(v)
        ]

    def dragEnterEvent(self, event) -> None:  # noqa: N802
        if self._busy:
            event.ignore()
            return
        mime = event.mimeData()
        if event.source() is self and mime.hasFormat(INTERNAL_ROW_MIME):
            event.acceptProposedAction()
            return
        if mime.hasUrls() and any(url.isLocalFile() for url in mime.urls()):
            event.acceptProposedAction()
            return
        event.ignore()

    def dragMoveEvent(self, event) -> None:  # noqa: N802
        if self._busy:
            self.set_drop_target_item(None)
            event.ignore()
            return
        pos = event.position().toPoint()
        target = self.itemAt(pos)
        mime = event.mimeData()
        if event.source() is self and mime.hasFormat(INTERNAL_ROW_MIME):
            source_codes = set(self._decode_internal_codes(mime))
            target_code = str(self.node_meta(target).get("code") or "")
            valid = bool(
                target is not None
                and target_code
                and target_code not in source_codes
                and not any(
                    self._is_descendant_code(target_code, src)
                    for src in source_codes
                )
            )
            if valid:
                self.set_drop_target_item(target)
                event.acceptProposedAction()
            else:
                self.set_drop_target_item(None)
                event.ignore()
            return
        if mime.hasUrls() and any(url.isLocalFile() for url in mime.urls()):
            target_code = str(self.node_meta(target).get("code") or "")
            if target is not None and drawing_bundle.is_valid_code(target_code):
                self.set_drop_target_item(target)
            else:
                self.set_drop_target_item(None)
            event.acceptProposedAction()
            return
        self.set_drop_target_item(None)
        event.ignore()

    def dragLeaveEvent(self, event) -> None:  # noqa: N802
        self.set_drop_target_item(None)
        super().dragLeaveEvent(event)

    def dropEvent(self, event) -> None:  # noqa: N802
        self.set_drop_target_item(None)
        if self._busy:
            event.ignore()
            return
        pos = event.position().toPoint()
        target = self.itemAt(pos)
        target_meta = self.node_meta(target)
        target_code = str(target_meta.get("code") or "")
        mime = event.mimeData()

        if event.source() is self and mime.hasFormat(INTERNAL_ROW_MIME):
            source_codes = self._decode_internal_codes(mime)
            valid_sources = [
                src
                for src in source_codes
                if target_code
                and src != target_code
                and not self._is_descendant_code(target_code, src)
            ]
            if valid_sources and target_code:
                self.rowsReparented.emit(valid_sources, target_code)
            event.acceptProposedAction()
            return

        if mime.hasUrls():
            paths = [
                url.toLocalFile()
                for url in mime.urls()
                if url.isLocalFile() and url.toLocalFile()
            ]
            target_label = ""
            if target_code and drawing_bundle.is_valid_code(target_code):
                target_item = target_meta.get("item") or {}
                target_label = " ".join(
                    v
                    for v in (target_code, str(target_item.get("name") or ""))
                    if v
                )
            else:
                target_code = ""
            if paths:
                self.externalFilesDropped.emit(paths, target_code, target_label)
            event.acceptProposedAction()
            return

        event.ignore()


# ------------------------------------------------------------------
# Pure row formatting helpers
# ------------------------------------------------------------------


def _format_relation_label(relation: dict | None, *, has_children: bool) -> str:
    if relation is None:
        return "父级" if has_children else ""
    link_type = str(relation.get("link_type") or "borrow")
    label = LINK_TYPE_LABEL.get(link_type, link_type)
    if relation.get("existing_relation"):
        label += " [已有归属关系]" if link_type == "own" else " [已有借用关系]"
    elif relation.get("existing_original"):
        label += " [已有原件→借用]"
    if ui_logic.is_batch_undoable_borrow(relation):
        label += " [本批新建]"
    if relation.get("manual_override"):
        label += " [人工]"
    return label


def _format_relation_source(relation: dict | None) -> str:
    if not relation:
        return ""
    src = str(relation.get("source") or "").strip()
    return RELATION_SOURCE_LABELS.get(src, src)


def _format_item_kind(item: dict) -> str:
    kind_text = KIND_LABEL.get(item.get("kind"), str(item.get("kind") or ""))
    if item.get("existing_relation"):
        kind_text += (
            "（已有归属关系）"
            if item.get("existing_relation_type") == "own"
            else "（已有借用关系）"
        )
    elif item.get("existing_original"):
        kind_text += "（已有原件）"
    return kind_text


def _format_upgrade_only(item: dict) -> tuple[str, bool | None]:
    if not (
        item.get("existing_original")
        and str(item.get("kind") or "") == "component"
    ):
        return "", None
    checked = bool(item.get("upgrade_only"))
    if item.get("existing_relation") and checked:
        return "仅升版", True
    return ("不借用" if checked else "按计划借用"), checked


def _format_target_note(item: dict) -> str:
    code = drawing_bundle.normalize_code(item.get("code"))
    name = (
        ""
        if drawing_bundle.is_single_letter_process_code(code)
        else str(item.get("name") or "").strip()
    )
    expected = (
        drawing_bundle.expected_drawing_filename(code, name)
        if drawing_bundle.is_valid_code(code)
        else ""
    )
    target = str(item.get("target") or "").strip()
    note = str(item.get("note") or item.get("filename_error") or "").strip()
    if note:
        if target and target not in note:
            return "%s（%s）" % (target, note)
        return note
    return target or expected or str(item.get("source") or "")


def _build_item_tooltip(
    item: dict, problems: list[str], warnings: list[str]
) -> str:
    lines: list[str] = []
    if item.get("file_path"):
        lines.append("本地文件：%s" % item["file_path"])
    code = drawing_bundle.normalize_code(item.get("code"))
    if drawing_bundle.is_valid_code(code):
        name = (
            ""
            if drawing_bundle.is_single_letter_process_code(code)
            else str(item.get("name") or "").strip()
        )
        lines.append(
            "目标文件名：%s" % drawing_bundle.expected_drawing_filename(code, name)
        )
    if problems:
        lines.append("异常：%s" % "；".join(problems))
    if warnings:
        lines.append("提示：%s" % "；".join(warnings))
    if item.get("note"):
        lines.append("备注：%s" % item["note"])
    return "\n".join(lines)
