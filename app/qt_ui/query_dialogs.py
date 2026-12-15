"""Modal Qt6 dialogs for part search disambiguation and batch drawing export."""

from __future__ import annotations

import os
import shutil
import tempfile
import threading
from collections.abc import Callable
from typing import Any

from PySide6.QtCore import Qt
from PySide6.QtGui import QCloseEvent, QKeyEvent
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QButtonGroup,
    QCheckBox,
    QDialog,
    QFileDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QRadioButton,
    QSplitter,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

import config
import drawing_bundle
import query_logic
from qt_ui.query_preview import QtPdfPreviewWidget
from qt_ui.workers import run_in_daemon
from query_service import CaxaQueryService


class _SortableTableItem(QTableWidgetItem):
    """QTableWidgetItem supporting custom sort keys (numeric, tuple, casefold)."""

    def __init__(self, text: str, sort_key: Any = None):
        super().__init__(text)
        self._sort_key = sort_key

    def set_sort_key(self, sort_key: Any) -> None:
        self._sort_key = sort_key

    def __lt__(self, other: QTableWidgetItem) -> bool:
        if isinstance(other, _SortableTableItem):
            k1 = self._sort_key
            k2 = other._sort_key
            if k1 is not None and k2 is not None:
                try:
                    return k1 < k2
                except TypeError:
                    return str(k1) < str(k2)
        return self.text().casefold() < other.text().casefold()


class _SelectableTableWidget(QTableWidget):
    """QTableWidget forwarding Return/Enter key presses to confirm selection."""

    def __init__(
        self,
        on_enter: Callable[[], None],
        parent: QWidget | None = None,
    ):
        super().__init__(parent)
        self._on_enter = on_enter

    def keyPressEvent(self, event: QKeyEvent) -> None:  # noqa: N802
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            self._on_enter()
            event.accept()
            return
        super().keyPressEvent(event)


class PartSearchChoiceDialog(QDialog):
    """Modal picker when a search matches multiple CAXA parts."""

    def __init__(
        self,
        parent: QWidget | None,
        query_text: str,
        matches: list[dict[str, Any]],
        *,
        has_more: bool = False,
        total_count: int | None = None,
    ):
        super().__init__(parent)
        self._query_text = str(query_text or "")
        self._matches = [dict(row) for row in matches]
        self._has_more = bool(has_more)
        self._total_count = total_count
        self._page_size = 100
        self._page_index = 0
        self.selected_identity: str = ""

        self.setWindowTitle("选择查询结果（%d 项）" % len(self._matches))
        self.resize(660, 460)
        self.setMinimumSize(480, 320)

        self._build_ui()
        self._populate_rows()
        self.filter_edit.setFocus()

    def _build_ui(self) -> None:
        outer = QVBoxLayout(self)
        outer.setContentsMargins(12, 12, 12, 12)
        outer.setSpacing(8)

        card = QFrame(self)
        card.setObjectName("CardPanel")
        card_layout = QVBoxLayout(card)
        card_layout.setContentsMargins(12, 12, 12, 12)
        card_layout.setSpacing(8)

        prompt_label = QLabel(
            "查询“%s”匹配到多个零件，请选择要查看的原件：" % self._query_text,
            card,
        )
        prompt_label.setObjectName("SectionLabel")
        prompt_label.setWordWrap(True)
        card_layout.addWidget(prompt_label)

        filter_row = QHBoxLayout()
        filter_row.setSpacing(8)
        filter_row.addWidget(QLabel("快速筛选", card))
        self.filter_edit = QLineEdit(card)
        self.filter_edit.setPlaceholderText("输入名称或代号片段过滤…")
        self.filter_edit.textChanged.connect(self._on_filter_changed)
        self.filter_edit.returnPressed.connect(self._confirm_selection)
        filter_row.addWidget(self.filter_edit, 1)

        self.count_label = QLabel("", card)
        self.count_label.setObjectName("MutedLabel")
        filter_row.addWidget(self.count_label)
        card_layout.addLayout(filter_row)

        self.table = _SelectableTableWidget(self._confirm_selection, card)
        self.table.setColumnCount(3)
        self.table.setHorizontalHeaderLabels(["序号", "名称", "代号"])
        self.table.setAlternatingRowColors(True)
        self.table.setSelectionBehavior(
            QAbstractItemView.SelectionBehavior.SelectRows
        )
        self.table.setSelectionMode(
            QAbstractItemView.SelectionMode.SingleSelection
        )
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.verticalHeader().setVisible(False)
        self.table.setSortingEnabled(True)

        header = self.table.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.Fixed)
        self.table.setColumnWidth(0, 62)
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        self.table.cellDoubleClicked.connect(
            lambda _row, _col: self._confirm_selection()
        )
        card_layout.addWidget(self.table, 1)

        btn_row = QHBoxLayout()
        self.previous_button = QPushButton("上一页", card)
        self.previous_button.clicked.connect(
            lambda _checked=False: self._change_page(-1)
        )
        btn_row.addWidget(self.previous_button)
        self.page_label = QLabel("", card)
        self.page_label.setObjectName("MutedLabel")
        btn_row.addWidget(self.page_label)
        self.next_button = QPushButton("下一页", card)
        self.next_button.clicked.connect(
            lambda _checked=False: self._change_page(1)
        )
        btn_row.addWidget(self.next_button)
        btn_row.addStretch(1)
        self.ok_button = QPushButton("确定", card)
        self.ok_button.setObjectName("PrimaryButton")
        self.ok_button.setDefault(True)
        self.ok_button.clicked.connect(
            lambda _checked=False: self._confirm_selection()
        )
        btn_row.addWidget(self.ok_button)

        self.cancel_button = QPushButton("取消", card)
        self.cancel_button.clicked.connect(self.reject)
        btn_row.addWidget(self.cancel_button)
        card_layout.addLayout(btn_row)

        outer.addWidget(card, 1)

    def _on_filter_changed(self, _text: str) -> None:
        self._page_index = 0
        self._populate_rows()

    def _filtered_matches(self) -> list[dict[str, Any]]:
        needle = self.filter_edit.text().strip().casefold()
        if not needle:
            return list(self._matches)
        return [
            match
            for match in self._matches
            if needle in str(match.get("name") or "").casefold()
            or needle in str(match.get("identity") or "").casefold()
        ]

    def _change_page(self, delta: int) -> None:
        filtered = self._filtered_matches()
        page_count = max(
            1,
            (len(filtered) + self._page_size - 1) // self._page_size,
        )
        self._page_index = max(
            0,
            min(page_count - 1, self._page_index + int(delta)),
        )
        self._populate_rows()

    def _populate_rows(self) -> None:
        filtered = self._filtered_matches()
        page_count = max(
            1,
            (len(filtered) + self._page_size - 1) // self._page_size,
        )
        self._page_index = min(self._page_index, page_count - 1)
        start = self._page_index * self._page_size
        page_matches = filtered[start : start + self._page_size]
        self.table.setSortingEnabled(False)
        self.table.setRowCount(0)

        shown = 0
        for index, match in enumerate(page_matches, start + 1):
            name = str(match.get("name") or "")
            identity = str(match.get("identity") or "")
            row = self.table.rowCount()
            self.table.insertRow(row)

            idx_item = _SortableTableItem(str(index), index)
            idx_item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
            idx_item.setData(Qt.ItemDataRole.UserRole, identity)

            name_item = _SortableTableItem(name, name.casefold())
            code_item = _SortableTableItem(identity, identity.casefold())

            self.table.setItem(row, 0, idx_item)
            self.table.setItem(row, 1, name_item)
            self.table.setItem(row, 2, code_item)
            shown += 1

        self.table.setSortingEnabled(True)
        total_text = (
            "，CAXA 总数 %d" % int(self._total_count)
            if self._total_count is not None
            else ""
        )
        limit_text = "；仅载入前 500 项，请细化关键词" if self._has_more else ""
        self.count_label.setText(
            "匹配 %d 项%s%s"
            % (len(filtered), total_text, limit_text)
        )
        self.page_label.setText(
            "第 %d / %d 页" % (self._page_index + 1, page_count)
        )
        self.previous_button.setEnabled(self._page_index > 0)
        self.next_button.setEnabled(self._page_index + 1 < page_count)
        if shown > 0:
            self.table.selectRow(0)

    def _confirm_selection(self) -> None:
        row = self.table.currentRow()
        if row < 0 and self.table.rowCount() > 0:
            row = 0
        if row < 0:
            return
        item = self.table.item(row, 0)
        if item is None:
            return
        identity = str(item.data(Qt.ItemDataRole.UserRole) or "").strip()
        if not identity:
            return
        self.selected_identity = identity
        self.accept()


