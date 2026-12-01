"""Modal Qt6 dialogs for part search disambiguation and batch drawing export."""

from __future__ import annotations

import os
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
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

import query_logic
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
    ):
        super().__init__(parent)
        self._query_text = str(query_text or "")
        self._matches = [dict(row) for row in matches]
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
        self.filter_edit.textChanged.connect(self._populate_rows)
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

    def _populate_rows(self) -> None:
        needle = self.filter_edit.text().strip().casefold()
        self.table.setSortingEnabled(False)
        self.table.setRowCount(0)

        shown = 0
        for index, match in enumerate(self._matches, 1):
            name = str(match.get("name") or "")
            identity = str(match.get("identity") or "")
            if (
                needle
                and needle not in name.casefold()
                and needle not in identity.casefold()
            ):
                continue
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
        self.count_label.setText("显示 %d / 共 %d 项" % (shown, len(self._matches)))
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
    ):
        super().__init__(parent)
        self._service_provider = service_provider
        self._service = service
        self.root_identity = str(root_identity or "").strip()
        self.root_name = str(root_name or "").strip()
        self.settings = dict(settings or {})

        self._cancel_event = threading.Event()
        self._running = False
        self._last_export_dir = ""
        self._last_zip_path = ""
        self._option_widgets: list[QWidget] = []

        self.setWindowTitle("打包导出图纸 · %s" % self.root_identity)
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
        code_radio.setChecked(not bool(self.root_identity))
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
            lambda _checked=False: self.code_list_edit.clear()
        )
        self._option_widgets.append(self.clear_codes_button)
        code_tools.addWidget(self.clear_codes_button)
        code_panel_layout.addLayout(code_tools)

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
        default_dir = os.path.join(os.path.expanduser("~"), "Desktop")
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
        self._option_widgets.extend([self.manifest_check, self.zip_check])
        extra_row.addWidget(self.manifest_check)
        extra_row.addWidget(self.zip_check)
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