class QtBorrowProcessDocumentDialog(QDialog):
    """Choose another 03 machine and create a CappDocument borrow link."""

    def __init__(
        self,
        parent: QWidget | None,
        *,
        service: CaxaQueryService,
        source_part: dict[str, Any],
        source_document: dict[str, Any],
    ):
        super().__init__(parent)
        self._service = service
        self._source_part = dict(source_part or {})
        self._source_document = dict(source_document or {})
        self._request_id = 0
        self._busy = False
        self._closed = False
        self.result_data: dict[str, Any] | None = None

        self.setWindowTitle(
            "借用工艺文档 · %s" % (
                self._source_document.get("name") or ""
            )
        )
        self.resize(720, 520)
        self.setMinimumSize(560, 400)
        self._build_ui()
        self.identity_edit.setFocus()

    def _build_ui(self) -> None:
        outer = QVBoxLayout(self)
        outer.setContentsMargins(14, 14, 14, 14)
        outer.setSpacing(10)

        header = QFrame(self)
        header.setObjectName("CardPanel")
        header_layout = QVBoxLayout(header)
        header_layout.setContentsMargins(12, 10, 12, 10)
        header_layout.setSpacing(4)

        doc_name = str(
            self._source_document.get("name")
            or self._source_document.get("file_name")
            or ""
        )
        source_identity = str(
            self._source_part.get("identity") or ""
        )
        source_name = str(self._source_part.get("name") or "")
        title = QLabel("借用工艺文档：%s" % doc_name, header)
        title.setObjectName("SectionLabel")
        title.setWordWrap(True)
        header_layout.addWidget(title)

        source = QLabel(
            "来源整机：%s %s" % (source_identity, source_name),
            header,
        )
        source.setObjectName("MutedLabel")
        source.setWordWrap(True)
        header_layout.addWidget(source)

        note = QLabel(
            "仅新增 Reference=True 的借用关系；不复制、移动或重新上传工艺文档。"
            "目标必须是 03 整机。",
            header,
        )
        note.setObjectName("MutedLabel")
        note.setWordWrap(True)
        header_layout.addWidget(note)
        outer.addWidget(header)

        search_card = QFrame(self)
        search_card.setObjectName("CardPanel")
        search_layout = QVBoxLayout(search_card)
        search_layout.setContentsMargins(12, 10, 12, 10)
        search_layout.setSpacing(8)

        label = QLabel("目标整机图号 / 名称", search_card)
        label.setObjectName("SectionLabel")
        search_layout.addWidget(label)

        search_row = QHBoxLayout()
        search_row.setSpacing(8)
        self.identity_edit = QLineEdit(search_card)
        self.identity_edit.setPlaceholderText(
            "输入另一台 03 整机的图号或名称片段…"
        )
        self.identity_edit.returnPressed.connect(
            lambda: self._search_target()
        )
        search_row.addWidget(self.identity_edit, 1)

        self.search_button = QPushButton("查找整机", search_card)
        self.search_button.setObjectName("PrimaryButton")
        self.search_button.clicked.connect(
            lambda _checked=False: self._search_target()
        )
        search_row.addWidget(self.search_button)
        search_layout.addLayout(search_row)

        self.table = QTableWidget(0, 3, search_card)
        self.table.setHorizontalHeaderLabels(["序号", "整机图号", "名称"])
        self.table.setAlternatingRowColors(True)
        self.table.setSelectionBehavior(
            QAbstractItemView.SelectionBehavior.SelectRows
        )
        self.table.setSelectionMode(
            QAbstractItemView.SelectionMode.SingleSelection
        )
        self.table.setEditTriggers(
            QAbstractItemView.EditTrigger.NoEditTriggers
        )
        self.table.verticalHeader().setVisible(False)
        header_view = self.table.horizontalHeader()
        header_view.setSectionResizeMode(
            0, QHeaderView.ResizeMode.Fixed
        )
        self.table.setColumnWidth(0, 62)
        header_view.setSectionResizeMode(
            1, QHeaderView.ResizeMode.Stretch
        )
        header_view.setSectionResizeMode(
            2, QHeaderView.ResizeMode.Stretch
        )
        self.table.itemSelectionChanged.connect(
            self._update_confirm_enabled
        )
        self.table.cellDoubleClicked.connect(
            lambda _row, _col: self._confirm_borrow()
        )
        search_layout.addWidget(self.table, 1)

        self.status_label = QLabel(
            "输入目标整机后点击“查找整机”。", search_card
        )
        self.status_label.setObjectName("MutedLabel")
        self.status_label.setWordWrap(True)
        search_layout.addWidget(self.status_label)
        outer.addWidget(search_card, 1)

        buttons = QHBoxLayout()
        buttons.addStretch(1)
        self.confirm_button = QPushButton("确认借用", self)
        self.confirm_button.setObjectName("PrimaryButton")
        self.confirm_button.setEnabled(False)
        self.confirm_button.clicked.connect(
            lambda _checked=False: self._confirm_borrow()
        )
        buttons.addWidget(self.confirm_button)

        self.cancel_button = QPushButton("取消", self)
        self.cancel_button.clicked.connect(self.reject)
        buttons.addWidget(self.cancel_button)
        outer.addLayout(buttons)

    def _selected_target(self) -> dict[str, Any] | None:
        row = self.table.currentRow()
        if row < 0:
            return None
        item = self.table.item(row, 0)
        if item is None:
            return None
        value = item.data(Qt.ItemDataRole.UserRole)
        return dict(value) if isinstance(value, dict) else None

    def _update_confirm_enabled(self) -> None:
        target = self._selected_target()
        self.confirm_button.setEnabled(
            not self._busy
            and target is not None
            and query_logic.is_03_machine_part(target)
        )

    def _set_busy(self, busy: bool, text: str = "") -> None:
        self._busy = bool(busy)
        self.identity_edit.setEnabled(not busy)
        self.search_button.setEnabled(not busy)
        self.table.setEnabled(not busy)
        self.cancel_button.setEnabled(not busy)
        self.search_button.setText("查找中…" if busy else "查找整机")
        self.confirm_button.setText("借用中…" if busy else "确认借用")
        if text:
            self.status_label.setText(text)
        self._update_confirm_enabled()

    def _search_target(self) -> None:
        if self._busy:
            return
        query = self.identity_edit.text().strip()
        if not query:
            self.status_label.setText("请输入目标整机图号或名称。")
            self.identity_edit.setFocus()
            return

        self._request_id += 1
        request_id = self._request_id
        self._set_busy(True, "正在查找 03 整机…")

        def _worker():
            return self._service.search_parts(query, limit=100)

        run_in_daemon(
            _worker,
            on_result=lambda result, rid=request_id: self._on_search_done(
                rid, result
            ),
            on_error=lambda exc, rid=request_id: self._on_search_error(
                rid, exc
            ),
            parent=self,
            name="caxa-borrow-process-search",
        )

    def _on_search_done(self, request_id: int, result: dict) -> None:
        if self._closed or request_id != self._request_id:
            return
        matches = [
            dict(row)
            for row in result.get("matches") or []
            if isinstance(row, dict)
            and query_logic.is_03_machine_part(row)
            and int(row.get("object_id") or 0)
            != int(self._source_part.get("object_id") or 0)
        ]
        self.table.setRowCount(0)
        for index, target in enumerate(matches, 1):
            row = self.table.rowCount()
            self.table.insertRow(row)

            idx_item = QTableWidgetItem(str(index))
            idx_item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
            idx_item.setData(Qt.ItemDataRole.UserRole, target)
            code_item = QTableWidgetItem(
                str(target.get("identity") or "")
            )
            name_item = QTableWidgetItem(
                str(target.get("name") or "")
            )
            self.table.setItem(row, 0, idx_item)
            self.table.setItem(row, 1, code_item)
            self.table.setItem(row, 2, name_item)

        self._set_busy(False)
        if matches:
            self.table.selectRow(0)
            self.status_label.setText(
                "找到 %d 台可借用的 03 整机。" % len(matches)
            )
        else:
            self.status_label.setText(
                "没有找到可借用的 03 整机，请检查图号或名称。"
            )

    def _on_search_error(self, request_id: int, exc: Exception) -> None:
        if self._closed or request_id != self._request_id:
            return
        self.table.setRowCount(0)
        self._set_busy(False)
        self.status_label.setText("查找失败：%s" % exc)

    def _confirm_borrow(self) -> None:
        if self._busy:
            return
        target = self._selected_target()
        if target is None:
            return
        target_identity = str(target.get("identity") or "").strip()
        if not query_logic.is_03_machine_part(target):
            QMessageBox.warning(
                self, "借用工艺文档", "目标必须是 03 整机零件。"
            )
            return

        answer = QMessageBox.question(
            self,
            "确认借用工艺文档",
            "将工艺文档\n%s\n\n借用到整机\n%s %s\n\n"
            "只新增借用关系，不复制或移动文件。是否继续？"
            % (
                self._source_document.get("name") or "",
                target_identity,
                target.get("name") or "",
            ),
            QMessageBox.StandardButton.Yes
            | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if answer != QMessageBox.StandardButton.Yes:
            return

        target_id = int(target.get("object_id") or 0)
        source_part_id = int(self._source_part.get("object_id") or 0)
        self._request_id += 1
        request_id = self._request_id
        self._set_busy(True, "正在写入借用关系并回读验证…")

        def _worker():
            return self._service.borrow_process_document(
                source_part_id,
                self._source_document,
                target_id,
            )

        run_in_daemon(
            _worker,
            on_result=lambda result, rid=request_id: self._on_borrow_done(
                rid, result
            ),
            on_error=lambda exc, rid=request_id: self._on_borrow_error(
                rid, exc
            ),
            parent=self,
            name="caxa-borrow-process-document",
        )

    def _on_borrow_done(self, request_id: int, result: dict) -> None:
        if self._closed or request_id != self._request_id:
            return
        self._set_busy(False)
        self.result_data = dict(result)
        self.accept()

    def _on_borrow_error(self, request_id: int, exc: Exception) -> None:
        if self._closed or request_id != self._request_id:
            return
        self._set_busy(False)
        uncertain = bool(getattr(exc, "uncertain", False))
        extra = (
            "\n\n写入结果不明确，请刷新目标整机文档列表核实，"
            "不要直接重复借用。"
            if uncertain
            else ""
        )
        QMessageBox.warning(
            self,
            "借用工艺文档失败",
            "%s%s" % (exc, extra),
        )
        self.status_label.setText("借用失败：%s" % exc)

    def closeEvent(self, event: QCloseEvent) -> None:  # noqa: N802
        if self._busy:
            self.status_label.setText("正在处理借用，请等待结果返回。")
            event.ignore()
            return
        self._closed = True
        self._request_id += 1
        super().closeEvent(event)


class QtExportDrawingsDialog(QDialog):
    """Modal Qt6 dialog for batch read-only drawing package export."""

    def __init__(
        self,
        parent: QWidget | None = None,
        *,
        service_provider: Callable[[], CaxaQueryService] | None = None,
        service: CaxaQueryService | None = None,
        root_identity: str = "",
        root_name: str = "",
        settings: dict[str, Any],
        initial_code_list: list[str] | None = None,
        activate_code_list: bool = False,
        on_clear_staged: Callable[[], None] | None = None,
    ):
        super().__init__(parent)
        self._service_provider = service_provider
        self._service = service
        self.root_identity = str(root_identity or "").strip()
        self.root_name = str(root_name or "").strip()
        self.settings = dict(settings or {})
        self._initial_code_list = [
            str(code or "").strip()
            for code in (initial_code_list or [])
            if str(code or "").strip()
        ]
        self._activate_code_list = bool(activate_code_list)
        self._on_clear_staged = on_clear_staged

        self._cancel_event = threading.Event()
        self._running = False
        self._last_export_dir = ""
        self._last_zip_path = ""
        self._option_widgets: list[QWidget] = []

        self.setWindowTitle(
            "打包导出图纸 · %s" % (self.root_identity or "按图号清单")
        )
        self.resize(660, 620)
        self.setMinimumSize(560, 520)

        self._build_ui()

    def _build_ui(self) -> None:
        outer = QVBoxLayout(self)
        outer.setContentsMargins(14, 14, 14, 14)
        outer.setSpacing(10)

        # Header Card
        header_card = QFrame(self)
        header_card.setObjectName("CardPanel")
        header_layout = QVBoxLayout(header_card)
        header_layout.setContentsMargins(12, 10, 12, 10)
        header_layout.setSpacing(2)

        target_lbl = QLabel(
            "导出目标：%s %s" % (self.root_identity, self.root_name),
            header_card,
        )
        target_lbl.setObjectName("SectionLabel")
        header_layout.addWidget(target_lbl)

        note_lbl = QLabel(
            "只读导出：仅下载并整理副本到本地目录，不修改 CAXA 对象。",
            header_card,
        )
        note_lbl.setObjectName("MutedLabel")
        header_layout.addWidget(note_lbl)
        outer.addWidget(header_card)

        # Options Card
        opts_card = QFrame(self)
        opts_card.setObjectName("CardPanel")
        grid = QGridLayout(opts_card)
        grid.setContentsMargins(12, 10, 12, 10)
        grid.setHorizontalSpacing(10)
        grid.setVerticalSpacing(8)
        grid.setColumnStretch(1, 1)

        # Scope
        scope_title = QLabel("包含范围：", opts_card)
        scope_title.setObjectName("SectionLabel")
        grid.addWidget(scope_title, 0, 0, Qt.AlignmentFlag.AlignTop)

        scope_box = QVBoxLayout()
        scope_box.setSpacing(3)
        self.scope_group = QButtonGroup(self)
        self._scope_radios: dict[str, QRadioButton] = {}
        for key, label in query_logic.EXPORT_SCOPES:
            radio = QRadioButton(label, opts_card)
            radio.setChecked(key == "direct_children")
            self.scope_group.addButton(radio)
            self._scope_radios[key] = radio
            self._option_widgets.append(radio)
            scope_box.addWidget(radio)

        code_list_row = QHBoxLayout()
        code_list_row.setSpacing(8)
        code_radio = QRadioButton(
            "按图号清单导出（粘贴 ERP / Excel 列）", opts_card
        )
        code_radio.setChecked(self._activate_code_list or (not bool(self.root_identity)))
        self.scope_group.addButton(code_radio)
        self._scope_radios["code_list"] = code_radio
        self._option_widgets.append(code_radio)
        code_list_row.addWidget(code_radio)

        self.paste_list_button = QPushButton("按图号清单…", opts_card)
        self.paste_list_button.setProperty("mini", "true")
        self.paste_list_button.clicked.connect(
            lambda _checked=False: self._activate_code_list_mode()
        )
        self._option_widgets.append(self.paste_list_button)
        code_list_row.addWidget(self.paste_list_button)
        code_list_row.addStretch(1)
        scope_box.addLayout(code_list_row)

        self.code_list_panel = QFrame(opts_card)
        code_panel_layout = QVBoxLayout(self.code_list_panel)
        code_panel_layout.setContentsMargins(20, 4, 0, 2)
        code_panel_layout.setSpacing(4)

        self.code_list_edit = QPlainTextEdit(self.code_list_panel)
        self.code_list_edit.setFixedHeight(88)
        self.code_list_edit.setPlaceholderText(
            "每行一个图号，可直接从 K3 ERP / Excel 复制一列粘贴…"
        )
        self.code_list_edit.textChanged.connect(
            self._update_code_list_count
        )
        self._option_widgets.append(self.code_list_edit)
        code_panel_layout.addWidget(self.code_list_edit)

        code_tools = QHBoxLayout()
        code_tools.setSpacing(6)
        self.code_list_count_label = QLabel("已识别 0 个图号", self.code_list_panel)
        self.code_list_count_label.setObjectName("MutedLabel")
        code_tools.addWidget(self.code_list_count_label, 1)

        self.paste_clipboard_button = QPushButton(
            "从剪贴板粘贴", self.code_list_panel
        )
        self.paste_clipboard_button.setProperty("mini", "true")
        self.paste_clipboard_button.clicked.connect(
            lambda _checked=False: self._paste_codes_from_clipboard()
        )
        self._option_widgets.append(self.paste_clipboard_button)
        code_tools.addWidget(self.paste_clipboard_button)

        self.clear_codes_button = QPushButton("清空", self.code_list_panel)
        self.clear_codes_button.setProperty("mini", "true")
        self.clear_codes_button.clicked.connect(
            lambda _checked=False: self._clear_code_list_text()
        )
        self._option_widgets.append(self.clear_codes_button)
        code_tools.addWidget(self.clear_codes_button)
        code_panel_layout.addLayout(code_tools)

        if self._initial_code_list:
            self.code_list_edit.setPlainText("\n".join(self._initial_code_list))
            self._update_code_list_count()

        self.code_list_panel.setVisible(code_radio.isChecked())
        for r in self._scope_radios.values():
            r.toggled.connect(self._on_scope_toggled)
        scope_box.addWidget(self.code_list_panel)
        grid.addLayout(scope_box, 0, 1)

        # Categories
        cat_title = QLabel("文档分类：", opts_card)
        cat_title.setObjectName("SectionLabel")
        grid.addWidget(cat_title, 1, 0, Qt.AlignmentFlag.AlignVCenter)

        cat_box = QHBoxLayout()
        cat_box.setSpacing(12)
        self._category_checks: dict[str, QCheckBox] = {}
        for key, label in query_logic.DOCUMENT_TABS:
            chk = QCheckBox(label, opts_card)
            chk.setChecked(key in ("drawing", "process"))
            self._category_checks[key] = chk
            self._option_widgets.append(chk)
            cat_box.addWidget(chk)
        cat_box.addStretch(1)
        grid.addLayout(cat_box, 1, 1)

        # File types
        type_title = QLabel("文件格式：", opts_card)
        type_title.setObjectName("SectionLabel")
        grid.addWidget(type_title, 2, 0, Qt.AlignmentFlag.AlignVCenter)

        type_box = QHBoxLayout()
        type_box.setSpacing(12)
        self.file_type_group = QButtonGroup(self)
        self._file_type_radios: dict[str, QRadioButton] = {}
        for key, label in query_logic.EXPORT_FILE_TYPES:
            radio = QRadioButton(label, opts_card)
            radio.setChecked(key == "pdf_only")
            self.file_type_group.addButton(radio)
            self._file_type_radios[key] = radio
            self._option_widgets.append(radio)
            type_box.addWidget(radio)
        type_box.addStretch(1)
        grid.addLayout(type_box, 2, 1)

        # State filter
        state_title = QLabel("状态过滤：", opts_card)
        state_title.setObjectName("SectionLabel")
        grid.addWidget(state_title, 3, 0, Qt.AlignmentFlag.AlignVCenter)

        state_box = QHBoxLayout()
        state_box.setSpacing(12)
        self.state_group = QButtonGroup(self)
        self._state_radios: dict[str, QRadioButton] = {}
        for key, label in query_logic.EXPORT_STATE_FILTERS:
            radio = QRadioButton(label, opts_card)
            radio.setChecked(key == "all")
            self.state_group.addButton(radio)
            self._state_radios[key] = radio
            self._option_widgets.append(radio)
            state_box.addWidget(radio)
        state_box.addStretch(1)
        grid.addLayout(state_box, 3, 1)

        # Output dir
        dir_title = QLabel("导出目录：", opts_card)
        dir_title.setObjectName("SectionLabel")
        grid.addWidget(dir_title, 4, 0, Qt.AlignmentFlag.AlignVCenter)

        dir_row = QHBoxLayout()
        dir_row.setSpacing(6)
        saved_dir = str(config.load().get("last_export_dir") or "").strip()
        default_dir = (
            saved_dir
            if saved_dir and os.path.isdir(saved_dir)
            else os.path.join(os.path.expanduser("~"), "Desktop")
        )
        if not os.path.isdir(default_dir):
            default_dir = os.path.expanduser("~")
        self.output_dir_edit = QLineEdit(default_dir, opts_card)
        self._option_widgets.append(self.output_dir_edit)
        dir_row.addWidget(self.output_dir_edit, 1)

        self.browse_button = QPushButton("浏览…", opts_card)
        self.browse_button.clicked.connect(
            lambda _checked=False: self._choose_dir()
        )
        self._option_widgets.append(self.browse_button)
        dir_row.addWidget(self.browse_button)
        grid.addLayout(dir_row, 4, 1)

        # Layout & extras
        out_title = QLabel("输出整理：", opts_card)
        out_title.setObjectName("SectionLabel")
        grid.addWidget(out_title, 5, 0, Qt.AlignmentFlag.AlignTop)

        out_box = QVBoxLayout()
        out_box.setSpacing(5)
        layout_row = QHBoxLayout()
        layout_row.setSpacing(14)
        self.layout_group = QButtonGroup(self)
        self.flat_radio = QRadioButton("平面文件夹", opts_card)
        self.flat_radio.setToolTip("全部放在同一文件夹（便于打包发图）")
        self.flat_radio.setChecked(True)
        self.by_part_radio = QRadioButton("按零件分子文件夹", opts_card)
        self.layout_group.addButton(self.flat_radio)
        self.layout_group.addButton(self.by_part_radio)
        self._option_widgets.extend([self.flat_radio, self.by_part_radio])
        layout_row.addWidget(self.flat_radio)
        layout_row.addWidget(self.by_part_radio)
        layout_row.addStretch(1)
        out_box.addLayout(layout_row)

        extra_row = QHBoxLayout()
        extra_row.setSpacing(14)
        self.manifest_check = QCheckBox(
            "生成导出清单 (export_manifest.csv)", opts_card
        )
        self.manifest_check.setChecked(True)
        self.zip_check = QCheckBox("导出完成后压缩为 ZIP 包", opts_card)
        self.zip_check.setChecked(False)
        self.latest_only_check = QCheckBox(
            "只导出最新版本（同图号多条记录时取最新）", opts_card
        )
        self.latest_only_check.setChecked(True)
        self.latest_only_check.setToolTip(
            "同一图号若同时存在多条文档记录，仅导出创建时间/版次最新的一条。"
        )
        self._option_widgets.extend(
            [self.manifest_check, self.zip_check, self.latest_only_check]
        )
        extra_row.addWidget(self.manifest_check)
        extra_row.addWidget(self.zip_check)
        extra_row.addWidget(self.latest_only_check)
        extra_row.addStretch(1)
        out_box.addLayout(extra_row)
        grid.addLayout(out_box, 5, 1)

        outer.addWidget(opts_card)

        # Progress Card
        prog_card = QFrame(self)
        prog_card.setObjectName("CardPanel")
        prog_layout = QVBoxLayout(prog_card)
        prog_layout.setContentsMargins(12, 8, 12, 10)
        prog_layout.setSpacing(6)

        self.progress_label = QLabel("选择条件后点击“开始导出”。", prog_card)
        prog_layout.addWidget(self.progress_label)

        self.progress_bar = QProgressBar(prog_card)
        self.progress_bar.setRange(0, 100)
        self.progress_bar.setValue(0)
        self.progress_bar.setTextVisible(False)
        prog_layout.addWidget(self.progress_bar)
        outer.addWidget(prog_card)

        # Log Card
        log_card = QFrame(self)
        log_card.setObjectName("CardPanel")
        log_layout = QVBoxLayout(log_card)
        log_layout.setContentsMargins(10, 8, 10, 8)
        self.result_log = QPlainTextEdit(log_card)
        self.result_log.setReadOnly(True)
        self.result_log.setMinimumHeight(130)
        log_layout.addWidget(self.result_log)
        outer.addWidget(log_card, 1)

        # Footer Row
        btn_row = QHBoxLayout()
        self.open_dir_button = QPushButton("打开导出文件夹", self)
        self.open_dir_button.setEnabled(False)
        self.open_dir_button.clicked.connect(
            lambda _checked=False: self._open_export_folder()
        )
        btn_row.addWidget(self.open_dir_button)

        btn_row.addStretch(1)

        self.start_button = QPushButton("开始导出", self)
        self.start_button.setObjectName("PrimaryButton")
        self.start_button.clicked.connect(
            lambda _checked=False: self._start_export()
        )
        btn_row.addWidget(self.start_button)

        self.close_button = QPushButton("关闭", self)
        self.close_button.clicked.connect(
            lambda _checked=False: self._request_close()
        )
        btn_row.addWidget(self.close_button)
        outer.addLayout(btn_row)

    def _get_service(self) -> CaxaQueryService:
        if self._service is not None:
            return self._service
        if self._service_provider is not None:
            return self._service_provider()
        self._service = CaxaQueryService()
        return self._service

    def _append_log(self, text: str) -> None:
        self.result_log.appendPlainText(str(text))

    def _choose_dir(self) -> None:
        current = self.output_dir_edit.text().strip() or os.path.expanduser("~")
        chosen = QFileDialog.getExistingDirectory(
            self, "选择图纸导出保存目录", current
        )
        if chosen:
            self.output_dir_edit.setText(chosen)

    def _remember_output_dir(self, output_dir: str) -> None:
        path = os.path.abspath(os.path.expanduser(str(output_dir or "").strip()))
        if not path:
            return
        try:
            latest = config.load()
            latest["last_export_dir"] = path
            config.save(latest)
        except Exception:
            pass

    def _selected_radio_key(self, radios: dict[str, QRadioButton], default: str) -> str:
        for key, radio in radios.items():
            if radio.isChecked():
                return key
        return default

    def _set_controls_enabled(self, enabled: bool) -> None:
        for widget in self._option_widgets:
            widget.setEnabled(enabled)
        self.start_button.setEnabled(enabled)

    def _activate_code_list_mode(self) -> None:
        self._scope_radios["code_list"].setChecked(True)
        self.code_list_panel.setVisible(True)
        self.code_list_edit.setFocus()

    def _on_scope_toggled(self) -> None:
        is_code_list = self._scope_radios["code_list"].isChecked()
        self.code_list_panel.setVisible(is_code_list)

    def _paste_codes_from_clipboard(self) -> None:
        cb = QApplication.clipboard()
        text = cb.text() if cb is not None else ""
        if text:
            self.code_list_edit.setPlainText(text)
        self.code_list_edit.setFocus()

    def _parsed_code_list(self) -> list[str]:
        return query_logic.parse_export_code_list(
            self.code_list_edit.toPlainText()
        )

    def _update_code_list_count(self) -> None:
        codes = self._parsed_code_list()
        self.code_list_count_label.setText("已识别 %d 个图号" % len(codes))

    def _start_export(self) -> None:
        if self._running:
            return
        scope = self._selected_radio_key(
            self._scope_radios, "direct_children"
        )
        codes: list[str] = []
        if scope == "code_list":
            codes = self._parsed_code_list()
            if not codes:
                QMessageBox.warning(
                    self, "打包导出图纸", "请先粘贴或输入至少一个零件图号。"
                )
                return
        elif not self.root_identity:
            QMessageBox.warning(
                self, "打包导出图纸", "当前未选中根零件，请使用“按图号清单导出”。"
            )
            return
        categories = [
            key for key, chk in self._category_checks.items() if chk.isChecked()
        ]
        if not categories:
            QMessageBox.warning(self, "打包导出图纸", "请至少勾选一类文档。")
            return
        output_dir = self.output_dir_edit.text().strip()
        if not output_dir:
            QMessageBox.warning(self, "打包导出图纸", "请选择导出目录。")
            return
        self._remember_output_dir(output_dir)

        options = {
            "scope": scope,
            "codes": codes,
            "categories": categories,
            "file_type_mode": self._selected_radio_key(
                self._file_type_radios, "pdf_only"
            ),
            "state_filter": self._selected_radio_key(
                self._state_radios, "all"
            ),
            "layout": "by_part" if self.by_part_radio.isChecked() else "flat",
            "write_manifest": self.manifest_check.isChecked(),
            "create_zip": self.zip_check.isChecked(),
            "latest_only": self.latest_only_check.isChecked(),
            "output_dir": output_dir,
        }

        self._cancel_event.clear()
        self._running = True
        self._set_controls_enabled(False)
        self.open_dir_button.setEnabled(False)
        self.close_button.setText("取消导出")
        self.result_log.clear()
        self.progress_bar.setRange(0, 0)
        if scope == "code_list":
            self._append_log("开始按图号清单导出：共 %d 个图号" % len(codes))
        else:
            self._append_log("开始导出：%s %s" % (self.root_identity, self.root_name))

        def _worker(progress_cb):
            service = self._get_service()
            service.connect(self.settings)
            if options["scope"] == "code_list":
                return service.export_drawings_by_code_list(
                    options["codes"],
                    options["output_dir"],
                    categories=options["categories"],
                    file_type_mode=options["file_type_mode"],
                    state_filter=options["state_filter"],
                    layout=options["layout"],
                    write_manifest=options["write_manifest"],
                    create_zip=options["create_zip"],
                    latest_only=options["latest_only"],
                    cancel_event=self._cancel_event,
                    progress_callback=progress_cb,
                )
            return service.export_drawings_package(
                self.root_identity,
                options["output_dir"],
                scope=options["scope"],
                categories=options["categories"],
                file_type_mode=options["file_type_mode"],
                state_filter=options["state_filter"],
                layout=options["layout"],
                write_manifest=options["write_manifest"],
                create_zip=options["create_zip"],
                latest_only=options["latest_only"],
                cancel_event=self._cancel_event,
                progress_callback=progress_cb,
            )

        run_in_daemon(
            _worker,
            on_progress=self._on_progress,
            on_result=self._on_export_done,
            on_error=self._on_export_error,
            pass_progress=True,
            parent=self,
            name="caxa-qt-export",
        )

    def _on_progress(self, payload: Any) -> None:
        if not isinstance(payload, tuple) or len(payload) != 4:
            return
        _phase, current, total, message = payload
        self.progress_label.setText(str(message or ""))
        if total and int(total) > 0:
            self.progress_bar.setRange(0, int(total))
            self.progress_bar.setValue(min(int(current), int(total)))
        else:
            self.progress_bar.setRange(0, 0)

    def _finish_running_state(self) -> None:
        self._running = False
        self._set_controls_enabled(True)
        self.close_button.setText("关闭")

    def _on_export_done(self, summary: dict[str, Any]) -> None:
        self._finish_running_state()
        self._last_export_dir = str(summary.get("export_dir") or "")
        self._last_zip_path = str(summary.get("zip_path") or "")
        if self._last_export_dir and os.path.isdir(self._last_export_dir):
            self.open_dir_button.setEnabled(True)

        if summary.get("cancelled"):
            self.progress_bar.setRange(0, 100)
            self.progress_bar.setValue(0)
            self.progress_label.setText(
                "已取消导出（已导出 %d 份文档）。" % summary.get("exported_count", 0)
            )
        else:
            self.progress_bar.setRange(0, 100)
            self.progress_bar.setValue(100)
            self.progress_label.setText(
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
        latest_skipped = int(summary.get("version_duplicates_skipped") or 0)
        if latest_skipped:
            self._append_log(
                "仅导出最新版本：跳过旧版本文档 %d 份" % latest_skipped
            )
        self._append_log("输出目录：%s" % self._last_export_dir)
        missing_codes = summary.get("missing_codes") or []
        if missing_codes:
            self._append_log("未找到零件（%d）：%s" % (len(missing_codes), ", ".join(missing_codes)))
        no_doc_codes = summary.get("no_doc_codes") or []
        if no_doc_codes:
            self._append_log("无符合条件文档（%d）：%s" % (len(no_doc_codes), ", ".join(no_doc_codes)))
        if summary.get("manifest_path"):
            self._append_log("导出清单：%s" % summary["manifest_path"])
        if self._last_zip_path:
            self._append_log("ZIP 压缩包：%s" % self._last_zip_path)
        for err in summary.get("errors") or []:
            self._append_log("[失败] %s" % err)

    def _on_export_error(self, exc: Exception) -> None:
        self._finish_running_state()
        self.progress_bar.setRange(0, 100)
        self.progress_bar.setValue(0)
        self.progress_label.setText("导出失败：%s" % exc)
        self._append_log("[错误] %s" % exc)
        QMessageBox.critical(self, "打包导出失败", str(exc))

    def _open_export_folder(self) -> None:
        if self._last_export_dir and os.path.isdir(self._last_export_dir):
            try:
                os.startfile(self._last_export_dir)
            except Exception as exc:
                QMessageBox.critical(self, "打开目录失败", str(exc))

    def _request_close(self) -> None:
        if self._running:
            self._cancel_event.set()
            self.progress_label.setText("正在取消当前导出，请稍候…")
            return
        self.reject()

    def reject(self) -> None:  # noqa: N802
        if self._running:
            self._cancel_event.set()
            self.progress_label.setText("正在取消当前导出，请稍候…")
            return
        super().reject()

    def closeEvent(self, event: QCloseEvent) -> None:  # noqa: N802
        if self._running:
            self._cancel_event.set()
            self.progress_label.setText("正在取消当前导出，请稍候…")
            event.ignore()
            return
        super().closeEvent(event)

    def _clear_code_list_text(self) -> None:
        self.code_list_edit.clear()
        if callable(self._on_clear_staged):
            self._on_clear_staged()


class QtUpgradeDrawingDialog(QDialog):
    """Single-drawing upgrade dialog with target info + local PDF preview."""

    def __init__(
        self,
        parent: QWidget | None = None,
        *,
        target_code: str,
        target_name: str = "",
        target_kind: str = "",
        target_machine: str = "",
        target_filename: str = "",
        series_product_name: str = "",
        series_product_folder: str = "",
        local_pdf_path: str,
        upload_settings: dict[str, Any],
        service_provider: Callable[[], CaxaQueryService] | None = None,
        query_settings: dict[str, Any] | None = None,
        current_document: dict[str, Any] | None = None,
        target_part_id: int | None = None,
    ):
        super().__init__(parent)
        self._target_code = drawing_bundle.normalize_code(target_code)
        inferred_kind, inferred_machine = drawing_bundle.infer_kind(self._target_code)
        resolved_kind = target_kind or inferred_kind
        if resolved_kind not in drawing_bundle.ITEM_KINDS:
            doc_class = int(
                (current_document or {}).get("class_id") or 0
            ) if isinstance(current_document, dict) else 0
            resolved_kind = "process_doc" if doc_class == 1003 else "component"
        self._target_kind = resolved_kind
        self._target_machine = (
            drawing_bundle.normalize_code(target_machine)
            or inferred_machine
            or ""
        )
        self._target_name = (
            ""
            if drawing_bundle.is_single_letter_process_code(self._target_code)
            else str(target_name or "").strip()
        )
        self._fixed_target_filename = str(target_filename or "").strip()
        self._series_product_name = str(series_product_name or "").strip()
        self._series_product_folder = str(series_product_folder or "").strip()
        self._local_pdf_path = str(local_pdf_path or "")
        self._upload_settings = dict(upload_settings or {})
        self._service_provider = service_provider
        self._query_settings = dict(query_settings) if isinstance(query_settings, dict) else None
        self._current_document = (
            dict(current_document) if isinstance(current_document, dict) else None
        )
        self._target_part_id = int(target_part_id or 0) or None

        self._temp_dir = tempfile.mkdtemp(prefix="caxa_upgrade_preview_")
        self._render_request = 0
        self._caxa_request_id = 0
        self._target_token = self._compute_target_token()
        self._caxa_loaded_token: tuple[str, int, int] | None = None
        self._caxa_doc: dict[str, Any] | None = None
        self._caxa_pdf_path: str = ""
        self._caxa_iterator_no: str = ""
        self._caxa_doc_type_text: str = ""
        self._closed = False
        self._result_item: dict[str, Any] | None = None

        self.setWindowTitle("为此图纸升版 · %s" % self._target_code)
        self.resize(1040, 680)
        self.setMinimumSize(820, 520)

        self._build_ui()
        self._refresh_target_summary()
        self._update_caxa_meta_label()
        self._load_local_pdf(self._local_pdf_path)

    def _compute_target_token(self) -> tuple[str, int, int]:
        doc_id = int((self._current_document or {}).get("object_id") or 0)
        part_id = int(self._target_part_id or 0)
        return (self._target_code, part_id, doc_id)

    def _build_ui(self) -> None:
        outer = QVBoxLayout(self)
        outer.setContentsMargins(12, 12, 12, 12)
        outer.setSpacing(8)

        splitter = QSplitter(Qt.Orientation.Horizontal, self)

        # Left pane: code, name, expected filename, upload config summary
        left_widget = QFrame(splitter)
        left_widget.setObjectName("CardPanel")
        left_layout = QVBoxLayout(left_widget)
        left_layout.setContentsMargins(14, 12, 14, 12)
        left_layout.setSpacing(10)

        title = QLabel("单图升版确认", left_widget)
        title.setObjectName("TitleLabel")
        left_layout.addWidget(title)

        info_grid = QGridLayout()
        info_grid.setHorizontalSpacing(10)
        info_grid.setVerticalSpacing(8)
        info_grid.setColumnStretch(1, 1)

        info_grid.addWidget(self._section_label("目标图号", left_widget), 0, 0)
        self.code_edit = QLineEdit(self._target_code, left_widget)
        self.code_edit.setReadOnly(True)
        info_grid.addWidget(self.code_edit, 0, 1)

        info_grid.addWidget(self._section_label("图样名称", left_widget), 1, 0)
        self.name_edit = QLineEdit(self._target_name, left_widget)
        if drawing_bundle.is_single_letter_process_code(self._target_code):
            self.name_edit.setReadOnly(True)
            self.name_edit.setPlaceholderText("单字母工艺文档不带名称")
        elif self._target_name:
            self.name_edit.setReadOnly(True)
        else:
            self.name_edit.setPlaceholderText("数字图号缺少名称，请补全以便写入规范文件名")
            self.name_edit.textChanged.connect(self._refresh_target_summary)
        info_grid.addWidget(self.name_edit, 1, 1)

        info_grid.addWidget(self._section_label("文档类型", left_widget), 2, 0)
        kind_text = drawing_bundle.ITEM_KIND_LABELS.get(
            self._target_kind, self._target_kind
        )
        self.kind_label = QLabel(kind_text, left_widget)
        info_grid.addWidget(self.kind_label, 2, 1)

        info_grid.addWidget(self._section_label("写入文件名", left_widget), 3, 0)
        self.expected_filename_edit = QLineEdit("", left_widget)
        self.expected_filename_edit.setReadOnly(True)
        info_grid.addWidget(self.expected_filename_edit, 3, 1)

        info_grid.addWidget(self._section_label("本地文件", left_widget), 4, 0)
        file_row = QHBoxLayout()
        file_row.setSpacing(6)
        self.local_file_edit = QLineEdit(self._local_pdf_path, left_widget)
        self.local_file_edit.setReadOnly(True)
        file_row.addWidget(self.local_file_edit, 1)
        self.rechoose_button = QPushButton("重选…", left_widget)
        self.rechoose_button.setProperty("mini", "true")
        self.rechoose_button.clicked.connect(self._rechoose_file)
        file_row.addWidget(self.rechoose_button)
        info_grid.addLayout(file_row, 4, 1)

        left_layout.addLayout(info_grid)

        self.info_badge = QLabel("", left_widget)
        self.info_badge.setObjectName("BadgeInfo")
        self.info_badge.setWordWrap(True)
        left_layout.addWidget(self.info_badge)
        self.mismatch_badge = self.info_badge

        cfg_frame = QFrame(left_widget)
        cfg_frame.setObjectName("CardPanel")
        cfg_layout = QVBoxLayout(cfg_frame)
        cfg_layout.setContentsMargins(10, 8, 10, 8)
        cfg_layout.setSpacing(4)
        cfg_title = QLabel("将沿用上传页配置发起升版", cfg_frame)
        cfg_title.setObjectName("SectionLabel")
        cfg_layout.addWidget(cfg_title)

        ip = str(self._upload_settings.get("ip") or "")
        port = str(self._upload_settings.get("port") or "")
        user = str(self._upload_settings.get("user") or "")
        start_wf = bool(self._upload_settings.get("start_workflow"))
        performer = str(self._upload_settings.get("performer") or "").strip()
        wf_text = (
            "是（审核人：%s）" % (performer or "未填写！")
            if start_wf
            else "否（仅升版上传，不发起流程）"
        )
        cfg_lines = [
            "CAXA 服务器：%s@%s:%s" % (user or "-", ip or "-", port or "-"),
            "处理策略：升版（为已有图纸追加版次，仅升版不改借用关系）",
            "发起“审核打印”流程：%s" % wf_text,
        ]
        self.cfg_summary_label = QLabel("\n".join(cfg_lines), cfg_frame)
        self.cfg_summary_label.setObjectName("MutedLabel")
        self.cfg_summary_label.setWordWrap(True)
        cfg_layout.addWidget(self.cfg_summary_label)
        left_layout.addWidget(cfg_frame)

        self.preview_status_label = QLabel("", left_widget)
        self.preview_status_label.setObjectName("MutedLabel")
        self.preview_status_label.setWordWrap(True)
        left_layout.addWidget(self.preview_status_label)

        left_layout.addStretch(1)

        btn_row = QHBoxLayout()
        btn_row.addStretch(1)
        self.confirm_button = QPushButton("确认升版", left_widget)
        self.confirm_button.setObjectName("PrimaryButton")
        self.confirm_button.setDefault(True)
        self.confirm_button.clicked.connect(self._confirm_upgrade)
        btn_row.addWidget(self.confirm_button)

        self.cancel_button = QPushButton("取消", left_widget)
        self.cancel_button.clicked.connect(self.reject)
        btn_row.addWidget(self.cancel_button)
        left_layout.addLayout(btn_row)

        # Right pane: local PDF preview + collapsible side-by-side CAXA current version
        right_widget = QFrame(splitter)
        right_widget.setObjectName("CardPanel")
        right_layout = QVBoxLayout(right_widget)
        right_layout.setContentsMargins(10, 10, 10, 10)
        right_layout.setSpacing(6)

        preview_bar = QHBoxLayout()
        preview_bar.setSpacing(8)
        preview_title = QLabel("待上传本地图纸预览", right_widget)
        preview_title.setObjectName("SectionLabel")
        preview_bar.addWidget(preview_title)
        preview_bar.addStretch(1)

        self.compare_toggle_button = QPushButton("对照 CAXA 当前版", right_widget)
        self.compare_toggle_button.setProperty("mini", "true")
        self.compare_toggle_button.setCheckable(True)
        self.compare_toggle_button.setChecked(False)
        self.compare_toggle_button.setToolTip(
            "只读读取 CAXA 现网当前版，与左侧本地待上传 PDF 并排对照"
        )
        self.compare_toggle_button.toggled.connect(self._on_compare_toggled)
        preview_bar.addWidget(self.compare_toggle_button)
        right_layout.addLayout(preview_bar)

        self.preview_splitter = QSplitter(Qt.Orientation.Horizontal, right_widget)

        self.local_preview_panel = QFrame(self.preview_splitter)
        local_layout = QVBoxLayout(self.local_preview_panel)
        local_layout.setContentsMargins(0, 0, 0, 0)
        local_layout.setSpacing(4)
        self.local_source_label = QLabel("来源：本地待上传 PDF", self.local_preview_panel)
        self.local_source_label.setObjectName("BadgeInfo")
        self.local_source_label.setWordWrap(True)
        local_layout.addWidget(self.local_source_label)

        self.preview_widget = QtPdfPreviewWidget(self.local_preview_panel)
        self.preview_widget.pageRequested.connect(self._render_pdf_page)
        local_layout.addWidget(self.preview_widget, 1)

        self.caxa_compare_panel = QFrame(self.preview_splitter)
        caxa_layout = QVBoxLayout(self.caxa_compare_panel)
        caxa_layout.setContentsMargins(0, 0, 0, 0)
        caxa_layout.setSpacing(4)
        self.caxa_source_label = QLabel("来源：CAXA 现网当前版（只读）", self.caxa_compare_panel)
        self.caxa_source_label.setObjectName("BadgeFixture")
        self.caxa_source_label.setWordWrap(True)
        caxa_layout.addWidget(self.caxa_source_label)

        self.caxa_meta_label = QLabel("", self.caxa_compare_panel)
        self.caxa_meta_label.setObjectName("SectionLabel")
        self.caxa_meta_label.setWordWrap(True)
        caxa_layout.addWidget(self.caxa_meta_label)

        self.caxa_status_label = QLabel("", self.caxa_compare_panel)
        self.caxa_status_label.setObjectName("MutedLabel")
        self.caxa_status_label.setWordWrap(True)
        caxa_layout.addWidget(self.caxa_status_label)

        self.caxa_preview_widget = QtPdfPreviewWidget(self.caxa_compare_panel)
        self.caxa_preview_widget.pageRequested.connect(self._on_caxa_preview_page_requested)
        caxa_layout.addWidget(self.caxa_preview_widget, 1)

        self.preview_splitter.addWidget(self.local_preview_panel)
        self.preview_splitter.addWidget(self.caxa_compare_panel)
        self.preview_splitter.setStretchFactor(0, 1)
        self.preview_splitter.setStretchFactor(1, 1)
        self.caxa_compare_panel.hide()
        right_layout.addWidget(self.preview_splitter, 1)

        self.main_splitter = splitter
        splitter.addWidget(left_widget)
        splitter.addWidget(right_widget)
        splitter.setStretchFactor(0, 2)
        splitter.setStretchFactor(1, 3)
        outer.addWidget(splitter, 1)

    @staticmethod
    def _section_label(text: str, parent: QWidget) -> QLabel:
        lbl = QLabel(text, parent)
        lbl.setObjectName("SectionLabel")
        return lbl

    def _current_name(self) -> str:
        if drawing_bundle.is_single_letter_process_code(self._target_code):
            return ""
        return self.name_edit.text().strip()

    def _expected_target_filename(self) -> str:
        if self._fixed_target_filename:
            return self._fixed_target_filename
        return drawing_bundle.expected_drawing_filename(
            self._target_code, self._current_name()
        )

    def _set_badge_style(self, object_name: str) -> None:
        if self.info_badge.objectName() != object_name:
            self.info_badge.setObjectName(object_name)
            style = self.info_badge.style()
            style.unpolish(self.info_badge)
            style.polish(self.info_badge)
            self.info_badge.update()

    def _refresh_target_summary(self) -> None:
        expected = self._expected_target_filename()
        self.expected_filename_edit.setText(expected)
        self.local_file_edit.setText(self._local_pdf_path)

        base_name = os.path.basename(self._local_pdf_path)
        if hasattr(self, "local_source_label"):
            self.local_source_label.setText(
                ("来源：本地待上传 PDF · %s" % base_name)
                if base_name
                else "来源：本地待上传 PDF（未选择文件）"
            )
        parsed_code, _parsed_name, _errs = drawing_bundle.parse_drawing_filename(
            base_name
        )
        if (
            parsed_code
            and drawing_bundle.is_valid_code(parsed_code)
            and parsed_code != self._target_code
        ):
            self._set_badge_style("BadgeWarn")
            self.info_badge.setText(
                "提示：本地文件名中带有图号 %s，请对照右侧预览图确认未选错文件；"
                "确认后仍将按「%s」升版。"
                % (parsed_code, expected)
            )
        else:
            self._set_badge_style("BadgeInfo")
            self.info_badge.setText(
                "免重命名直传：本地文件不会被改名，确认后将直接按「%s」写入 CAXA 升版，"
                "请对照右侧预览图确认图纸内容无误。"
                % expected
            )
        self.info_badge.setVisible(True)

    def _rechoose_file(self) -> None:
        chosen, _ = QFileDialog.getOpenFileName(
            self,
            "选择用于升版的本地 PDF",
            os.path.dirname(self._local_pdf_path) if self._local_pdf_path else "",
            "PDF (*.pdf)",
        )
        if chosen:
            self._local_pdf_path = chosen
            self._refresh_target_summary()
            self._load_local_pdf(chosen)

    def _load_local_pdf(self, pdf_path: str) -> None:
        self._render_pdf_page(0, pdf_path=pdf_path)

    def _render_pdf_page(
        self, page_index: int = 0, *, pdf_path: str | None = None
    ) -> None:
        target_pdf = pdf_path or self._local_pdf_path
        if not target_pdf or not os.path.isfile(target_pdf):
            self.preview_widget.clear_preview()
            self.preview_status_label.setText("本地 PDF 文件不存在：%s" % target_pdf)
            return
        self._render_request += 1
        request_id = self._render_request
        self.preview_status_label.setText("正在渲染第 %d 页预览…" % (int(page_index) + 1))

        def _worker():
            import pypdfium2 as pdfium
            from PIL import Image  # noqa: F401

            out_png = os.path.join(
                self._temp_dir, "req_%d_p%d.png" % (request_id, int(page_index))
            )
            document = pdfium.PdfDocument(target_pdf)
            page = None
            try:
                total = max(1, int(len(document)))
                idx = max(0, min(int(page_index), total - 1))
                out_png = os.path.join(
                    self._temp_dir, "req_%d_p%d.png" % (request_id, idx)
                )
                page = document[idx]
                w, h = page.get_size()
                scale = max(0.2, min(1600.0 / float(max(w, h, 1)), 2.5))
                bitmap = page.render(scale=scale)
                image = bitmap.to_pil().convert("RGB")
                image.save(out_png, "PNG")
                return (target_pdf, out_png, idx, total)
            finally:
                if page is not None:
                    try:
                        page.close()
                    except Exception:
                        pass
                try:
                    document.close()
                except Exception:
                    pass

        def _done(res):
            if self._closed or request_id != self._render_request:
                return
            r_pdf, out_png, idx, total = res
            self.preview_widget.set_preview(
                out_png,
                pdf_path=r_pdf,
                page_index=idx,
                page_count=total,
            )
            self.preview_status_label.setText(
                "预览就绪：共 %d 页（%s）" % (total, os.path.basename(r_pdf))
            )

        def _error(exc):
            if self._closed or request_id != self._render_request:
                return
            self.preview_widget.clear_preview()
            self.preview_status_label.setText("本地 PDF 渲染失败：%s" % exc)

        run_in_daemon(
            _worker,
            on_result=_done,
            on_error=_error,
            parent=self,
            name="caxa-qt-upgrade-preview",
        )

    def build_upgrade_item(self) -> dict[str, Any]:
        """Build a validated manifest item representing this single-drawing upgrade."""
        name = self._current_name()
        expected = self._expected_target_filename()
        digest, size = drawing_bundle.compute_fingerprint(self._local_pdf_path)
        item: dict[str, Any] = {
            "source": os.path.basename(self._local_pdf_path),
            "file_path": self._local_pdf_path,
            "code": self._target_code,
            "name": name,
            "kind": self._target_kind,
            "machine": self._target_machine,
            "target": expected,
            "ok": True,
            "upload_sel": True,
            "existing_original": True,
            "explicit_upgrade": True,
            "single_document_upgrade": True,
            "target_part_id": int(self._target_part_id or 0),
            "upgrade_only": self._target_kind == "component",
            "series_product_name": self._series_product_name,
            "series_product_folder": self._series_product_folder,
            "sha256": digest,
            "size": size,
            "fingerprint_source": "single_upgrade",
            "status": "待上传",
        }
        return item

    def _confirm_upgrade(self) -> None:
        if not self._local_pdf_path or not os.path.isfile(self._local_pdf_path):
            QMessageBox.warning(self, "无法升版", "请选择有效的本地 PDF 文件。")
            return
        try:
            candidate = self.build_upgrade_item()
        except Exception as exc:
            QMessageBox.warning(self, "读取本地文件失败", str(exc))
            return
        problems = drawing_bundle.item_problems(candidate, check_content=True)
        if problems:
            QMessageBox.warning(self, "参数校验未通过", "；".join(problems))
            return
        if self._upload_settings.get("start_workflow") and not str(
            self._upload_settings.get("performer") or ""
        ).strip():
            QMessageBox.warning(
                self,
                "缺少流程审核人",
                "上传页已勾选“上传成功后发起审核打印流程”，但未填写审核人姓名；"
                "请先在上传页填写审核人或取消勾选流程后再升版。",
            )
            return
        self._result_item = candidate
        self.accept()

    def upgrade_manifest_item(self) -> dict[str, Any] | None:
        return dict(self._result_item) if self._result_item is not None else None

    @staticmethod
    def _format_doc_type_label(doc: dict[str, Any] | None, target_kind: str) -> str:
        if isinstance(doc, dict):
            cls_name = str(doc.get("class_name") or "").strip()
            cls_id_raw = doc.get("class_id")
            try:
                cls_id = int(cls_id_raw) if cls_id_raw not in (None, "") else 0
            except (TypeError, ValueError):
                cls_id = 0
            if cls_id == 1003 or cls_name.casefold() == "cappdocument":
                return "CappDocument（工艺文档）"
            if cls_id == 1002 or cls_name.casefold() == "drawing":
                return "Drawing（设计图纸）"
            if cls_name:
                return cls_name
        if target_kind == "process_doc":
            return "CappDocument（工艺文档）"
        return drawing_bundle.ITEM_KIND_LABELS.get(target_kind, target_kind or "Drawing")

    @staticmethod
    def _find_selected_document(
        documents: list[dict[str, Any]], selected: dict[str, Any]
    ) -> dict[str, Any] | None:
        object_id = int(selected.get("object_id") or 0)
        class_id = int(selected.get("class_id") or 0)
        if not object_id or not class_id:
            return None
        return next(
            (
                row for row in documents
                if int(row.get("object_id") or 0) == object_id
                and int(row.get("class_id") or 0) == class_id
            ),
            None,
        )

    def _update_caxa_meta_label(self) -> None:
        if not hasattr(self, "caxa_meta_label"):
            return
        doc_type = self._caxa_doc_type_text or self._format_doc_type_label(
            self._current_document or self._caxa_doc, self._target_kind
        )
        itr = self._caxa_iterator_no
        if not itr and self._caxa_loaded_token == self._target_token:
            itr = "未能精确确认"
        self.caxa_meta_label.setText(
            "图号：%s ｜ 文档类型：%s ｜ 版次：%s"
            % (self._target_code or "-", doc_type or "-", itr or "待读取")
        )

    def _on_compare_toggled(self, checked: bool) -> None:
        if checked:
            self.compare_toggle_button.setText("收起 CAXA 对照")
            self.caxa_compare_panel.show()
            if self.width() < 1220:
                self.resize(max(self.width(), 1260), max(self.height(), 720))
            total_w = max(600, self.preview_splitter.width())
            half = max(280, total_w // 2)
            self.preview_splitter.setSizes([half, total_w - half])
            if self._caxa_loaded_token != self._target_token:
                self._request_caxa_compare(page_index=0)
        else:
            self.compare_toggle_button.setText("对照 CAXA 当前版")
            self.caxa_compare_panel.hide()

    def set_target(
        self,
        *,
        target_code: str,
        target_name: str = "",
        target_kind: str = "",
        target_machine: str = "",
        target_filename: str = "",
        series_product_name: str = "",
        series_product_folder: str = "",
        current_document: dict[str, Any] | None = None,
        target_part_id: int | None = None,
    ) -> None:
        """Switch the dialog target safely and invalidate any in-flight CAXA preview reads."""
        self._target_code = drawing_bundle.normalize_code(target_code)
        inferred_kind, inferred_machine = drawing_bundle.infer_kind(self._target_code)
        resolved_kind = target_kind or inferred_kind
        if resolved_kind not in drawing_bundle.ITEM_KINDS:
            doc_class = (
                int(current_document.get("class_id") or 0)
                if isinstance(current_document, dict)
                else 0
            )
            resolved_kind = "process_doc" if doc_class == 1003 else "component"
        self._target_kind = resolved_kind
        self._target_machine = (
            drawing_bundle.normalize_code(target_machine)
            or inferred_machine
            or ""
        )
        self._target_name = (
            ""
            if drawing_bundle.is_single_letter_process_code(self._target_code)
            else str(target_name or "").strip()
        )
        self._fixed_target_filename = str(target_filename or "").strip()
        self._series_product_name = str(series_product_name or "").strip()
        self._series_product_folder = str(series_product_folder or "").strip()
        self._current_document = (
            dict(current_document) if isinstance(current_document, dict) else None
        )
        self._target_part_id = int(target_part_id or 0) or None

        self._caxa_request_id += 1
        self._target_token = self._compute_target_token()
        self._caxa_loaded_token = None
        self._caxa_doc = None
        self._caxa_pdf_path = ""
        self._caxa_iterator_no = ""
        self._caxa_doc_type_text = ""
        self.caxa_preview_widget.clear_preview()

        self.setWindowTitle("为此图纸升版 · %s" % self._target_code)
        self.code_edit.setText(self._target_code)
        self.name_edit.blockSignals(True)
        try:
            self.name_edit.setText(self._target_name)
        finally:
            self.name_edit.blockSignals(False)
        kind_text = drawing_bundle.ITEM_KIND_LABELS.get(
            self._target_kind, self._target_kind
        )
        self.kind_label.setText(kind_text)
        self._refresh_target_summary()
        self._update_caxa_meta_label()
        self.caxa_status_label.setText("")

        if self.compare_toggle_button.isChecked():
            self._request_caxa_compare(page_index=0)

    def _on_caxa_preview_page_requested(self, target_index: int) -> None:
        cached = self._caxa_pdf_path if (self._caxa_pdf_path and os.path.isfile(self._caxa_pdf_path)) else None
        self._request_caxa_compare(page_index=target_index, existing_pdf_path=cached)

    def _request_caxa_compare(
        self, page_index: int = 0, *, existing_pdf_path: str | None = None
    ) -> None:
        if self._closed:
            return
        self._caxa_request_id += 1
        request_id = self._caxa_request_id
        token = self._target_token
        target_kind = self._target_kind
        part_id_hint = int(self._target_part_id or 0)
        preferred_doc = dict(self._current_document) if self._current_document else None
        cached_doc = dict(self._caxa_doc) if self._caxa_doc else None
        cached_itr = self._caxa_iterator_no

        if not callable(self._service_provider) or not isinstance(self._query_settings, dict):
            self.caxa_preview_widget.clear_preview()
            self._update_caxa_meta_label()
            self.caxa_status_label.setText("未提供只读查询连接配置，无法读取 CAXA 现网当前版。")
            return

        query_settings = dict(self._query_settings)
        service_provider = self._service_provider
        self.caxa_status_label.setText("正在后台只读读取 CAXA 当前版…")
        self._update_caxa_meta_label()

        def _worker():
            service = service_provider()
            service.connect(query_settings)

            if existing_pdf_path and cached_doc:
                doc = cached_doc
            elif part_id_hint > 0 and preferred_doc:
                doc = self._find_selected_document(
                    service.documents(part_id_hint), preferred_doc
                )
            else:
                doc = None
            if doc is None:
                return {
                    "found": False,
                    "doc_type": self._format_doc_type_label(preferred_doc, target_kind),
                }

            version_id = None
            itr = cached_itr if existing_pdf_path else ""
            if not existing_pdf_path:
                info = service.drawing_history_info(part_id_hint, doc)
                current_itr = str(info.get("iterator_no") or "").strip()
                if current_itr:
                    version_ids = {
                        int(row["object_id"])
                        for row in (info.get("history") or [])
                        if str(row.get("iterator_no") or "").strip().casefold()
                        == current_itr.casefold()
                        and int(row.get("object_id") or 0) > 0
                    }
                    if len(version_ids) == 1:
                        version_id = version_ids.pop()
                        itr = current_itr

            doc_type = self._format_doc_type_label(doc, target_kind)
            is_pdf = query_logic.is_pdf_document(doc)
            if not is_pdf:
                return {
                    "found": True,
                    "doc": doc,
                    "iterator_no": itr,
                    "doc_type": doc_type,
                    "is_pdf": False,
                    "pdf_path": "",
                    "preview_path": "",
                    "page_index": 0,
                    "page_count": 0,
                }

            pdf_path = (
                existing_pdf_path
                if (existing_pdf_path and os.path.isfile(existing_pdf_path))
                else service.download_version(doc, version_object_id=version_id)
            )
            preview_path, actual_index, total_pages = service.render_pdf_page(
                pdf_path, page_index=int(page_index)
            )
            return {
                "found": True,
                "doc": doc,
                "iterator_no": itr,
                "doc_type": doc_type,
                "is_pdf": True,
                "pdf_path": pdf_path,
                "preview_path": preview_path,
                "page_index": int(actual_index),
                "page_count": int(total_pages),
            }

        run_in_daemon(
            _worker,
            on_result=lambda payload, rid=request_id, tk=token: self._on_caxa_compare_done(
                rid, tk, payload
            ),
            on_error=lambda exc, rid=request_id, tk=token: self._on_caxa_compare_error(
                rid, tk, exc
            ),
            parent=self,
            name="caxa-qt-upgrade-compare",
        )

    def _on_caxa_compare_done(
        self, request_id: int, token: tuple[str, int, int], payload: dict[str, Any]
    ) -> None:
        if self._closed or request_id != self._caxa_request_id or token != self._target_token:
            return
        self._caxa_loaded_token = token
        if not payload.get("found"):
            self._caxa_doc = None
            self._caxa_pdf_path = ""
            self._caxa_iterator_no = ""
            self._caxa_doc_type_text = str(payload.get("doc_type") or "")
            self.caxa_preview_widget.clear_preview()
            self._update_caxa_meta_label()
            self.caxa_status_label.setText("CAXA 中未找到所选文档，请刷新文档列表后重试。")
            return

        doc = dict(payload.get("doc") or {})
        self._caxa_doc = doc
        self._caxa_iterator_no = str(payload.get("iterator_no") or "").strip()
        self._caxa_doc_type_text = str(
            payload.get("doc_type") or self._format_doc_type_label(doc, self._target_kind)
        )
        self._update_caxa_meta_label()

        if not payload.get("is_pdf"):
            self._caxa_pdf_path = ""
            self.caxa_preview_widget.clear_preview()
            self.caxa_status_label.setText(
                "CAXA 现网文档当前为非 PDF（%s），仅展示元信息。"
                % (doc.get("file_type") or "未知格式")
            )
            return

        pdf_path = str(payload.get("pdf_path") or "")
        preview_path = str(payload.get("preview_path") or "")
        idx = int(payload.get("page_index") or 0)
        total = int(payload.get("page_count") or 1)
        self._caxa_pdf_path = pdf_path
        loaded = self.caxa_preview_widget.set_preview(
            preview_path,
            document=doc,
            label_suffix=(" [%s]" % self._caxa_iterator_no) if self._caxa_iterator_no else "",
            pdf_path=pdf_path,
            page_index=idx,
            page_count=total,
        )
        if loaded:
            self.caxa_status_label.setText(
                "CAXA 当前版就绪：第 %d/%d 页（%s）"
                % (idx + 1, total, doc.get("name") or doc.get("file_name") or "")
            )
        else:
            self.caxa_preview_widget.clear_preview()
            self.caxa_status_label.setText("CAXA 当前版预览图载入失败。")

    def _on_caxa_compare_error(
        self, request_id: int, token: tuple[str, int, int], exc: Exception
    ) -> None:
        if self._closed or request_id != self._caxa_request_id or token != self._target_token:
            return
        self.caxa_preview_widget.clear_preview()
        self._update_caxa_meta_label()
        self.caxa_status_label.setText("CAXA 当前版只读加载失败：%s" % exc)

    def _cleanup_temp(self) -> None:
        self._closed = True
        self._caxa_request_id += 1
        try:
            self.caxa_preview_widget.clear_preview()
        except Exception:
            pass
        if self._temp_dir and os.path.isdir(self._temp_dir):
            shutil.rmtree(self._temp_dir, ignore_errors=True)

    def done(self, result: int) -> None:  # noqa: N802
        self._cleanup_temp()
        super().done(result)

    def closeEvent(self, event: QCloseEvent) -> None:  # noqa: N802
        self._cleanup_temp()
        super().closeEvent(event)
