"""Independent read-only drawing and assembly query tab for Qt6."""

from __future__ import annotations

import os
import threading
from typing import Any

from PySide6.QtCore import QItemSelectionModel, Qt, QTimer  # noqa: E402
from PySide6.QtGui import QBrush, QColor, QFont, QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QCheckBox,
    QComboBox,
    QDialog,
    QFileDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMenu,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QSizePolicy,
    QSplitter,
    QStackedWidget,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

import clipboard_files
import config
import design_tree
import drawing_bundle
import query_logic
import upload_ui_logic as ui_logic
from qt_ui import PALETTE
from qt_ui.query_dialogs import (
    PartSearchChoiceDialog,
    QtExportDrawingsDialog,
    QtUpgradeDrawingDialog,
    _SortableTableItem,
)
from qt_ui.query_preview import QtPdfPreviewWidget
from qt_ui.workers import run_in_daemon
from query_service import (
    CaxaQueryService,
    QueryCancelledError,
    QueryServiceError,
    fixture_root,
    fixture_settings,
)
from upload_core import upload_bundle


def _repolish(widget: QWidget) -> None:
    style = widget.style()
    style.unpolish(widget)
    style.polish(widget)
    widget.update()


def _set_object_name(widget: QWidget, name: str) -> None:
    if widget.objectName() != name:
        widget.setObjectName(name)
        _repolish(widget)


def resolve_cached_product_folder(
    service,
    cache: design_tree.DesignTreeCache,
    product: dict[str, Any],
    products_by_path: dict[str, list[dict[str, Any]]] | None = None,
) -> tuple[str, list[dict[str, Any]]]:
    """Resolve a product to a folder node that is rooted in the real design tree."""
    product_id = int(product.get("product_id") or 0)
    candidates = query_logic.normalize_folder_paths(product)
    cache_by_path = products_by_path if products_by_path is not None else {}

    def products_for(path: str) -> list[dict[str, Any]]:
        if path not in cache_by_path:
            cache_by_path[path] = service.products_in_folder(path)
        return cache_by_path[path]

    for path in candidates:
        if not cache.folder_path_exists(path):
            continue
        products = products_for(path)
        if any(
            int(item.get("object_id") or 0) == product_id
            for item in products
        ):
            return path, products

    # CAXA navigation may expose a folder's short display name only.  The
    # folder query returns the canonical full path, which must be used for the
    # cache key or the product node becomes detached from the root.
    for path in candidates:
        try:
            products = products_for(path)
        except Exception:
            continue
        match = next(
            (
                item for item in products
                if int(item.get("object_id") or 0) == product_id
            ),
            None,
        )
        if match is None:
            continue
        for canonical in query_logic.normalize_folder_paths(match):
            if cache.folder_path_exists(canonical):
                return canonical, products
    return "", []


class QtQueryPage(QWidget):
    """Read-only CAXA drawing, assembly, version, workflow, and PDF query page."""

    def __init__(
        self,
        parent: QWidget | None = None,
        *,
        upload_page: Any = None,
        service_factory=CaxaQueryService,
    ):
        super().__init__(parent)
        self.setObjectName("Workspace")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)

        self._upload_page = upload_page
        self._service_factory = service_factory
        self._service: CaxaQueryService | None = None

        self._query_request = 0
        self._nav_request = 0
        self._lower_request = 0
        self._preview_request = 0
        self._doc_generation = 0
        self._saved_reuse_connection_signature = None

        self._navigation: dict[str, Any] | None = None
        self._root_navigation: dict[str, Any] | None = None
        self._nav_cache: dict[tuple[str, Any], tuple[dict, list[dict]]] = {}
        self._nav_nodes: dict[str, QTreeWidgetItem] = {}

        self._documents: list[dict[str, Any]] = []
        self._document_items: dict[
            tuple[int, int], tuple[str, QTableWidget, _SortableTableItem]
        ] = {}
        self._current_document: dict[str, Any] | None = None

        self._doc_tables: dict[str, QTableWidget] = {}
        self._doc_action_buttons: list[QPushButton] = []
        self._lower_mode_buttons: dict[str, QPushButton] = {}
        self._active_lower_mode = "preview"

        self._query_busy = False
        self._lower_busy = False
        self._borrow_write_busy = False
        self._borrowed_document_clipboard: dict[str, Any] | None = None
        self._borrow_menu_documents: list[dict[str, Any]] = []
        self._paste_borrow_menu_available = False
        self._closed = False
        self._config_expanded = False
        self._pane_initialized = False
        self._preconnect_started_key: tuple[str, int, str, str] | None = None
        self._design_cache: design_tree.DesignTreeCache | None = None
        self._design_cache_path = ""
        self._design_nodes: dict[str, QTreeWidgetItem] = {}
        self._design_request = 0
        self._design_sync_request = 0
        self._design_loading = False
        self._design_syncing = False
        self._design_locating = False
        self._design_brushes: dict[str, QBrush] = {}
        self._design_fonts: dict[str, QFont] = {}
        self._staged_export_codes: list[str] = []
        self._pending_auto_locate_code: str = ""
        self._single_upgrade_busy: bool = False

        self._recent_queries: list[str] = []
        self._history: list[str] = []
        self._history_index = -1

        self._config = config.load()
        self._fixture_root = fixture_root()
        self._fixture_mode = self._fixture_root is not None

        self._build_ui()
        self._refresh_config_mode(initial=True)
        self._show_placeholder(
            "请输入图号、图号前缀、名称片段，或直接粘贴 PDF 文件名后按回车或点击“查询”。"
        )
        QTimer.singleShot(0, self._set_initial_pane_split)

    # ------------------------------------------------------------------
    # UI Construction
    # ------------------------------------------------------------------

    def _build_ui(self) -> None:
        root_layout = QVBoxLayout(self)
        root_layout.setContentsMargins(10, 10, 10, 10)
        root_layout.setSpacing(8)

        root_layout.addWidget(self._build_search_card())
        self.config_card = self._build_config_card()
        root_layout.addWidget(self.config_card)

        self.main_splitter = QSplitter(Qt.Orientation.Horizontal, self)
        self.main_splitter.setChildrenCollapsible(False)
        self.main_splitter.addWidget(self._build_nav_panel())
        self.main_splitter.addWidget(self._build_right_splitter())
        self.main_splitter.setStretchFactor(0, 3)
        self.main_splitter.setStretchFactor(1, 7)
        root_layout.addWidget(self.main_splitter, 1)

        root_layout.addWidget(self._build_footer_card())

    def _build_search_card(self) -> QFrame:
        card = QFrame(self)
        card.setObjectName("CardPanel")
        row = QHBoxLayout(card)
        row.setContentsMargins(10, 8, 10, 8)
        row.setSpacing(6)

        self.back_button = self._mini_button("←", width=30, parent=card)
        self.back_button.setToolTip("后退")
        self.back_button.setEnabled(False)
        self.back_button.clicked.connect(
            lambda _checked=False: self._history_back()
        )
        row.addWidget(self.back_button)

        self.forward_button = self._mini_button("→", width=30, parent=card)
        self.forward_button.setToolTip("前进")
        self.forward_button.setEnabled(False)
        self.forward_button.clicked.connect(
            lambda _checked=False: self._history_forward()
        )
        row.addWidget(self.forward_button)

        row.addSpacing(4)

        lbl = QLabel("图号 / 名称", card)
        lbl.setObjectName("SectionLabel")
        row.addWidget(lbl)

        self.identity_combo = QComboBox(card)
        self.identity_combo.setEditable(True)
        self.identity_combo.setInsertPolicy(QComboBox.InsertPolicy.NoInsert)
        self.identity_combo.setMinimumWidth(260)
        self.identity_combo.setSizePolicy(
            QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed
        )
        if self.identity_combo.lineEdit() is not None:
            self.identity_combo.lineEdit().setPlaceholderText(
                "输入图号、图号前缀、名称片段，或粘贴 PDF 文件名…"
            )
            self.identity_combo.lineEdit().returnPressed.connect(
                lambda: self.search()
            )
        self.identity_combo.activated.connect(lambda _index: self.search())
        row.addWidget(self.identity_combo, 1)

        self.clear_button = self._mini_button("×", width=28, parent=card)
        self.clear_button.setToolTip("清空输入")
        self.clear_button.clicked.connect(
            lambda _checked=False: self._clear_search_input()
        )
        row.addWidget(self.clear_button)

        self.search_button = QPushButton("查询", card)
        self.search_button.setObjectName("PrimaryButton")
        self.search_button.clicked.connect(
            lambda _checked=False: self._search_or_cancel()
        )
        row.addWidget(self.search_button)

        row.addSpacing(4)

        self.mode_badge = QLabel("", card)
        self.mode_badge.setObjectName("BadgeInfo")
        row.addWidget(self.mode_badge)

        self.reuse_check = QCheckBox("复用上传页配置", card)
        self.reuse_check.setChecked(
            bool(self._config.get("query_reuse_upload_config", True))
        )
        self.reuse_check.toggled.connect(
            self._on_reuse_toggled
        )
        row.addWidget(self.reuse_check)

        self.settings_button = QPushButton("连接配置", card)
        self.settings_button.clicked.connect(
            lambda _checked=False: self._toggle_settings()
        )
        row.addWidget(self.settings_button)

        return card

    def _build_config_card(self) -> QFrame:
        card = QFrame(self)
        card.setObjectName("CardPanel")
        layout = QVBoxLayout(card)
        layout.setContentsMargins(10, 8, 10, 8)
        layout.setSpacing(6)

        self.reuse_summary_label = QLabel("", card)
        layout.addWidget(self.reuse_summary_label)

        self.independent_panel = QWidget(card)
        grid = QGridLayout(self.independent_panel)
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setHorizontalSpacing(8)
        grid.setVerticalSpacing(2)
        grid.setColumnStretch(0, 2)
        grid.setColumnStretch(1, 0)
        grid.setColumnStretch(2, 1)
        grid.setColumnStretch(3, 1)
        grid.setColumnStretch(4, 0)

        self.query_ip_edit = QLineEdit(
            str(self._config.get("query_caxa_server_ip") or ""),
            self.independent_panel,
        )
        self.query_port_edit = QLineEdit(
            str(self._config.get("query_caxa_server_port") or "8900"),
            self.independent_panel,
        )
        self.query_port_edit.setFixedWidth(90)
        self.query_user_edit = QLineEdit(
            str(self._config.get("query_caxa_user") or ""),
            self.independent_panel,
        )
        self.query_password_edit = QLineEdit(
            config.get_password(
                {
                    "caxa_password_enc": self._config.get(
                        "query_caxa_password_enc", ""
                    )
                }
            ),
            self.independent_panel,
        )
        self.query_password_edit.setEchoMode(QLineEdit.EchoMode.Password)

        for col, (title, editor) in enumerate(
            (
                ("独立服务器", self.query_ip_edit),
                ("端口", self.query_port_edit),
                ("用户名", self.query_user_edit),
                ("密码", self.query_password_edit),
            )
        ):
            grid.addWidget(QLabel(title, self.independent_panel), 0, col)
            grid.addWidget(editor, 1, col)

        self.save_query_config_button = QPushButton(
            "保存独立查询配置", self.independent_panel
        )
        self.save_query_config_button.clicked.connect(
            lambda _checked=False: self._save_independent_config()
        )
        grid.addWidget(
            self.save_query_config_button,
            1,
            4,
            Qt.AlignmentFlag.AlignBottom,
        )

        self._independent_widgets = [
            self.query_ip_edit,
            self.query_port_edit,
            self.query_user_edit,
            self.query_password_edit,
            self.save_query_config_button,
        ]

        layout.addWidget(self.independent_panel)
        return card

    def _build_nav_panel(self) -> QFrame:
        card = QFrame(self)
        card.setObjectName("CardPanel")
        layout = QVBoxLayout(card)
        layout.setContentsMargins(8, 8, 8, 8)
        layout.setSpacing(6)

        self.left_tabs = QTabWidget(card)
        self.left_tabs.setObjectName("SubTabs")

        design_page = QWidget(self.left_tabs)
        design_layout = QVBoxLayout(design_page)
        design_layout.setContentsMargins(0, 4, 0, 0)
        design_layout.setSpacing(5)
        design_header = QHBoxLayout()
        design_header.setContentsMargins(0, 0, 0, 0)
        design_title = QLabel("CAXA 设计树", design_page)
        design_title.setObjectName("SectionLabel")
        design_header.addWidget(design_title, 1)

        self.design_sort_combo = QComboBox(design_page)
        for sort_key, sort_label in design_tree.SORT_MODES:
            self.design_sort_combo.addItem(sort_label, sort_key)
        saved_sort = str(
            self._config.get("design_tree_sort_mode") or "ascii_asc"
        )
        sort_idx = self.design_sort_combo.findData(saved_sort)
        self.design_sort_combo.setCurrentIndex(sort_idx if sort_idx >= 0 else 0)
        self.design_sort_combo.setToolTip("设计树节点排序方式")
        self.design_sort_combo.currentIndexChanged.connect(
            self._on_design_sort_changed
        )
        design_header.addWidget(self.design_sort_combo)

        self.staged_export_button = self._mini_button(
            "导出清单(0)", parent=design_page
        )
        self.staged_export_button.setToolTip(
            "打开打包导出对话框并带入已加入清单的图号（右键设计树零件可加入）"
        )
        self.staged_export_button.clicked.connect(
            lambda _checked=False: self._open_staged_export_dialog()
        )
        self.staged_export_button.setVisible(False)
        design_header.addWidget(self.staged_export_button)

        self.design_refresh_button = self._mini_button(
            "刷新设计树", parent=design_page
        )
        self.design_refresh_button.clicked.connect(
            lambda _checked=False: self._refresh_design_tree()
        )
        design_header.addWidget(self.design_refresh_button)
        design_layout.addLayout(design_header)

        self.design_status_label = QLabel(
            "首次连接后会在后台缓存产品与目录结构。",
            design_page,
        )
        self.design_status_label.setObjectName("MutedLabel")
        self.design_status_label.setWordWrap(True)
        design_layout.addWidget(self.design_status_label)

        self.design_filter_edit = QLineEdit(design_page)
        self.design_filter_edit.setPlaceholderText("过滤已加载节点（图号 / 名称 / 目录）…")
        self.design_filter_edit.setClearButtonEnabled(True)
        self.design_filter_edit.textChanged.connect(self._apply_design_filter)
        design_layout.addWidget(self.design_filter_edit)

        self.design_tree = QTreeWidget(design_page)
        self.design_tree.setColumnCount(2)
        self.design_tree.setHeaderLabels(["产品目录 / 产品 / 零件", "类型"])
        self.design_tree.setSelectionMode(
            QAbstractItemView.SelectionMode.ExtendedSelection
        )
        self.design_tree.setEditTriggers(
            QAbstractItemView.EditTrigger.NoEditTriggers
        )
        self.design_tree.setExpandsOnDoubleClick(True)
        self.design_tree.setContextMenuPolicy(
            Qt.ContextMenuPolicy.CustomContextMenu
        )
        design_header_view = self.design_tree.header()
        design_header_view.setStretchLastSection(False)
        design_header_view.setSectionResizeMode(
            0, QHeaderView.ResizeMode.Stretch
        )
        design_header_view.setSectionResizeMode(
            1, QHeaderView.ResizeMode.Fixed
        )
        self.design_tree.setColumnWidth(1, 86)
        self.design_tree.itemExpanded.connect(self._on_design_tree_expanded)
        self.design_tree.itemSelectionChanged.connect(
            self._on_design_tree_selected
        )
        self.design_tree.itemClicked.connect(self._on_design_tree_clicked)
        self.design_tree.itemActivated.connect(
            lambda item, _col: self._on_design_tree_clicked(item, _col)
        )
        self.design_tree.customContextMenuRequested.connect(
            self._show_design_menu
        )

        self.design_menu = QMenu(self)
        self._design_action_add_upload = self.design_menu.addAction(
            "添加到上传页", self._add_selected_design_nodes_to_upload
        )
        self._design_action_set_series_folder = self.design_menu.addAction(
            "设为上传页目标系列目录", self._apply_design_folder_to_upload
        )
        self._design_action_stage_export = self.design_menu.addAction(
            "加入打包导出清单", self._stage_selected_design_nodes_for_export
        )
        self.design_menu.addSeparator()
        self._design_action_refresh_node = self.design_menu.addAction(
            "刷新此节点", self._refresh_selected_design_node
        )
        self._design_action_copy = self.design_menu.addAction(
            "复制图号/名称", self._copy_design_node_text
        )
        self._design_action_export = self.design_menu.addAction(
            "打包导出图纸…", self._export_selected_design_node
        )
        design_layout.addWidget(self.design_tree, 1)
        self.left_tabs.addTab(design_page, "设计树")

        query_page = QWidget(self.left_tabs)
        query_layout = QVBoxLayout(query_page)
        query_layout.setContentsMargins(0, 4, 0, 0)
        query_layout.setSpacing(5)

        header = QHBoxLayout()
        header.setContentsMargins(0, 0, 0, 0)
        self.nav_title_label = QLabel("查询结果（仅直接层级）", query_page)
        self.nav_title_label.setObjectName("SectionLabel")
        header.addWidget(self.nav_title_label, 1)

        self.export_button = self._mini_button("打包导出…", parent=query_page)
        self.export_button.setEnabled(False)
        self.export_button.clicked.connect(
            lambda _checked=False: self._open_export_dialog_for_current()
        )
        header.addWidget(self.export_button)
        query_layout.addLayout(header)

        self.nav_tree = QTreeWidget(query_page)
        self.nav_tree.setColumnCount(2)
        self.nav_tree.setHeaderLabels(["ProductFolder / Product / Part", "类型"])
        self.nav_tree.setSelectionMode(
            QAbstractItemView.SelectionMode.SingleSelection
        )
        self.nav_tree.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.nav_tree.setExpandsOnDoubleClick(False)
        self.nav_tree.setContextMenuPolicy(
            Qt.ContextMenuPolicy.CustomContextMenu
        )

        nav_header = self.nav_tree.header()
        nav_header.setStretchLastSection(False)
        nav_header.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        nav_header.setSectionResizeMode(1, QHeaderView.ResizeMode.Fixed)
        self.nav_tree.setColumnWidth(1, 86)

        self.nav_tree.itemSelectionChanged.connect(self._on_navigation_select)
        self.nav_tree.itemDoubleClicked.connect(
            self._on_navigation_double_click
        )
        self.nav_tree.customContextMenuRequested.connect(self._show_nav_menu)

        self.nav_menu = QMenu(self)
        self._nav_action_requery = self.nav_menu.addAction(
            "以此零件重新查询", self._requery_selected_nav_part
        )
        self._nav_action_locate_design = self.nav_menu.addAction(
            "定位到设计树位置", self._locate_nav_in_design_tree
        )
        self._nav_action_export = self.nav_menu.addAction(
            "打包导出图纸…", self._open_export_dialog_for_nav
        )
        self.nav_menu.addSeparator()
        self._nav_action_copy_code = self.nav_menu.addAction(
            "复制图号", lambda: self._copy_nav_text("code")
        )
        self._nav_action_copy_label = self.nav_menu.addAction(
            "复制图号和名称", lambda: self._copy_nav_text("label")
        )
        self._nav_action_copy_folder = self.nav_menu.addAction(
            "复制目录路径", lambda: self._copy_nav_text("folder")
        )

        query_layout.addWidget(self.nav_tree, 1)
        self.left_tabs.addTab(query_page, "查询结果")
        self.left_tabs.setCurrentWidget(design_page)
        layout.addWidget(self.left_tabs, 1)
        return card

    def _build_right_splitter(self) -> QSplitter:
        self.right_splitter = QSplitter(Qt.Orientation.Vertical, self)
        self.right_splitter.setChildrenCollapsible(False)
        self.right_splitter.addWidget(self._build_documents_panel())
        self.right_splitter.addWidget(self._build_lower_panel())
        self.right_splitter.setStretchFactor(0, 35)
        self.right_splitter.setStretchFactor(1, 65)
        return self.right_splitter

    def _build_documents_panel(self) -> QFrame:
        card = QFrame(self)
        card.setObjectName("CardPanel")
        layout = QVBoxLayout(card)
        layout.setContentsMargins(8, 8, 8, 8)

        self.doc_tabs = QTabWidget(card)
        self.doc_tabs.setObjectName("SubTabs")

        column_specs = (
            ("index", "序号", 50, Qt.AlignmentFlag.AlignCenter, False),
            ("name", "名称", 240, Qt.AlignmentFlag.AlignLeft, True),
            ("file_state", "文件状态", 76, Qt.AlignmentFlag.AlignCenter, False),
            ("file_type", "文件类型", 72, Qt.AlignmentFlag.AlignCenter, False),
            ("file_size", "文件大小", 84, Qt.AlignmentFlag.AlignRight, False),
            ("redline", "红线批注", 76, Qt.AlignmentFlag.AlignLeft, False),
            ("creation_date", "创建时间", 138, Qt.AlignmentFlag.AlignLeft, False),
            ("creator", "创建人", 78, Qt.AlignmentFlag.AlignLeft, False),
        )

        for category, label in query_logic.DOCUMENT_TABS:
            table = QTableWidget(0, len(column_specs), self.doc_tabs)
            table.setHorizontalHeaderLabels([spec[1] for spec in column_specs])
            table.setAlternatingRowColors(True)
            table.setSelectionBehavior(
                QAbstractItemView.SelectionBehavior.SelectRows
            )
            table.setSelectionMode(
                QAbstractItemView.SelectionMode.ExtendedSelection
            )
            table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
            table.verticalHeader().setVisible(False)
            table.setSortingEnabled(True)
            table.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)

            header = table.horizontalHeader()
            for col_idx, (_key, _title, width, _align, stretch) in enumerate(
                column_specs
            ):
                if stretch:
                    header.setSectionResizeMode(
                        col_idx, QHeaderView.ResizeMode.Stretch
                    )
                else:
                    header.setSectionResizeMode(
                        col_idx, QHeaderView.ResizeMode.Interactive
                    )
                    table.setColumnWidth(col_idx, width)

            table.itemSelectionChanged.connect(
                lambda cat=category, tbl=table: self._on_document_selected(
                    cat, tbl
                )
            )
            table.itemClicked.connect(
                lambda item, cat=category, tbl=table: self._on_document_clicked(
                    cat, tbl, item
                )
            )
            table.cellDoubleClicked.connect(
                lambda row, _col, cat=category, tbl=table: self._on_document_double_click(
                    cat, tbl, row
                )
            )
            table.customContextMenuRequested.connect(
                lambda pos, cat=category, tbl=table: self._show_document_menu(
                    cat, tbl, pos
                )
            )

            copy_sc = QShortcut(
                QKeySequence.StandardKey.Copy,
                table,
                context=Qt.ShortcutContext.WidgetShortcut,
            )
            copy_sc.activated.connect(self._copy_selected_document)

            self.doc_tabs.addTab(table, label)
            self._doc_tables[category] = table

        # Read-only document actions plus CappDocument borrowing.
        self.document_menu = QMenu(self)
        self._doc_view_action = self.document_menu.addAction(
            "查看", lambda: self._document_action("view")
        )
        self._doc_versions_action = self.document_menu.addAction(
            "工作版本", lambda: self._document_action("versions")
        )
        self._doc_workflows_action = self.document_menu.addAction(
            "流程", lambda: self._document_action("workflows")
        )
        self._borrow_action = self.document_menu.addAction(
            "借用",
            lambda: self._document_action("borrow"),
        )
        self._paste_borrow_action = self.document_menu.addAction(
            "粘贴",
            lambda: self._document_action("paste_borrow"),
        )
        self._doc_upgrade_action = (
            self.document_menu.addAction(
                "为此图纸升版…",
                lambda: self._document_action("upgrade"),
            )
            if self._upload_page is not None
            else None
        )
        self._doc_copy_action = self.document_menu.addAction(
            "复制图纸", self._copy_selected_document
        )

        layout.addWidget(self.doc_tabs)
        return card

    def _build_lower_panel(self) -> QFrame:
        card = QFrame(self)
        card.setObjectName("CardPanel")
        layout = QVBoxLayout(card)
        layout.setContentsMargins(8, 8, 8, 8)
        layout.setSpacing(6)

        header = QHBoxLayout()
        header.setContentsMargins(0, 0, 0, 0)
        header.setSpacing(4)

        self.lower_title_label = QLabel("预览", card)
        self.lower_title_label.setObjectName("SectionLabel")
        header.addWidget(self.lower_title_label, 1)

        self._part_props_button = self._mini_button("零件属性", parent=card)
        self._part_props_button.setEnabled(False)
        self._part_props_button.clicked.connect(
            lambda _checked=False: self._show_selected_part_properties_action()
        )
        header.addWidget(self._part_props_button)
        self._lower_mode_buttons["props"] = self._part_props_button

        for mode_key, text, handler in (
            ("preview", "预览", self._preview_current_document),
            ("versions", "工作版本", lambda: self._document_action("versions")),
            ("workflows", "流程", lambda: self._document_action("workflows")),
            ("view", "外部查看", lambda: self._document_action("view")),
            ("copy", "复制图纸", self._copy_selected_document),
        ):
            btn = self._mini_button(text, parent=card)
            btn.setEnabled(False)
            btn.clicked.connect(lambda _checked=False, fn=handler: fn())
            header.addWidget(btn)
            self._doc_action_buttons.append(btn)
            if mode_key in ("preview", "versions", "workflows"):
                self._lower_mode_buttons[mode_key] = btn

        layout.addLayout(header)

        self.lower_stack = QStackedWidget(card)

        # Page 0: placeholder
        self.placeholder_label = QLabel("", self.lower_stack)
        self.placeholder_label.setObjectName("MutedLabel")
        self.placeholder_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.placeholder_label.setWordWrap(True)
        self.placeholder_label.setContentsMargins(16, 16, 16, 16)
        self.lower_stack.addWidget(self.placeholder_label)

        # Page 1: properties table
        self.props_table = self._build_props_table(self.lower_stack)
        self.lower_stack.addWidget(self.props_table)

        # Page 2: versions table
        self.versions_table = self._build_versions_table(self.lower_stack)
        self.lower_stack.addWidget(self.versions_table)

        # Page 3: workflows table
        self.workflows_table = self._build_workflows_table(self.lower_stack)
        self.lower_stack.addWidget(self.workflows_table)

        # Page 4: PDF preview widget
        self.preview_widget = QtPdfPreviewWidget(self.lower_stack)
        self.preview_widget.pageRequested.connect(
            self._on_preview_page_requested
        )
        self.lower_stack.addWidget(self.preview_widget)

        layout.addWidget(self.lower_stack, 1)
        return card

    def _build_props_table(self, parent: QWidget) -> QTableWidget:
        table = QTableWidget(0, 2, parent)
        table.setHorizontalHeaderLabels(["属性", "值"])
        table.setAlternatingRowColors(True)
        table.setSelectionBehavior(
            QAbstractItemView.SelectionBehavior.SelectItems
        )
        table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        table.verticalHeader().setVisible(False)
        table.setSortingEnabled(False)
        table.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)

        header = table.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.Interactive)
        table.setColumnWidth(0, 140)
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)

        self._props_menu = QMenu(table)
        self._props_menu.addAction(
            "复制属性值", lambda: self._copy_prop_row("value")
        )
        self._props_menu.addAction(
            "复制属性与值", lambda: self._copy_prop_row("pair")
        )
        table.customContextMenuRequested.connect(self._show_props_menu)

        copy_sc = QShortcut(
            QKeySequence.StandardKey.Copy,
            table,
            context=Qt.ShortcutContext.WidgetShortcut,
        )
        copy_sc.activated.connect(lambda: self._copy_prop_row("value"))
        return table

    def _build_versions_table(self, parent: QWidget) -> QTableWidget:
        specs = (
            ("序号", 50, False),
            ("版本/版次号", 90, False),
            ("创建人", 84, False),
            ("创建时间", 136, False),
            ("描述", 200, True),
            ("文件大小", 84, False),
            ("基线", 76, False),
        )
        table = QTableWidget(0, len(specs), parent)
        table.setHorizontalHeaderLabels([s[0] for s in specs])
        table.setAlternatingRowColors(True)
        table.setSelectionBehavior(
            QAbstractItemView.SelectionBehavior.SelectRows
        )
        table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        table.verticalHeader().setVisible(False)
        table.setSortingEnabled(True)
        table.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)

        header = table.horizontalHeader()
        for col, (_title, width, stretch) in enumerate(specs):
            if stretch:
                header.setSectionResizeMode(col, QHeaderView.ResizeMode.Stretch)
            else:
                header.setSectionResizeMode(
                    col, QHeaderView.ResizeMode.Interactive
                )
                table.setColumnWidth(col, width)

        table.cellDoubleClicked.connect(
            lambda row, _col: self._open_version_row(row)
        )
        table.customContextMenuRequested.connect(self._show_versions_menu)

        self._versions_menu = QMenu(table)
        self._ver_action_view = self._versions_menu.addAction(
            "查看此版本", self._open_selected_version
        )
        self._ver_action_copy = self._versions_menu.addAction(
            "复制此版本文件", self._copy_selected_version
        )
        self._ver_action_preview = self._versions_menu.addAction(
            "预览此版本", self._preview_selected_version
        )
        self._versions_document: dict[str, Any] | None = None
        return table

    def _build_workflows_table(self, parent: QWidget) -> QTableWidget:
        specs = (
            ("序号", 50, False),
            ("名称", 160, True),
            ("描述", 200, True),
            ("状态", 88, False),
            ("创建人", 84, False),
            ("创建时间", 136, False),
            ("模板", 90, False),
        )
        table = QTableWidget(0, len(specs), parent)
        table.setHorizontalHeaderLabels([s[0] for s in specs])
        table.setAlternatingRowColors(True)
        table.setSelectionBehavior(
            QAbstractItemView.SelectionBehavior.SelectRows
        )
        table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        table.verticalHeader().setVisible(False)
        table.setSortingEnabled(True)

        header = table.horizontalHeader()
        for col, (_title, width, stretch) in enumerate(specs):
            if stretch:
                header.setSectionResizeMode(col, QHeaderView.ResizeMode.Stretch)
            else:
                header.setSectionResizeMode(
                    col, QHeaderView.ResizeMode.Interactive
                )
                table.setColumnWidth(col, width)
        return table

    def _build_footer_card(self) -> QFrame:
        card = QFrame(self)
        card.setObjectName("CardPanel")
        row = QHBoxLayout(card)
        row.setContentsMargins(10, 6, 10, 6)
        row.setSpacing(10)

        initial_status = (
            "离线夹具模式：只读取 %s。" % self._fixture_root
            if self._fixture_mode
            else "只读查询：不会上传、创建或修改 CAXA 对象。"
        )
        self.status_label = QLabel(initial_status, card)
        row.addWidget(self.status_label, 1)

        self.progress_bar = QProgressBar(card)
        self.progress_bar.setFixedWidth(140)
        self.progress_bar.setTextVisible(False)
        self.progress_bar.setRange(0, 100)
        self.progress_bar.hide()
        row.addWidget(self.progress_bar)

        return card

    def _mini_button(
        self,
        text: str,
        *,
        width: int | None = None,
        parent: QWidget | None = None,
    ) -> QPushButton:
        btn = QPushButton(text, parent or self)
        btn.setProperty("mini", "true")
        if width is not None:
            btn.setFixedWidth(width)
        return btn

    # ------------------------------------------------------------------
    # Persistent design tree
    # ------------------------------------------------------------------

    @staticmethod
    def _design_account_key(settings: dict[str, Any]) -> str:
        return "|".join(
            (
                str(settings.get("server_ip") or "").strip(),
                str(settings.get("server_port") or ""),
                str(settings.get("user") or "").strip().casefold(),
            )
        )

    def _update_design_busy_ui(self) -> None:
        busy_any = (
            self._design_syncing
            or self._design_loading
            or self._design_locating
        )
        self.design_refresh_button.setEnabled(not busy_any)
        if self._design_loading or self._design_locating:
            self.design_tree.setCursor(Qt.CursorShape.WaitCursor)
        else:
            self.design_tree.unsetCursor()

    def _ensure_design_cache(self, settings: dict[str, Any]) -> None:
        path = design_tree.account_cache_path(settings)
        path_text = str(path)
        if self._design_cache_path == path_text and self._design_cache is not None:
            return
        self._design_request += 1
        self._design_sync_request += 1
        self._design_loading = False
        self._design_locating = False
        self._design_syncing = False
        self._update_design_busy_ui()
        self._design_cache_path = path_text
        self._design_cache = design_tree.DesignTreeCache(
            path,
            account_key=self._design_account_key(settings),
        )
        self._render_design_tree()
        if self._design_cache.count() == 0 or self._design_cache.is_stale():
            self._sync_design_tree(settings, force=False)

    def _design_type_label(
        self, kind: str, reference: bool = False, *, cycle: bool = False
    ) -> str:
        if kind == "root":
            return "根"
        if kind == "folder":
            return "目录"
        if kind == "product":
            return "产品"
        if kind == "part":
            if cycle:
                return "循环引用"
            return "借用" if reference else "零件"
        return ""

    def _design_item_label(self, row: dict[str, Any]) -> str:
        kind = str(row.get("kind") or "")
        identity = str(row.get("identity") or "").strip()
        name = str(row.get("name") or "").strip()
        if kind == "part" and identity:
            return ("%s %s" % (identity, name)).strip()
        return name or identity or "(未命名)"

    def _ensure_design_brushes_and_fonts(self) -> None:
        if not self._design_brushes:
            self._design_brushes = {
                "folder": QBrush(QColor(PALETTE["tree_folder"])),
                "product": QBrush(QColor(PALETTE["tree_product"])),
                "part": QBrush(QColor(PALETTE["tree_part"])),
                "borrow": QBrush(QColor(PALETTE["tree_borrow"])),
                "cycle": QBrush(QColor(PALETTE["tree_cycle"])),
                "muted": QBrush(QColor(PALETTE["tree_muted"])),
            }
        if not self._design_fonts:
            base = QFont(self.design_tree.font())
            bold = QFont(base)
            bold.setBold(True)
            self._design_fonts = {"regular": base, "bold": bold}

    def _style_design_item(
        self,
        item: QTreeWidgetItem,
        row: dict[str, Any],
        *,
        cycle: bool = False,
    ) -> None:
        self._ensure_design_brushes_and_fonts()
        kind = str(row.get("kind") or "")
        if cycle:
            brush_key = "cycle"
        elif kind == "part" and row.get("reference"):
            brush_key = "borrow"
        else:
            brush_key = kind
        brush = self._design_brushes.get(brush_key)
        if brush is not None:
            item.setForeground(0, brush)
            item.setForeground(1, brush)
        if kind == "product":
            font = self._design_fonts["bold"]
            item.setFont(0, font)
            item.setFont(1, font)
        elif kind == "part":
            font = self._design_fonts["regular"]
            item.setFont(0, font)
            item.setFont(1, font)

    def _clear_design_children(self, item: QTreeWidgetItem) -> None:
        def _drop_subtree_ids(node: QTreeWidgetItem) -> None:
            for idx in range(node.childCount()):
                child = node.child(idx)
                child_row = child.data(0, Qt.ItemDataRole.UserRole)
                if isinstance(child_row, dict):
                    cid = str(child_row.get("node_id") or "")
                    if cid and self._design_nodes.get(cid) is child:
                        self._design_nodes.pop(cid, None)
                _drop_subtree_ids(child)

        _drop_subtree_ids(item)
        item.takeChildren()

    @staticmethod
    def _has_ancestor_part_id(
        parent: QTreeWidgetItem | None, part_id: int
    ) -> bool:
        if parent is None or part_id <= 0:
            return False
        cur = parent
        while cur is not None:
            prow = cur.data(0, Qt.ItemDataRole.UserRole)
            if (
                isinstance(prow, dict)
                and prow.get("kind") == "part"
                and int(prow.get("object_id") or 0) == part_id
            ):
                return True
            cur = cur.parent()
        return False

    def _design_placeholder(
        self,
        parent: QTreeWidgetItem,
        text: str = "展开以读取…",
    ) -> None:
        self._ensure_design_brushes_and_fonts()
        placeholder = QTreeWidgetItem(parent, [text, ""])
        placeholder.setData(
            0,
            Qt.ItemDataRole.UserRole,
            {"placeholder": True},
        )
        placeholder.setForeground(0, self._design_brushes["muted"])

    def _design_load_more_item(
        self,
        parent: QTreeWidgetItem,
        *,
        node_id: str,
        part_id: int,
        next_offset: int,
        total_count: int,
        row: dict[str, Any],
    ) -> QTreeWidgetItem:
        self._ensure_design_brushes_and_fonts()
        label = (
            "加载更多子项…（已加载 %d / %d，点击继续）"
            % (next_offset, total_count)
            if total_count > 0
            else "加载更多子项…（已加载 %d 项，点击继续）" % next_offset
        )
        sentinel = QTreeWidgetItem(parent, [label, "更多"])
        sentinel.setData(
            0,
            Qt.ItemDataRole.UserRole,
            {
                "load_more": True,
                "node_id": node_id,
                "part_id": part_id,
                "next_offset": next_offset,
                "row": row,
            },
        )
        sentinel.setForeground(0, self._design_brushes["product"])
        sentinel.setForeground(1, self._design_brushes["muted"])
        return sentinel

    def _remove_load_more_items(self, item: QTreeWidgetItem) -> None:
        for idx in range(item.childCount() - 1, -1, -1):
            child = item.child(idx)
            crow = child.data(0, Qt.ItemDataRole.UserRole)
            if isinstance(crow, dict) and crow.get("load_more"):
                item.takeChild(idx)

    def _design_item_for_row(
        self,
        row: dict[str, Any],
        parent: QTreeWidgetItem | None,
    ) -> QTreeWidgetItem:
        kind = str(row.get("kind") or "")
        part_id = int(row.get("object_id") or 0)
        is_cycle = (
            kind == "part"
            and part_id > 0
            and self._has_ancestor_part_id(parent, part_id)
        )
        stored_row = dict(row)
        if is_cycle:
            stored_row["cycle"] = True
        node_id = str(stored_row.get("node_id") or "")
        item = (
            QTreeWidgetItem(parent)
            if parent is not None
            else QTreeWidgetItem(self.design_tree)
        )
        item.setText(0, self._design_item_label(stored_row))
        item.setText(
            1,
            self._design_type_label(
                kind,
                bool(stored_row.get("reference")),
                cycle=is_cycle,
            ),
        )
        item.setData(0, Qt.ItemDataRole.UserRole, stored_row)
        self._style_design_item(item, stored_row, cycle=is_cycle)
        if node_id:
            self._design_nodes[node_id] = item
        if is_cycle or kind == "root":
            return item

        children_state = str(stored_row.get("children_state") or "unknown")
        children_total = int(stored_row.get("children_total") or 0)
        if children_state == "complete":
            should_hint = children_total > 0
        elif kind in ("folder", "product", "part"):
            should_hint = True
        else:
            should_hint = False
        if should_hint:
            self._design_placeholder(item)
        return item

    def _collect_expanded_design_ids(self) -> list[str]:
        expanded = []
        for node_id, item in list(self._design_nodes.items()):
            try:
                if item.isExpanded():
                    expanded.append(node_id)
            except RuntimeError:
                continue
        return expanded

    def _restore_expanded_design_ids(self, node_ids: list[str]) -> None:
        if not node_ids:
            return
        for node_id in node_ids:
            if node_id == design_tree.ROOT_NODE_ID:
                continue
            item = self._design_nodes.get(node_id)
            if item is None:
                continue
            if self._load_design_cached_children(item, allow_partial=True):
                item.setExpanded(True)

    def _render_design_tree(self, *, preserve_expanded: bool = False) -> None:
        cache = self._design_cache
        expanded_ids = (
            self._collect_expanded_design_ids() if preserve_expanded else []
        )
        self.design_tree.blockSignals(True)
        self.design_tree.setUpdatesEnabled(False)
        try:
            self.design_tree.clear()
            self._design_nodes.clear()
            if cache is None:
                return
            with cache.batch():
                rows = cache.children(None)
                if not rows:
                    rows = [
                        {
                            "node_id": design_tree.ROOT_NODE_ID,
                            "parent_id": None,
                            "kind": "root",
                            "name": design_tree.ROOT_NODE_LABEL,
                            "identity": "",
                            "reference": False,
                            "children_state": "unknown",
                            "children_total": 0,
                            "data": {"kind": "root"},
                        }
                    ]
                for row in rows:
                    item = self._design_item_for_row(row, None)
                    item.setExpanded(row.get("kind") == "root")
                    if row.get("kind") == "root":
                        self._load_design_cached_children(item)
                if preserve_expanded and expanded_ids:
                    self._restore_expanded_design_ids(expanded_ids)
                last_sync = cache.last_sync()
                total_nodes = cache.count()
                error = cache.meta("last_error")
            if last_sync:
                import datetime as _datetime

                stamp = _datetime.datetime.fromtimestamp(
                    last_sync
                ).strftime("%Y-%m-%d %H:%M")
                self.design_status_label.setText(
                    "本地缓存：%d 个节点 · 更新时间 %s"
                    % (total_nodes, stamp)
                )
            else:
                self.design_status_label.setText(
                    "正在后台读取 CAXA 产品目录与产品清单…"
                )
            if error:
                self.design_status_label.setText(
                    "显示本地缓存；上次刷新未完成：%s" % error
                )
        finally:
            self.design_tree.setUpdatesEnabled(True)
            self.design_tree.blockSignals(False)
        filter_text = self.design_filter_edit.text().strip()
        if filter_text:
            self._apply_design_filter(filter_text)

    def _design_sort_mode(self) -> str:
        combo = getattr(self, "design_sort_combo", None)
        if combo is None:
            return "ascii_asc"
        data = combo.currentData()
        return str(data or "ascii_asc")

    def _on_design_sort_changed(self) -> None:
        mode = self._design_sort_mode()
        try:
            cfg = config.load()
            cfg["design_tree_sort_mode"] = mode
            config.save(cfg)
            self._config = cfg
        except Exception:
            pass
        self._resort_design_tree()

    def _sort_tree_children_recursive(
        self,
        parent: QTreeWidgetItem | None,
        mode: str,
    ) -> None:
        count = (
            self.design_tree.topLevelItemCount()
            if parent is None
            else parent.childCount()
        )
        if count <= 1:
            if count == 1:
                only = (
                    self.design_tree.topLevelItem(0)
                    if parent is None
                    else parent.child(0)
                )
                self._sort_tree_children_recursive(only, mode)
            return
        real_items: list[tuple[dict[str, Any], QTreeWidgetItem, bool]] = []
        sentinels: list[QTreeWidgetItem] = []
        while (
            self.design_tree.topLevelItemCount()
            if parent is None
            else parent.childCount()
        ) > 0:
            child = (
                self.design_tree.takeTopLevelItem(0)
                if parent is None
                else parent.takeChild(0)
            )
            crow = child.data(0, Qt.ItemDataRole.UserRole)
            if isinstance(crow, dict) and (
                crow.get("placeholder") or crow.get("load_more")
            ):
                sentinels.append(child)
            else:
                real_items.append(
                    (
                        crow if isinstance(crow, dict) else {},
                        child,
                        child.isExpanded(),
                    )
                )
        for _row, child, _exp in real_items:
            self._sort_tree_children_recursive(child, mode)
        by_id = {id(entry[0]): entry for entry in real_items}
        for ordered_row in design_tree.sort_design_rows(
            [entry[0] for entry in real_items], mode
        ):
            entry = by_id.pop(id(ordered_row), None)
            if entry is None:
                continue
            _, child, was_expanded = entry
            if parent is None:
                self.design_tree.addTopLevelItem(child)
            else:
                parent.addChild(child)
            child.setExpanded(was_expanded)
        for _, child, was_expanded in by_id.values():
            if parent is None:
                self.design_tree.addTopLevelItem(child)
            else:
                parent.addChild(child)
            child.setExpanded(was_expanded)
        for s in sentinels:
            if parent is None:
                self.design_tree.addTopLevelItem(s)
            else:
                parent.addChild(s)

    def _resort_design_tree(self) -> None:
        mode = self._design_sort_mode()
        selected_item = self.design_tree.currentItem()
        self.design_tree.blockSignals(True)
        self.design_tree.setUpdatesEnabled(False)
        try:
            self._sort_tree_children_recursive(None, mode)
            if selected_item is not None:
                try:
                    self.design_tree.setCurrentItem(selected_item)
                except RuntimeError:
                    pass
        finally:
            self.design_tree.setUpdatesEnabled(True)
            self.design_tree.blockSignals(False)
        filter_text = self.design_filter_edit.text().strip()
        if filter_text:
            self._apply_design_filter(filter_text)

    def _mount_design_children(
        self,
        parent_item: QTreeWidgetItem,
        children: list[dict[str, Any]],
        *,
        clear_existing: bool = True,
    ) -> None:
        ordered = design_tree.sort_design_rows(
            children, self._design_sort_mode()
        )
        self.design_tree.setUpdatesEnabled(False)
        try:
            if clear_existing:
                self._clear_design_children(parent_item)
            for child in ordered:
                self._design_item_for_row(child, parent_item)
            if not clear_existing:
                self._sort_tree_children_recursive(
                    parent_item, self._design_sort_mode()
                )
        finally:
            self.design_tree.setUpdatesEnabled(True)
        filter_text = self.design_filter_edit.text().strip()
        if filter_text:
            self._apply_design_filter(filter_text)

    def _load_design_cached_children(
        self,
        item: QTreeWidgetItem,
        *,
        allow_partial: bool = False,
    ) -> bool:
        cache = self._design_cache
        if cache is None:
            return False
        row = item.data(0, Qt.ItemDataRole.UserRole)
        if not isinstance(row, dict) or row.get("cycle"):
            return False
        node_id = str(row.get("node_id") or "")
        kind = str(row.get("kind") or "")
        children_state = str(row.get("children_state") or "unknown")
        if kind in ("product", "part"):
            if children_state == "partial" and not allow_partial:
                return False
            if children_state != "complete" and not allow_partial:
                children = cache.children(node_id)
                if not children:
                    return False
                self._mount_design_children(item, children)
                return True
        with cache.batch():
            children = cache.children(node_id)
        if kind in ("product", "part") and children_state == "complete":
            self._mount_design_children(item, children)
            return True
        if not children:
            return False
        self._mount_design_children(item, children)
        if kind == "part" and children_state == "partial":
            self._design_load_more_item(
                item,
                node_id=node_id,
                part_id=int(row.get("object_id") or 0),
                next_offset=len(children),
                total_count=int(row.get("children_total") or 0),
                row=row,
            )
            filter_text = self.design_filter_edit.text().strip()
            if filter_text:
                self._apply_design_filter(filter_text)
        return True

    def _on_design_tree_expanded(self, item: QTreeWidgetItem) -> None:
        row = item.data(0, Qt.ItemDataRole.UserRole)
        if (
            not isinstance(row, dict)
            or row.get("placeholder")
            or row.get("load_more")
            or row.get("cycle")
        ):
            return
        kind = str(row.get("kind") or "")
        if kind == "folder":
            self._load_design_cached_children(item, allow_partial=True)
            node_id = str(row.get("node_id") or "")
            if self._design_cache is not None and not self._design_cache.meta(
                "folder_products_loaded:" + node_id
            ):
                self._load_design_network_children(item)
            return
        if self._load_design_cached_children(item):
            return
        if kind not in ("product", "part"):
            return
        if item.childCount() == 1:
            child = item.child(0)
            child_row = child.data(0, Qt.ItemDataRole.UserRole)
            if not isinstance(child_row, dict) or not child_row.get("placeholder"):
                return
        self._load_design_network_children(item)

    def _on_design_tree_clicked(
        self, item: QTreeWidgetItem, _column: int = 0
    ) -> None:
        if item is None:
            return
        row = item.data(0, Qt.ItemDataRole.UserRole)
        if not isinstance(row, dict) or not row.get("load_more"):
            return
        if self._design_loading:
            return
        parent = item.parent()
        if parent is None:
            return
        parent_row = row.get("row") or parent.data(0, Qt.ItemDataRole.UserRole)
        if not isinstance(parent_row, dict):
            return
        try:
            settings = self._settings()
        except QueryServiceError as exc:
            self.design_status_label.setText(str(exc))
            return
        self._design_request += 1
        request_id = self._design_request
        self._design_loading = True
        self._update_design_busy_ui()
        self._remove_load_more_items(parent)
        self._load_design_part_children_pages(
            parent,
            parent_row,
            settings,
            request_id,
            str(row.get("node_id") or ""),
            int(row.get("part_id") or 0),
            start_offset=int(row.get("next_offset") or 0),
        )

    def _on_design_tree_selected(self) -> None:
        item = self.design_tree.currentItem()
        if item is None:
            return
        row = item.data(0, Qt.ItemDataRole.UserRole)
        if (
            not isinstance(row, dict)
            or row.get("placeholder")
            or row.get("load_more")
        ):
            return
        kind = row.get("kind")
        data = row.get("data") or {}
        if kind == "folder":
            self._nav_request += 1
            self._lower_request += 1
            self._preview_request = self._lower_request
            self._set_lower_busy(False)
            self._navigation = None
            self._documents = []
            self._current_document = None
            self._fill_documents([])
            self._update_doc_action_buttons()
            self._show_property_table(
                "目录属性 · " + str(data.get("path") or row.get("name") or ""),
                [
                    ("类型", "ProductFolder"),
                    ("路径", data.get("path") or row.get("name") or ""),
                ],
            )
            return
        if kind == "product":
            self._nav_request += 1
            self._lower_request += 1
            self._preview_request = self._lower_request
            self._set_lower_busy(False)
            self._navigation = None
            self._documents = []
            self._current_document = None
            self._fill_documents([])
            self._update_doc_action_buttons()
            self._show_property_table(
                "产品属性 · %s %s"
                % (row.get("identity") or "", row.get("name") or ""),
                [
                    ("产品代号", row.get("identity") or ""),
                    ("产品名称", row.get("name") or ""),
                    ("Product ID", row.get("object_id") or ""),
                    (
                        "ProductFolder",
                        " / ".join(data.get("folder_paths") or []),
                    ),
                ],
            )
            return
        if kind == "part":
            part_id = int(row.get("object_id") or 0)
            identity = str(row.get("identity") or "").strip()
            if part_id > 0 and identity:
                self._activate_part_identity(part_id, identity)

    def _apply_design_filter(self, text: str = "") -> None:
        query = str(text or self.design_filter_edit.text() or "").strip().casefold()

        def _visit(item: QTreeWidgetItem) -> bool:
            row = item.data(0, Qt.ItemDataRole.UserRole)
            if isinstance(row, dict) and (
                row.get("placeholder") or row.get("load_more")
            ):
                hidden = bool(query)
                item.setHidden(hidden)
                return False
            label_match = (
                not query
                or query in item.text(0).casefold()
                or query in item.text(1).casefold()
            )
            child_matched = False
            for idx in range(item.childCount()):
                if _visit(item.child(idx)):
                    child_matched = True
            visible = label_match or child_matched
            item.setHidden(not visible)
            if query and child_matched:
                self.design_tree.blockSignals(True)
                try:
                    item.setExpanded(True)
                finally:
                    self.design_tree.blockSignals(False)
            return visible

        self.design_tree.setUpdatesEnabled(False)
        try:
            for idx in range(self.design_tree.topLevelItemCount()):
                _visit(self.design_tree.topLevelItem(idx))
        finally:
            self.design_tree.setUpdatesEnabled(True)

    def _selected_design_items_and_rows(self) -> list[tuple[QTreeWidgetItem, dict[str, Any]]]:
        pairs: list[tuple[QTreeWidgetItem, dict[str, Any]]] = []
        for item in self.design_tree.selectedItems():
            row = item.data(0, Qt.ItemDataRole.UserRole)
            if (
                not isinstance(row, dict)
                or row.get("placeholder")
                or row.get("load_more")
            ):
                continue
            pairs.append((item, row))
        if not pairs:
            current = self.design_tree.currentItem()
            if current is not None:
                row = current.data(0, Qt.ItemDataRole.UserRole)
                if (
                    isinstance(row, dict)
                    and not row.get("placeholder")
                    and not row.get("load_more")
                ):
                    pairs.append((current, row))
        return pairs

    def _extract_uploadable_design_node(self, row: dict[str, Any]) -> dict[str, Any] | None:
        kind = str(row.get("kind") or "")
        if kind not in ("part", "product"):
            return None
        code = drawing_bundle.normalize_code(row.get("identity"))
        name = str(row.get("name") or "").strip()
        object_id = int(row.get("object_id") or 0)
        node_id = str(row.get("node_id") or "")
        ctx: dict[str, Any] = {}
        if self._design_cache is not None and node_id:
            try:
                ctx = self._design_cache.find_product_context_for_node(node_id)
            except Exception:
                ctx = {}
        if kind == "product" and not drawing_bundle.is_valid_code(code):
            machine_code = drawing_bundle.normalize_code(ctx.get("machine_code"))
            if drawing_bundle.is_valid_code(machine_code):
                code = machine_code
            elif self._design_cache is not None and node_id:
                for child in self._design_cache.children(node_id):
                    c_ident = drawing_bundle.normalize_code(child.get("identity"))
                    if c_ident.startswith("03.") and drawing_bundle.is_valid_code(c_ident):
                        code = c_ident
                        name = str(child.get("name") or name).strip()
                        object_id = int(child.get("object_id") or object_id)
                        break
        if not code or not drawing_bundle.is_valid_code(code):
            return None
        return {
            "code": code,
            "name": name,
            "object_id": object_id,
            "series_product_name": str(ctx.get("product_name") or (name if kind == "product" else "") or "").strip(),
            "series_product_folder": str(ctx.get("folder_path") or "").strip(),
        }

    def _show_design_menu(self, pos) -> None:
        item = self.design_tree.itemAt(pos)
        if item is not None:
            if not item.isSelected():
                self.design_tree.clearSelection()
                item.setSelected(True)
                self.design_tree.setCurrentItem(item)
            else:
                idx = self.design_tree.indexFromItem(item, 0)
                if idx.isValid() and self.design_tree.selectionModel() is not None:
                    self.design_tree.selectionModel().setCurrentIndex(
                        idx, QItemSelectionModel.SelectionFlag.NoUpdate
                    )
        else:
            item = self.design_tree.currentItem()
        if item is None:
            return
        row = item.data(0, Qt.ItemDataRole.UserRole)
        if (
            not isinstance(row, dict)
            or row.get("placeholder")
            or row.get("load_more")
        ):
            return
        selected_pairs = self._selected_design_items_and_rows()
        addable = []
        seen_codes: set[str] = set()
        for _ti, srow in selected_pairs:
            payload = self._extract_uploadable_design_node(srow)
            if payload and payload["code"] not in seen_codes:
                seen_codes.add(payload["code"])
                addable.append(payload)
        part_rows = [
            srow
            for _ti, srow in selected_pairs
            if str(srow.get("kind") or "") == "part"
            and drawing_bundle.is_valid_code(srow.get("identity"))
        ]
        kind = str(row.get("kind") or "")
        busy_any = (
            self._design_syncing
            or self._design_loading
            or self._design_locating
        )
        has_upload_page = self._upload_page is not None
        upload_busy = bool(has_upload_page and self._upload_page.is_busy())

        self._design_action_add_upload.setVisible(has_upload_page)
        self._design_action_add_upload.setEnabled(
            has_upload_page and (not upload_busy) and bool(addable)
        )
        self._design_action_add_upload.setText(
            ("添加到上传页（%d 项）" % len(addable))
            if len(addable) > 1
            else "添加到上传页"
        )

        is_single_folder = len(selected_pairs) == 1 and kind == "folder"
        self._design_action_set_series_folder.setVisible(
            has_upload_page and is_single_folder
        )
        self._design_action_set_series_folder.setEnabled(
            has_upload_page and is_single_folder and not upload_busy
        )

        self._design_action_stage_export.setEnabled(bool(part_rows))
        self._design_action_stage_export.setText(
            ("加入打包导出清单（%d 项）" % len(part_rows))
            if len(part_rows) > 1
            else "加入打包导出清单"
        )

        self._design_action_refresh_node.setEnabled(
            (not busy_any) and kind in ("folder", "product", "part") and not row.get("cycle")
        )
        has_text = bool(row.get("identity") or row.get("name"))
        self._design_action_copy.setEnabled(has_text)
        self._design_action_export.setEnabled(
            kind == "part" and bool(row.get("identity")) and not self._query_busy
        )
        self.design_menu.exec(self.design_tree.viewport().mapToGlobal(pos))

    def _add_selected_design_nodes_to_upload(self) -> None:
        if self._upload_page is None:
            return
        nodes = []
        seen: set[str] = set()
        for _ti, row in self._selected_design_items_and_rows():
            payload = self._extract_uploadable_design_node(row)
            if payload and payload["code"] not in seen:
                seen.add(payload["code"])
                nodes.append(payload)
        if not nodes:
            return
        res = self._upload_page.add_external_nodes(nodes)
        total = len(res.get("codes") or [])
        if total:
            self.design_status_label.setText(
                "已添加 %d 项到上传页，可随时切到上传页自由拖拽建立归属/借用关系"
                % total
            )

    def _apply_design_folder_to_upload(self) -> None:
        if self._upload_page is None:
            return
        item = self.design_tree.currentItem()
        if item is None:
            return
        row = item.data(0, Qt.ItemDataRole.UserRole)
        if not isinstance(row, dict) or row.get("kind") != "folder":
            return
        data = row.get("data") or {}
        folder_path = str(data.get("path") or row.get("identity") or row.get("name") or "").strip()
        if not folder_path:
            return
        res = self._upload_page.apply_series_folder_from_design_tree(folder_path)
        self.design_status_label.setText(
            "已向上传页应用系列目录：%s（更新 %d 项）"
            % (folder_path, int(res.get("updated") or 0))
        )

    def _stage_selected_design_nodes_for_export(self) -> None:
        added = 0
        for _ti, row in self._selected_design_items_and_rows():
            if str(row.get("kind") or "") != "part":
                continue
            code = drawing_bundle.normalize_code(row.get("identity"))
            if not code or code in self._staged_export_codes:
                continue
            self._staged_export_codes.append(code)
            added += 1
        self._update_staged_export_button()
        self.design_status_label.setText(
            "已加入打包导出清单：新增 %d 项，当前共 %d 项"
            % (added, len(self._staged_export_codes))
        )

    def _clear_staged_export_codes(self) -> None:
        self._staged_export_codes.clear()
        self._update_staged_export_button()

    def _update_staged_export_button(self) -> None:
        count = len(self._staged_export_codes)
        self.staged_export_button.setText("导出清单(%d)" % count)
        self.staged_export_button.setVisible(count > 0)
        self.staged_export_button.setProperty("active", "true" if count > 0 else "false")
        _repolish(self.staged_export_button)

    def _open_staged_export_dialog(self) -> None:
        self._open_export_dialog("", "", activate_code_list=True)

    def locate_and_view_code(self, code: str) -> None:
        """Jump to the design tree and document preview for a drawing code."""
        norm_code = drawing_bundle.normalize_code(code) or str(code or "").strip()
        if not norm_code:
            return
        self.left_tabs.setCurrentIndex(0)
        self.identity_combo.setEditText(norm_code)
        try:
            settings = self._settings()
        except QueryServiceError as exc:
            self.design_status_label.setText(str(exc))
            self.status_label.setText(str(exc))
            return
        self._ensure_design_cache(settings)
        cache = self._design_cache
        if cache is not None:
            with cache.batch():
                matches = cache.find_parts_by_identity(norm_code)
                for candidate in matches:
                    ancestors = cache.ancestor_path(candidate["node_id"])
                    if ancestors and ancestors[0].get("node_id") == design_tree.ROOT_NODE_ID:
                        target_nid = candidate["node_id"]
                        prev_item = self.design_tree.currentItem()
                        prev_nid = (
                            str((prev_item.data(0, Qt.ItemDataRole.UserRole) or {}).get("node_id") or "")
                            if prev_item is not None
                            else ""
                        )
                        self._expand_design_node(target_nid)
                        if prev_nid == target_nid:
                            part_id = int(candidate.get("object_id") or 0)
                            if part_id > 0:
                                self._activate_part_identity(part_id, norm_code)
                        return
        self._pending_auto_locate_code = norm_code
        self._start_search(norm_code, push_history=True)

    @staticmethod
    def _match_uploaded_document(
        documents: list[dict[str, Any]],
        payload: dict[str, Any],
    ) -> dict[str, Any] | None:
        drawing_id = int(payload.get("drawing_id") or 0)
        class_id = int(payload.get("class_id") or 0)
        if drawing_id <= 0:
            return None
        matches = [
            doc for doc in documents
            if int(doc.get("object_id") or 0) == drawing_id
            and (not class_id or int(doc.get("class_id") or 0) == class_id)
        ]
        return dict(matches[0]) if len(matches) == 1 else None

    def open_uploaded_version(self, payload: dict[str, Any]) -> None:
        """Open the exact iteration confirmed for a batch upload, or fall back to version history."""
        info = dict(payload or {})
        try:
            settings = self._settings()
            origin_server = str(info.get("server") or "").strip()
            origin_port = int(info.get("port") or 0)
            if (
                (origin_server and origin_server.casefold() != settings["server_ip"].casefold())
                or (origin_port and origin_port != int(settings["server_port"]))
            ):
                raise QueryServiceError(
                    "本次上传来自 CAXA %s:%s，请切换查询页的服务器和端口后再查看。"
                    % (origin_server or "未知", origin_port or "未知")
                )
        except QueryServiceError as exc:
            self.status_label.setText(str(exc))
            QMessageBox.warning(self, "查看本次上传", str(exc))
            return

        self._query_request += 1
        self._nav_request += 1
        self._lower_request += 1
        self._preview_request = self._lower_request
        query_req_id = self._query_request
        nav_req_id = self._nav_request
        lower_req_id = self._lower_request

        code = drawing_bundle.normalize_code(info.get("code"))
        part_code = drawing_bundle.normalize_code(info.get("part_code")) or (
            code[1:]
            if (drawing_bundle.infer_kind(code)[0] == "process_doc" and len(code) > 1)
            else code
        )
        target_iterator = (
            str(info.get("iterator_no") or "").strip() if info.get("class_id") else ""
        )

        self._set_query_busy(True)
        self._set_lower_busy(True)
        self.status_label.setText(
            "正在定位本次上传版本：%s%s…"
            % (code or info.get("drawing_id") or "", (" [%s]" % target_iterator) if target_iterator else "")
        )
        self._show_placeholder("正在读取该文档的版本历史并定位本次上传版次…")

        def _worker():
            service = self._connected_service(settings)
            navigation = None
            part_id = int(info.get("part_id") or 0)
            if part_code:
                try:
                    navigation = service.navigate(part_code)
                except Exception:
                    if not part_id:
                        raise
                located_id = int(((navigation or {}).get("part") or {}).get("object_id") or 0)
                if part_id and located_id != part_id:
                    navigation = None
                part_id = part_id or located_id

            if not part_id:
                raise QueryServiceError("未能定位本次上传的宿主零件：%s" % (part_code or "-"))
            documents = service.documents(part_id)
            doc = self._match_uploaded_document(documents, info)
            if doc is None:
                raise QueryServiceError(
                    "未能在 CAXA 中定位文档 %s（ID：%s）"
                    % (code or "-", info.get("drawing_id") or "未知")
                )

            history_info = service.drawing_history_info(part_id, doc)
            history = list(history_info.get("history") or [])

            matched_rows = []
            if target_iterator:
                norm_itr = target_iterator.casefold()
                matched_rows = [
                    vrow
                    for vrow in history
                    if str(vrow.get("iterator_no") or "").strip().casefold() == norm_itr
                    and int(vrow.get("object_id") or 0) > 0
                ]
            unique_vids = {int(vrow.get("object_id") or 0) for vrow in matched_rows}
            if target_iterator and len(unique_vids) == 1:
                matched_row = matched_rows[0]
                matched_vid = int(matched_row["object_id"])
                matched_itr = str(matched_row.get("iterator_no") or target_iterator).strip()
                if query_logic.is_pdf_document(doc):
                    pdf_path = service.download_version(
                        doc, version_object_id=matched_vid
                    )
                    preview_path, actual_index, total_pages = service.render_pdf_page(
                        pdf_path, page_index=0
                    )
                    return {
                        "mode": "preview_version",
                        "navigation": navigation,
                        "documents": documents,
                        "document": doc,
                        "iterator_no": matched_itr,
                        "version_object_id": matched_vid,
                        "pdf_path": pdf_path,
                        "preview_path": preview_path,
                        "page_index": actual_index,
                        "page_count": total_pages,
                    }
                return {
                    "mode": "non_pdf_version",
                    "navigation": navigation,
                    "documents": documents,
                    "document": doc,
                    "iterator_no": matched_itr,
                    "version_object_id": matched_vid,
                }

            return {
                "mode": "versions_fallback",
                "navigation": navigation,
                "documents": documents,
                "document": doc,
                "target_iterator": target_iterator,
                "versions": history,
                "errors": [],
            }

        run_in_daemon(
            _worker,
            on_result=lambda res, qrid=query_req_id, nrid=nav_req_id, lrid=lower_req_id: self._on_open_uploaded_version_done(
                qrid, nrid, lrid, res
            ),
            on_error=lambda exc, qrid=query_req_id, nrid=nav_req_id, lrid=lower_req_id: self._on_open_uploaded_version_error(
                qrid, nrid, lrid, exc
            ),
            parent=self,
            name="caxa-qt-open-uploaded-version",
        )

    def _on_open_uploaded_version_done(
        self,
        query_req_id: int,
        nav_req_id: int,
        lower_req_id: int,
        payload: dict[str, Any],
    ) -> None:
        if (
            self._closed
            or query_req_id != self._query_request
            or nav_req_id != self._nav_request
            or lower_req_id != self._lower_request
        ):
            return
        self._set_query_busy(False)
        self._set_lower_busy(False)

        navigation = payload.get("navigation")
        documents = list(payload.get("documents") or [])
        doc = dict(payload.get("document") or {})
        if isinstance(navigation, dict) and navigation.get("part"):
            self._nav_cache.clear()
            self._cache_part_result(navigation, documents)
            self._root_navigation = navigation
            self._navigation = navigation
            self._documents = documents
            self._fill_navigation(navigation)
            self._fill_documents(documents)
            self._set_initial_pane_split()
            self._select_document_in_table(doc)
        self._current_document = doc
        self._update_doc_action_buttons()

        mode = str(payload.get("mode") or "")
        if mode == "preview_version":
            matched_itr = str(payload.get("iterator_no") or "").strip()
            suffix = " [本次上传 %s]" % matched_itr
            self._on_preview_done(
                lower_req_id,
                doc,
                str(payload.get("pdf_path") or ""),
                str(payload.get("preview_path") or ""),
                suffix,
                int(payload.get("page_index") or 0),
                int(payload.get("page_count") or 1),
                False,
            )
            self.status_label.setText(
                "已定位本次上传版本：%s（版次 %s）"
                % (doc.get("name") or doc.get("draw_no") or "", matched_itr)
            )
            return

        if mode == "non_pdf_version":
            matched_itr = str(payload.get("iterator_no") or "").strip()
            self._set_active_lower_mode("preview")
            self.lower_title_label.setText(
                "本次上传 · %s [%s]" % (doc.get("name") or "", matched_itr)
            )
            self._show_placeholder(
                "已精确定位到本次上传版本（版次 %s），但当前文件不是 PDF（%s），无法嵌入预览。"
                % (matched_itr, doc.get("file_type") or "未知类型")
            )
            self.status_label.setText(
                "已定位本次上传版本：%s（版次 %s，非 PDF）"
                % (doc.get("name") or "", matched_itr)
            )
            return

        versions = list(payload.get("versions") or [])
        errors = list(payload.get("errors") or [])
        self._on_versions_done(lower_req_id, doc, versions, errors)
        self.lower_title_label.setText(
            "工作版本 · %s（本次版次未能精确定位）" % (doc.get("name") or "")
        )
        self.status_label.setText(
            "本次版次未能精确定位：已打开该文档的版本历史（共 %d 个版本），请对照确认。"
            % len(versions)
        )

    def _on_open_uploaded_version_error(
        self,
        query_req_id: int,
        nav_req_id: int,
        lower_req_id: int,
        exc: Exception,
    ) -> None:
        if (
            self._closed
            or query_req_id != self._query_request
            or nav_req_id != self._nav_request
            or lower_req_id != self._lower_request
        ):
            return
        self._set_query_busy(False)
        self._set_lower_busy(False)
        self._show_placeholder("定位本次上传版本失败：%s" % exc)
        self.status_label.setText("定位本次上传版本失败：%s" % exc)
        QMessageBox.warning(self, "查看本次上传", str(exc))

    def sync_after_caxa_write(self, payload: dict[str, Any] | None = None) -> None:
        """Invalidate/refresh cached design tree nodes & current docs after CAXA writes."""
        info = payload if isinstance(payload, dict) else {}
        all_codes: list[str] = []
        for key in ("codes", "parent_codes"):
            for value in info.get(key) or []:
                norm = drawing_bundle.normalize_code(value)
                if norm and norm not in all_codes:
                    all_codes.append(norm)
        folder_paths = [
            str(p or "").strip()
            for p in (info.get("folder_paths") or [])
            if str(p or "").strip()
        ]
        affected_ids: list[str] = []
        if self._design_cache is not None and (all_codes or folder_paths):
            try:
                affected_ids = self._design_cache.mark_stale_for_write(
                    part_identities=all_codes,
                    folder_paths=folder_paths,
                )
            except Exception:
                affected_ids = []
        code_set = {c.casefold() for c in all_codes}
        for key in list(self._nav_cache.keys()):
            if key[0] == "code" and str(key[1] or "").casefold() in code_set:
                self._nav_cache.pop(key, None)
        if self._navigation is not None:
            nav_part = self._navigation.get("part") or {}
            nav_code = str(nav_part.get("identity") or "").strip()
            nav_id = int(nav_part.get("object_id") or 0)
            if nav_code and nav_code.casefold() in code_set and nav_id > 0:
                self._nav_cache.pop(("id", nav_id), None)
                self._activate_part_identity(nav_id, nav_code)
        busy_any = (
            self._design_syncing
            or self._design_loading
            or self._design_locating
        )
        if not busy_any and affected_ids:
            for nid in affected_ids:
                tree_item = self._design_nodes.get(nid)
                if tree_item is not None and tree_item.isExpanded():
                    row = tree_item.data(0, Qt.ItemDataRole.UserRole)
                    if (
                        isinstance(row, dict)
                        and row.get("kind") in ("folder", "product", "part")
                        and not row.get("cycle")
                    ):
                        self._load_design_network_children(tree_item)
                        break
        if affected_ids:
            self.design_status_label.setText(
                "已同步 CAXA 变更：%d 处设计树缓存已刷新/待更新。" % len(affected_ids)
            )

    def _refresh_selected_design_node(self) -> None:
        item = self.design_tree.currentItem()
        if item is None:
            return
        row = item.data(0, Qt.ItemDataRole.UserRole)
        if (
            not isinstance(row, dict)
            or row.get("placeholder")
            or row.get("load_more")
            or row.get("cycle")
        ):
            return
        if row.get("kind") not in ("folder", "product", "part"):
            return
        self._load_design_network_children(item)

    def _copy_design_node_text(self) -> None:
        item = self.design_tree.currentItem()
        if item is None:
            return
        row = item.data(0, Qt.ItemDataRole.UserRole)
        if not isinstance(row, dict):
            return
        identity = str(row.get("identity") or "").strip()
        name = str(row.get("name") or "").strip()
        text = ("%s %s" % (identity, name)).strip() if identity else name
        if not text:
            return
        cb = QApplication.clipboard()
        if cb is not None:
            cb.setText(text)
        self.design_status_label.setText("已复制：%s" % text)

    def _export_selected_design_node(self) -> None:
        item = self.design_tree.currentItem()
        if item is None:
            return
        row = item.data(0, Qt.ItemDataRole.UserRole)
        if not isinstance(row, dict) or row.get("kind") != "part":
            return
        identity = str(row.get("identity") or "").strip()
        name = str(row.get("name") or "").strip()
        if identity:
            self._open_export_dialog(identity, name)

    def _upgrade_selected_drawing(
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
        if self._upload_page is None:
            return
        if self._upload_page.is_busy() or self._single_upgrade_busy:
            QMessageBox.warning(
                self, "正在处理", "上传页当前有任务在执行，请等待完成后再发起升版。"
            )
            return
        try:
            settings, wf_options = self._upload_page.current_upgrade_config()
        except ui_logic.SettingsError as exc:
            QMessageBox.warning(
                self,
                "上传页配置不完整",
                "%s\n请先在上传页填写完整的 CAXA 服务器与账号配置。" % exc,
            )
            return
        try:
            query_settings = self._settings()
        except QueryServiceError:
            query_settings = None
        if query_settings and (
            query_settings["server_ip"].casefold() != settings["ip"].casefold()
            or int(query_settings["server_port"]) != int(settings["port"])
        ):
            QMessageBox.warning(
                self,
                "CAXA 服务器或端口不同",
                "请让查询页和上传页连接同一 CAXA 服务器及端口，再为所选文档升版。",
            )
            return
        local_pdf, _ = QFileDialog.getOpenFileName(
            self,
            "选择用于升版 %s 的本地 PDF 图纸" % target_code,
            "",
            "PDF (*.pdf)",
        )
        if not local_pdf:
            return
        dlg = QtUpgradeDrawingDialog(
            self,
            target_code=target_code,
            target_name=target_name,
            target_kind=target_kind,
            target_machine=target_machine,
            target_filename=target_filename,
            series_product_name=series_product_name,
            series_product_folder=series_product_folder,
            local_pdf_path=local_pdf,
            upload_settings=settings,
            service_provider=self._service_instance,
            query_settings=query_settings,
            current_document=current_document,
            target_part_id=target_part_id,
        )
        if dlg.exec() != QDialog.DialogCode.Accepted:
            return
        item = dlg.upgrade_manifest_item()
        if not item:
            return
        manifest = {
            "schema": "caxa-drawing-upload-bundle",
            "schema_version": 1,
            "batch_id": "UPG-%s" % target_code,
            "items": [item],
            "assemblies": [],
            "manual_borrows": [],
            "relations": [],
            "warnings": [],
        }
        snapshot = ui_logic.snapshot_manifest(manifest)
        snapshot["force_new_task"] = True
        self._launch_single_upgrade(snapshot, settings, wf_options, item)

    def _launch_single_upgrade(
        self,
        snapshot: dict[str, Any],
        settings: dict[str, Any],
        wf_options: dict[str, Any],
        item: dict[str, Any],
    ) -> None:
        code = str(item.get("code") or "")
        self._single_upgrade_busy = True
        if self._upload_page is not None:
            self._upload_page.set_busy(True)
            self._upload_page.log(
                "从图纸查询发起单图升版：%s（%s）"
                % (code, item.get("target") or item.get("source") or "")
            )
        self.status_label.setText("正在升版 %s…" % code)

        def _worker():
            log_fn = (
                self._upload_page.log
                if self._upload_page is not None
                else print
            )
            return upload_bundle(
                snapshot,
                ui_logic.account_from(settings),
                on_duplicate="append_iteration",
                borrow_missing=True,
                start_workflow=bool(settings.get("start_workflow")),
                workflow_only=False,
                workflow_template_id=int(wf_options.get("template_id", 1)),
                workflow_template_instance_id=int(
                    wf_options.get("template_instance_id", 31)
                ),
                workflow_process_def_id=str(
                    wf_options.get("process_def_id", "2")
                ),
                workflow_activity_def_id=str(
                    wf_options.get("activity_def_id", "4")
                ),
                performer_name=(
                    str(settings.get("performer") or "")
                    or str(wf_options.get("default_performer") or "")
                ),
                log=log_fn,
                force_new_task=True,
                auto_confirm="yes",
            )

        def _done(result: dict[str, Any]) -> None:
            if self._closed:
                return
            self._single_upgrade_busy = False
            if self._upload_page is not None:
                self._upload_page.set_busy(False)
            summary = ui_logic.summary_message(result)
            if result.get("ok"):
                self.status_label.setText("升版完成：%s" % code)
                QMessageBox.information(self, "升版完成", summary)
            else:
                self.status_label.setText("升版未全部成功：%s" % code)
                QMessageBox.warning(self, "升版结果（需人工确认）", summary)
            self.sync_after_caxa_write(
                {
                    "codes": [code],
                    "folder_paths": (
                        [str(item.get("series_product_folder") or "")]
                        if item.get("series_product_folder")
                        else []
                    ),
                    "reason": "single_upgrade",
                }
            )

        def _error(exc: Exception) -> None:
            if self._closed:
                return
            self._single_upgrade_busy = False
            if self._upload_page is not None:
                self._upload_page.set_busy(False)
                self._upload_page.log(
                    "单图升版失败 %s：%s: %s" % (code, type(exc).__name__, exc)
                )
            self.status_label.setText("升版失败：%s" % exc)
            QMessageBox.critical(
                self, "升版失败", "%s: %s" % (type(exc).__name__, exc)
            )

        run_in_daemon(
            _worker,
            on_result=_done,
            on_error=_error,
            parent=self,
            name="caxa-qt-single-upgrade",
        )

    def _load_design_network_children(
        self,
        item: QTreeWidgetItem,
    ) -> None:
        row = item.data(0, Qt.ItemDataRole.UserRole)
        if not isinstance(row, dict) or row.get("cycle"):
            return
        cache = self._design_cache
        if cache is None:
            return
        node_id = str(row.get("node_id") or "")
        kind = str(row.get("kind") or "")
        part_id = int(row.get("object_id") or 0)
        self._design_request += 1
        request_id = self._design_request
        self._design_loading = True
        self._update_design_busy_ui()
        self.design_status_label.setText(
            "正在读取 %s 的直接子项…"
            % (row.get("identity") or row.get("name") or node_id)
        )
        try:
            settings = self._settings()
        except QueryServiceError as exc:
            self._design_loading = False
            self._update_design_busy_ui()
            self.design_status_label.setText(str(exc))
            return
        if kind == "part":
            self._load_design_part_children_sql(
                item,
                row,
                settings,
                request_id,
                node_id,
                part_id,
            )
            return

        def _worker():
            service = self._service_instance()
            service.connect(settings)
            if kind == "folder":
                data = row.get("data") or {}
                children = service.products_in_folder(
                    str(data.get("path") or row.get("name") or "")
                )
                with cache.batch():
                    cache.replace_folder_products(node_id, children)
                    updated_row = cache.node(node_id)
                    cached_children = cache.children(node_id)
                return (len(children), cached_children, updated_row)
            if kind == "product":
                children = service.product_root_parts(part_id)
                with cache.batch():
                    cache.replace_product_roots([node_id], children)
                    updated_row = cache.node(node_id)
                    cached_children = cache.children(node_id)
                return (len(children), cached_children, updated_row)
            children = service.part_children(part_id)
            with cache.batch():
                cache.replace_part_children(node_id, children, complete=True)
                updated_row = cache.node(node_id)
                cached_children = cache.children(node_id)
            return (len(children), cached_children, updated_row)

        def _done(payload):
            if self._closed or request_id != self._design_request:
                return
            fetched_count, cached_children, updated_row = payload
            current = self._design_nodes.get(node_id)
            if current is not None:
                if updated_row is not None:
                    current.setData(0, Qt.ItemDataRole.UserRole, updated_row)
                self._mount_design_children(current, cached_children)
                current.setExpanded(True)
            self._design_loading = False
            self._update_design_busy_ui()
            self.design_status_label.setText(
                "已缓存 %s 的 %d 个%s。"
                % (
                    row.get("identity") or row.get("name") or "",
                    fetched_count,
                    "产品" if kind == "folder" else "直接子项",
                )
            )

        def _error(exc):
            if self._closed or request_id != self._design_request:
                return
            self._design_loading = False
            self._update_design_busy_ui()
            self.design_status_label.setText(
                "读取设计树子项失败：%s" % exc
            )

        run_in_daemon(
            _worker,
            on_result=_done,
            on_error=_error,
            parent=self,
            name="caxa-qt-design-tree-children",
        )

    def _load_design_part_children_sql(
        self,
        item: QTreeWidgetItem,
        row: dict[str, Any],
        settings: dict[str, Any],
        request_id: int,
        node_id: str,
        part_id: int,
    ) -> None:
        cache = self._design_cache
        if cache is None:
            self._design_loading = False
            self._update_design_busy_ui()
            return

        def worker():
            service = self._service_instance()
            service.connect(settings)
            children = service.part_children_sql(part_id)
            with cache.batch():
                cache.replace_part_children(
                    node_id,
                    children,
                    complete=True,
                    total_count=len(children),
                )
                updated_row = cache.node(node_id)
                cached_children = cache.children(node_id)
            return (len(children), cached_children, updated_row)

        def done(payload):
            if self._closed or request_id != self._design_request:
                return
            fetched_count, cached_children, updated_row = payload
            current = self._design_nodes.get(node_id)
            if current is not None:
                if updated_row is not None:
                    current.setData(0, Qt.ItemDataRole.UserRole, updated_row)
                self._mount_design_children(current, cached_children)
                current.setExpanded(True)
            self._design_loading = False
            self._update_design_busy_ui()
            self.design_status_label.setText(
                "已通过 CAXA 只读数据库加载 %s 的 %d 个直接子项。"
                % (
                    row.get("identity") or row.get("name") or "",
                    fetched_count,
                )
            )

        def error(exc):
            if self._closed or request_id != self._design_request:
                return
            if isinstance(exc, (QueryCancelledError, QueryServiceError)) or getattr(
                exc, "cancelled", False
            ):
                self._design_loading = False
                self._update_design_busy_ui()
                self.design_status_label.setText(str(exc))
                return
            self.design_status_label.setText(
                "只读数据库查询不可用，回退到 EAP 分页读取…"
            )
            self._load_design_part_children_pages(
                item,
                row,
                settings,
                request_id,
                node_id,
                part_id,
                start_offset=0,
            )

        run_in_daemon(
            worker,
            on_result=done,
            on_error=error,
            parent=self,
            name="caxa-qt-design-tree-part-sql",
        )

    def _load_design_part_children_pages(
        self,
        item: QTreeWidgetItem,
        row: dict[str, Any],
        settings: dict[str, Any],
        request_id: int,
        node_id: str,
        part_id: int,
        *,
        start_offset: int = 0,
    ) -> None:
        cache = self._design_cache
        if cache is None:
            self._design_loading = False
            self._update_design_busy_ui()
            return
        page_size = 40
        pages_per_batch = 2

        def load_page(start: int, remaining_budget: int) -> None:
            if self._closed or request_id != self._design_request:
                return

            def worker():
                service = self._service_instance()
                service.connect(settings)
                page = service.part_children_page(
                    part_id,
                    start=start,
                    limit=page_size,
                )
                children = page.get("children") or []
                is_more = bool(page.get("has_more"))
                total = int(page.get("total_count") or 0)
                next_offset = int(
                    page.get("next_offset") or (start + len(children))
                )
                can_continue = (
                    is_more and len(children) > 0 and next_offset > start
                )
                with cache.batch():
                    if start == 0:
                        cache.replace_part_children(
                            node_id,
                            children,
                            complete=not can_continue,
                            total_count=total or len(children),
                        )
                    else:
                        cache.append_part_children(
                            node_id,
                            children,
                            complete=not can_continue,
                            total_count=total or next_offset,
                        )
                    updated_row = cache.node(node_id)
                    all_cached = cache.children(node_id)
                return {
                    "children": children,
                    "all_cached": all_cached,
                    "updated_row": updated_row,
                    "total": total,
                    "next_offset": next_offset,
                    "can_continue": can_continue,
                }

            def done(result: dict[str, Any]):
                if self._closed or request_id != self._design_request:
                    return
                current = self._design_nodes.get(node_id)
                if current is None:
                    self._design_loading = False
                    self._update_design_busy_ui()
                    return
                updated_row = result["updated_row"]
                if updated_row is not None:
                    current.setData(0, Qt.ItemDataRole.UserRole, updated_row)
                self._remove_load_more_items(current)
                all_cached = result["all_cached"]
                if start == 0:
                    self._mount_design_children(current, all_cached)
                else:
                    self.design_tree.setUpdatesEnabled(False)
                    try:
                        for cached_row in all_cached:
                            cid = str(cached_row.get("node_id") or "")
                            if cid and cid in self._design_nodes:
                                continue
                            self._design_item_for_row(cached_row, current)
                        self._sort_tree_children_recursive(
                            current, self._design_sort_mode()
                        )
                    finally:
                        self.design_tree.setUpdatesEnabled(True)
                    filter_text = self.design_filter_edit.text().strip()
                    if filter_text:
                        self._apply_design_filter(filter_text)
                current.setExpanded(True)
                total = int(result["total"] or 0)
                next_offset = int(result["next_offset"] or 0)
                can_continue = bool(result["can_continue"])
                if can_continue and remaining_budget > 1:
                    self.design_status_label.setText(
                        "正在加载 %s：%d / %d 个直接子项…"
                        % (
                            row.get("identity") or row.get("name") or "",
                            next_offset,
                            total,
                        )
                    )
                    QTimer.singleShot(
                        0,
                        lambda off=next_offset, rem=remaining_budget - 1: load_page(
                            off, rem
                        ),
                    )
                    return
                if can_continue:
                    self._design_load_more_item(
                        current,
                        node_id=node_id,
                        part_id=part_id,
                        next_offset=next_offset,
                        total_count=total,
                        row=updated_row or row,
                    )
                    self._design_loading = False
                    self._update_design_busy_ui()
                    self.design_status_label.setText(
                        "已加载 %s 的前 %d / %d 个直接子项；可点击“加载更多子项…”继续。"
                        % (
                            row.get("identity") or row.get("name") or "",
                            next_offset,
                            total,
                        )
                    )
                    return
                self._design_loading = False
                self._update_design_busy_ui()
                self.design_status_label.setText(
                    "已加载 %s 的 %d 个直接子项。"
                    % (
                        row.get("identity") or row.get("name") or "",
                        len(all_cached),
                    )
                )

            def error(exc):
                if self._closed or request_id != self._design_request:
                    return
                if start > 0:
                    current = self._design_nodes.get(node_id)
                    if current is not None:
                        current_row = current.data(0, Qt.ItemDataRole.UserRole)
                        effective_row = (
                            current_row
                            if isinstance(current_row, dict)
                            else row
                        )
                        total_count = int(
                            effective_row.get("children_total") or 0
                        )
                        self._remove_load_more_items(current)
                        self._design_load_more_item(
                            current,
                            node_id=node_id,
                            part_id=part_id,
                            next_offset=start,
                            total_count=total_count,
                            row=effective_row,
                        )
                        filter_text = self.design_filter_edit.text().strip()
                        if filter_text:
                            self._apply_design_filter(filter_text)
                self._design_loading = False
                self._update_design_busy_ui()
                self.design_status_label.setText(
                    "读取设计树子项失败；已保留前 %d 项：%s"
                    % (start, exc)
                )

            run_in_daemon(
                worker,
                on_result=done,
                on_error=error,
                parent=self,
                name="caxa-qt-design-tree-part-page",
            )

        load_page(start_offset, pages_per_batch)

    def _sync_design_tree(
        self,
        settings: dict[str, Any] | None = None,
        *,
        force: bool,
    ) -> None:
        if self._design_syncing:
            return
        try:
            settings = settings or self._settings()
        except QueryServiceError as exc:
            self.design_status_label.setText(str(exc))
            return
        self._ensure_design_cache(settings)
        cache = self._design_cache
        cache_path = self._design_cache_path
        if cache is None:
            return
        if not force and not cache.is_stale():
            return
        self._design_sync_request += 1
        sync_request_id = self._design_sync_request
        self._design_syncing = True
        self._update_design_busy_ui()
        self.design_status_label.setText(
            "正在后台刷新产品目录与产品清单；界面仍可浏览本地缓存…"
        )

        def _worker():
            service = self._service_instance()
            service.connect(settings)
            folders = service.product_folders()
            with cache.batch():
                cache.replace_skeleton(
                    folders,
                    [],
                    error="",
                    preserve_products=True,
                )
            return folders, ""

        def _done(result):
            if (
                self._closed
                or sync_request_id != self._design_sync_request
                or cache_path != self._design_cache_path
            ):
                return
            folders, error = result
            self._design_syncing = False
            self._update_design_busy_ui()
            self._render_design_tree(preserve_expanded=True)
            if error:
                self.design_status_label.setText(
                    "目录已缓存；产品清单读取未完成：%s" % error
                )
            else:
                self.design_status_label.setText(
                    "ProductFolder 缓存完成：%d 个目录；展开目录时再读取产品。"
                    % len(folders)
                )

        def _error(exc):
            if (
                self._closed
                or sync_request_id != self._design_sync_request
                or cache_path != self._design_cache_path
            ):
                return
            self._design_syncing = False
            self._update_design_busy_ui()
            try:
                cache.set_meta("last_error", str(exc))
            except Exception:
                pass
            self.design_status_label.setText(
                "刷新设计树失败，继续显示本地缓存：%s" % exc
            )

        run_in_daemon(
            _worker,
            on_result=_done,
            on_error=_error,
            parent=self,
            name="caxa-qt-design-tree-sync",
        )

    def _refresh_design_tree(self) -> None:
        self._sync_design_tree(force=True)

    def _locate_nav_in_design_tree(self) -> None:
        row = self._selected_nav_row()
        if not row:
            return
        try:
            settings = self._settings()
        except QueryServiceError as exc:
            self.status_label.setText(str(exc))
            return
        self._ensure_design_cache(settings)
        cache = self._design_cache
        cache_path = self._design_cache_path
        if cache is None:
            return
        kind = str(row.get("kind") or "")
        data = row.get("data") or {}
        target_kind = kind
        target_id = 0
        identity = ""
        folder_path = ""
        preferred_parent_id = 0
        node_id = ""
        if kind == "folder":
            folder_path = str(data.get("path") or row.get("name") or "")
            node_id = design_tree.folder_node_id(folder_path)
            if cache.meta("folder_products_loaded:" + node_id):
                self._expand_design_node(node_id)
                return
        elif kind == "product":
            target_id = int(data.get("product_id") or row.get("object_id") or 0)
            paths = query_logic.normalize_folder_paths(data)
            folder_path = str(paths[0]) if paths else ""
            rooted_folder = next(
                (
                    path for path in paths
                    if cache.folder_path_exists(path)
                ),
                "",
            )
            if rooted_folder:
                folder_path = rooted_folder
            node_id = design_tree.product_node_id(target_id, folder_path)
            ancestors = cache.ancestor_path(node_id)
            if (
                target_id > 0
                and ancestors
                and ancestors[0].get("node_id") == design_tree.ROOT_NODE_ID
                and ancestors[-1].get("node_id") == node_id
            ):
                self._expand_design_node(node_id)
                return
        else:
            if kind == "part":
                target_id = int(data.get("object_id") or row.get("object_id") or 0)
                identity = str(
                    data.get("identity") or row.get("identity") or ""
                ).strip()
            elif kind == "parent":
                target_id = int(data.get("parent_id") or 0)
                identity = str(data.get("parent_identity") or "").strip()
            else:
                target_id = int(data.get("child_id") or 0)
                identity = str(data.get("child_identity") or "").strip()
                if self._navigation is not None:
                    preferred_parent_id = int(
                        self._navigation["part"].get("object_id") or 0
                    )
            if target_id > 0:
                with cache.batch():
                    cached_nodes = cache.find_part_nodes(target_id)
                    chosen_id = ""
                    for candidate in cached_nodes:
                        ancestors = cache.ancestor_path(candidate["node_id"])
                        if (
                            not ancestors
                            or ancestors[0].get("node_id")
                            != design_tree.ROOT_NODE_ID
                        ):
                            continue
                        if preferred_parent_id > 0 and len(ancestors) >= 2:
                            if (
                                int(ancestors[-2].get("object_id") or 0)
                                == preferred_parent_id
                            ):
                                chosen_id = candidate["node_id"]
                                break
                        if not chosen_id:
                            chosen_id = candidate["node_id"]
                if chosen_id:
                    self._expand_design_node(chosen_id)
                    return

        self._design_request += 1
        request_id = self._design_request
        self._design_locating = True
        self._update_design_busy_ui()
        self.left_tabs.setCurrentIndex(0)
        self.design_status_label.setText(
            "正在定位设计树位置：%s…" % (identity or row.get("text") or "")
        )
        navigation = self._navigation

        def _worker():
            service = self._service_instance()
            service.connect(settings)
            folder_products_cache: dict[str, list[dict[str, Any]]] = {}

            def part_children_fast(current_id):
                try:
                    return service.part_children_sql(current_id)
                except QueryCancelledError:
                    raise
                except Exception:
                    return service.part_children(current_id)

            def product_root_parts_fast(product_id):
                try:
                    return service.product_root_parts_sql(product_id)
                except QueryCancelledError:
                    raise
                except Exception:
                    return service.product_root_parts(product_id)

            if cache.count() <= 1:
                folders = service.product_folders()
                cache.replace_skeleton(folders, [], preserve_products=True)

            if target_kind == "folder":
                products = service.products_in_folder(folder_path)
                f_node = design_tree.folder_node_id(folder_path)
                cache.replace_folder_products(f_node, products)
                return f_node

            product_contexts = list(
                (navigation or {}).get("products") or []
            )
            if not product_contexts and identity:
                nav = service.navigate(identity)
                product_contexts = list(nav.get("products") or [])

            if target_kind == "product":
                for product in product_contexts:
                    product_id = int(product.get("product_id") or 0)
                    if target_id > 0 and product_id != target_id:
                        continue
                    path, products = resolve_cached_product_folder(
                        service, cache, product, folder_products_cache
                    )
                    if path:
                        cache.replace_folder_products(
                            design_tree.folder_node_id(path),
                            products,
                        )
                        return design_tree.product_node_id(target_id, path)
                if folder_path:
                    matching_context = next(
                        (
                            item for item in product_contexts
                            if int(item.get("product_id") or 0) == target_id
                        ),
                        None,
                    )
                    fallback = (
                        dict(matching_context)
                        if matching_context is not None
                        else {
                            "product_id": target_id,
                            "folder_paths": [folder_path],
                        }
                    )
                    path, products = resolve_cached_product_folder(
                        service, cache, fallback, folder_products_cache
                    )
                    if path:
                        cache.replace_folder_products(
                            design_tree.folder_node_id(path),
                            products,
                        )
                        return design_tree.product_node_id(target_id, path)
                raise QueryServiceError("无法确定产品所在目录")

            if target_id <= 0:
                raise QueryServiceError("无法确定要定位的零件")

            identity_by_id = {target_id: identity}
            preferred_identity = ""
            if preferred_parent_id > 0 and navigation is not None:
                preferred_identity = str(
                    (navigation.get("part") or {}).get("identity") or ""
                ).strip()
                if preferred_identity:
                    identity_by_id[preferred_parent_id] = preferred_identity

            def parent_rows(part_id: int) -> list[dict[str, Any]]:
                try:
                    rows = service.part_parents_sql(part_id)
                except QueryCancelledError:
                    raise
                except Exception:
                    identity_for_part = identity_by_id.get(part_id, "")
                    if not identity_for_part:
                        return []
                    nav = service.navigate(identity_for_part)
                    rows = list(nav.get("own_parents") or [])
                for row in rows:
                    if not isinstance(row, dict):
                        continue
                    parent_id = int(row.get("parent_id") or 0)
                    parent_identity = str(
                        row.get("parent_identity") or ""
                    ).strip()
                    if parent_id > 0 and parent_identity:
                        identity_by_id[parent_id] = parent_identity
                return rows

            for product in product_contexts:
                product_id = int(product.get("product_id") or 0)
                if product_id <= 0:
                    continue
                path, products = resolve_cached_product_folder(
                    service, cache, product, folder_products_cache
                )
                if not path:
                    continue
                folder_node = design_tree.folder_node_id(path) if path else ""
                if path:
                    cache.replace_folder_products(
                        folder_node,
                        products,
                    )
                product_node = design_tree.product_node_id(product_id, path)
                roots = product_root_parts_fast(product_id)
                cache.replace_product_roots([product_node], roots)
                root_ids = {
                    int(r.get("object_id") or r.get("part_id") or 0)
                    for r in roots
                }
                chain_base_id = (
                    preferred_parent_id if preferred_parent_id > 0 else target_id
                )
                chain_base_identity = identity_by_id.get(chain_base_id, identity)
                chain = query_logic.build_owner_chain_to_roots(
                    chain_base_id,
                    chain_base_identity,
                    root_ids,
                    parent_rows,
                )
                if (
                    preferred_parent_id > 0
                    and chain
                    and target_id not in {value[0] for value in chain}
                ):
                    chain.append((target_id, identity))
                if not chain or chain[0][0] not in root_ids:
                    continue

                parent_node = product_node
                found = ""
                for idx, (cur_id, _cur_identity) in enumerate(chain):
                    current_node = design_tree.part_node_id(
                        parent_node,
                        cur_id,
                    )
                    if cur_id == target_id:
                        found = current_node
                        break
                    children = part_children_fast(cur_id)
                    cache.replace_part_children(
                        current_node,
                        children,
                        complete=True,
                        total_count=len(children),
                    )
                    next_id = chain[idx + 1][0]
                    child_ids = {
                        int(
                            c.get("child_id")
                            or c.get("sub_id")
                            or c.get("object_id")
                            or 0
                        )
                        for c in children
                    }
                    if next_id not in child_ids:
                        parent_node = ""
                        break
                    parent_node = current_node
                if found:
                    return found
            raise QueryServiceError(
                "目标零件没有出现在查询所得产品设计树中"
            )

        def _done(resolved_node_id):
            if (
                self._closed
                or request_id != self._design_request
                or cache_path != self._design_cache_path
            ):
                return
            self._design_locating = False
            self._update_design_busy_ui()
            if not resolved_node_id:
                return
            self._expand_design_node(resolved_node_id)

        def _error(exc):
            if self._closed or request_id != self._design_request:
                return
            self._design_locating = False
            self._update_design_busy_ui()
            self.design_status_label.setText("定位设计树失败：%s" % exc)
            self.status_label.setText("定位设计树失败：%s" % exc)

        run_in_daemon(
            _worker,
            on_result=_done,
            on_error=_error,
            parent=self,
            name="caxa-qt-design-tree-locate",
        )

    @staticmethod
    def _has_real_design_children(item: QTreeWidgetItem) -> bool:
        count = item.childCount()
        if count <= 0:
            return False
        if count == 1:
            crow = item.child(0).data(0, Qt.ItemDataRole.UserRole)
            if isinstance(crow, dict) and crow.get("placeholder"):
                return False
        return True

    def _expand_design_node(self, node_id: str) -> None:
        cache = self._design_cache
        if cache is None:
            return
        with cache.batch():
            path = cache.ancestor_path(node_id)
        if not path:
            self.design_status_label.setText("设计树缓存中未找到目标节点。")
            return
        self.left_tabs.setCurrentIndex(0)
        if self.design_filter_edit.text().strip():
            self.design_filter_edit.clear()
        self.design_tree.blockSignals(True)
        try:
            with cache.batch():
                parent_item = None
                for row in path:
                    current_id = str(row.get("node_id") or "")
                    item = self._design_nodes.get(current_id)
                    if item is None and parent_item is not None:
                        self._load_design_cached_children(
                            parent_item, allow_partial=True
                        )
                        item = self._design_nodes.get(current_id)
                    if item is None and parent_item is None:
                        roots = self.design_tree.findItems(
                            self._design_item_label(row),
                            Qt.MatchFlag.MatchExactly
                            | Qt.MatchFlag.MatchRecursive,
                            0,
                        )
                        item = roots[0] if roots else None
                    if item is None:
                        self._render_design_tree()
                        item = self._design_nodes.get(current_id)
                    if item is None:
                        self.design_status_label.setText(
                            "定位到设计树时缺少上级节点：%s"
                            % (
                                row.get("identity")
                                or row.get("name")
                                or current_id
                            )
                        )
                        return
                    if self._has_real_design_children(item):
                        has_cached = True
                    else:
                        has_cached = self._load_design_cached_children(
                            item, allow_partial=True
                        )
                    if current_id != node_id or has_cached:
                        item.setExpanded(True)
                    parent_item = item
                target = self._design_nodes.get(node_id)
                if target is None:
                    self._render_design_tree()
                    target = self._design_nodes.get(node_id)
        finally:
            self.design_tree.blockSignals(False)
        if target is None:
            self.design_status_label.setText("设计树缓存中未找到目标节点。")
            return
        self.design_tree.setCurrentItem(target)
        self.design_tree.scrollToItem(
            target,
            QAbstractItemView.ScrollHint.PositionAtCenter,
        )
        self.design_status_label.setText(
            "已定位到设计树：%s"
            % (
                target.data(0, Qt.ItemDataRole.UserRole).get("identity")
                or target.text(0)
            )
        )

    def _set_initial_pane_split(self) -> None:
        if self._pane_initialized:
            return
        total_w = self.main_splitter.width()
        total_h = self.right_splitter.height()
        if total_w < 300 or total_h < 240:
            return
        left_target = max(310, min(430, int(total_w * 0.30)))
        self.main_splitter.setSizes([left_target, max(300, total_w - left_target)])
        lower_minimum = 280
        right_target = max(
            150, min(total_h - lower_minimum, int(total_h * 0.35))
        )
        self.right_splitter.setSizes(
            [right_target, max(lower_minimum, total_h - right_target)]
        )
        self._pane_initialized = True

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        if not self._pane_initialized:
            self._set_initial_pane_split()

    # ------------------------------------------------------------------
    # Connection Configuration & Lifecycle
    # ------------------------------------------------------------------

    def _read_upload_connection_settings(self) -> dict[str, Any]:
        if self._upload_page is None:
            raise QueryServiceError("未关联上传页，无法读取连接配置")
        getter = getattr(self._upload_page, "current_connection_settings", None)
        if not callable(getter):
            raise QueryServiceError("上传页未提供 current_connection_settings()")
        raw = getter() or {}
        server_ip = str(
            raw.get("server_ip")
            or raw.get("caxa_server_ip")
            or raw.get("ip")
            or ""
        ).strip()
        port_raw = (
            raw.get("server_port")
            or raw.get("caxa_server_port")
            or raw.get("port")
            or ""
        )
        user = str(
            raw.get("user")
            or raw.get("caxa_user")
            or raw.get("username")
            or ""
        ).strip()
        password = str(raw.get("password") or "")
        return {
            "server_ip": server_ip,
            "server_port": port_raw,
            "user": user,
            "password": password,
        }

    def _toggle_settings(self) -> None:
        if self._fixture_mode:
            return
        self._config_expanded = not self._config_expanded
        if self._config_expanded:
            self.config_card.show()
            self.settings_button.setText("收起连接配置")
            self._refresh_config_mode()
        else:
            self.config_card.hide()
            self.settings_button.setText("连接配置")

    def _on_reuse_toggled(self, checked: bool) -> None:
        if not self._fixture_mode and checked:
            try:
                cfg = config.load()
                if not cfg.get("query_reuse_upload_config", True):
                    cfg["query_reuse_upload_config"] = True
                    config.save(cfg)
                    self._config = cfg
            except Exception:
                pass
        self._refresh_config_mode()

    def _refresh_config_mode(self, *, initial: bool = False) -> None:
        if self._fixture_mode:
            self._config_expanded = False
            self.config_card.hide()
            self.settings_button.setText("离线夹具")
            self.settings_button.setEnabled(False)
            self.reuse_check.setText("离线夹具模式")
            self.reuse_check.setEnabled(False)
            self.mode_badge.setText("离线夹具模式")
            _set_object_name(self.mode_badge, "BadgeFixture")
            self.reuse_summary_label.setText(
                "离线夹具：%s" % self._fixture_root
            )
            self.reuse_summary_label.show()
            self.independent_panel.hide()
            self._set_query_controls()
            return

        reuse = self.reuse_check.isChecked()
        if reuse:
            try:
                up = self._read_upload_connection_settings()
                summary = "%s:%s / %s" % (
                    up["server_ip"] or "未填写服务器",
                    str(up["server_port"] or "8900"),
                    up["user"] or "未填写用户名",
                )
            except Exception:
                summary = "使用上传页 CAXA 配置"
            self.reuse_summary_label.setText("当前共用上传页连接：" + summary)
            self.reuse_summary_label.show()
            self.independent_panel.hide()
            self.mode_badge.setText("共用上传页")
            _set_object_name(self.mode_badge, "BadgeInfo")
            if initial:
                self._config_expanded = False
                self.config_card.hide()
                self.settings_button.setText("连接配置")
            else:
                self.settings_button.setText(
                    "收起连接配置" if self._config_expanded else "连接配置"
                )
        else:
            self._config_expanded = True
            self.config_card.show()
            self.settings_button.setText("收起连接配置")
            self.mode_badge.setText("独立查询配置")
            _set_object_name(self.mode_badge, "BadgeWarn")
            self.reuse_summary_label.hide()
            self.independent_panel.show()

        self._set_query_controls()
        if not initial:
            try:
                self._ensure_design_cache(self._settings())
            except QueryServiceError:
                pass

    def _settings(self) -> dict[str, Any]:
        if self._fixture_mode:
            cfg = fixture_settings()
            cfg["fixture_root"] = str(self._fixture_root)
            return cfg
        if self.reuse_check.isChecked():
            raw = self._read_upload_connection_settings()
            server_ip = raw["server_ip"]
            server_port = raw["server_port"]
            user = raw["user"]
            password = raw["password"]
        else:
            server_ip = self.query_ip_edit.text().strip()
            server_port = self.query_port_edit.text().strip()
            user = self.query_user_edit.text().strip()
            password = self.query_password_edit.text()

        try:
            port = int(server_port or 0)
        except (TypeError, ValueError) as exc:
            raise QueryServiceError("CAXA 端口必须是数字") from exc
        if not server_ip or port <= 0 or not user:
            raise QueryServiceError("请填写完整的 CAXA 服务器、端口和用户名")
        settings = {
            "server_ip": server_ip,
            "server_port": port,
            "user": user,
            "password": password,
        }
        if self.reuse_check.isChecked():
            signature = (
                settings["server_ip"],
                settings["server_port"],
                settings["user"],
                settings["password"],
            )
            if signature != self._saved_reuse_connection_signature:
                saver = getattr(
                    self._upload_page, "save_current_settings", None
                )
                if callable(saver):
                    result = saver()
                    if result is False:
                        raise QueryServiceError(
                            "无法保存上传页连接配置，已停止连接 CAXA"
                        )
                self._saved_reuse_connection_signature = signature
        return settings

    def _save_independent_config(self) -> None:
        try:
            updates = {
                "query_reuse_upload_config": False,
                "query_caxa_server_ip": self.query_ip_edit.text().strip(),
                "query_caxa_server_port": self.query_port_edit.text().strip(),
                "query_caxa_user": self.query_user_edit.text().strip(),
                "query_caxa_password_enc": config._protect(
                    self.query_password_edit.text()
                ),
            }
            cfg = config.load()
            cfg.update(updates)
            config.save(cfg)
            self._config = cfg
            try:
                self._ensure_design_cache(self._settings())
            except QueryServiceError:
                pass
            self.status_label.setText("独立查询配置已保存；上传页配置未被修改。")
        except Exception as exc:
            QMessageBox.critical(
                self,
                "保存查询配置失败",
                "%s: %s" % (type(exc).__name__, exc),
            )

    def _service_instance(self) -> CaxaQueryService:
        if self._closed:
            raise QueryServiceError("图纸查询窗口已关闭")
        if self._service is None:
            self._service = self._service_factory()
        return self._service

    def _connected_service(
        self, settings: dict[str, Any] | None = None
    ) -> CaxaQueryService:
        service = self._service_instance()
        cfg = settings if settings is not None else self._settings()
        service.connect(cfg)
        return service

    def on_tab_selected(self) -> None:
        if self._closed:
            return
        QTimer.singleShot(0, self._set_initial_pane_split)
        self._refresh_config_mode()
        try:
            settings = self._settings()
        except QueryServiceError:
            return
        self._ensure_design_cache(settings)
        key = (
            str(settings["server_ip"]),
            int(settings["server_port"]),
            str(settings["user"]),
            str(settings["password"]),
        )
        if key == self._preconnect_started_key:
            return
        self._preconnect_started_key = key

        def _preconnect():
            self._service_instance().connect(settings)
            return key

        run_in_daemon(
            _preconnect,
            on_result=self._on_preconnect_done,
            on_error=lambda _exc, k=key: self._on_preconnect_error(k),
            parent=self,
            name="caxa-qt-preconnect",
        )

    def _on_preconnect_done(self, _key) -> None:
        if self._closed:
            return
        if self._navigation is None:
            self.status_label.setText("已预连接 CAXA，可开始只读查询。")

    def _on_preconnect_error(self, key) -> None:
        if self._closed:
            return
        if self._preconnect_started_key == key:
            self._preconnect_started_key = None

    def shutdown(self) -> None:
        self._closed = True
        try:
            self.preview_widget.clear_preview()
        except Exception:
            pass
        service = self._service
        self._service = None
        if service is not None:
            closer = threading.Thread(
                target=service.close,
                name="caxa-qt-query-shutdown",
                daemon=True,
            )
            closer.start()
            closer.join(timeout=0.2)

    # ------------------------------------------------------------------
    # Search & History
    # ------------------------------------------------------------------

    def _clear_search_input(self) -> None:
        self.identity_combo.setEditText("")
        self.identity_combo.setFocus()

    def _record_recent_query(self, identity: str) -> None:
        text = str(identity or "").strip()
        if not text:
            return
        updated = [text] + [
            q for q in self._recent_queries if q.casefold() != text.casefold()
        ]
        self._recent_queries = updated[:20]
        current_text = self.identity_combo.currentText()
        self.identity_combo.blockSignals(True)
        try:
            self.identity_combo.clear()
            self.identity_combo.addItems(self._recent_queries)
            self.identity_combo.setEditText(current_text)
        finally:
            self.identity_combo.blockSignals(False)

    def _push_history(self, identity: str) -> None:
        text = str(identity or "").strip()
        if not text:
            return
        if 0 <= self._history_index < len(self._history):
            if self._history[self._history_index].casefold() == text.casefold():
                self._update_history_buttons()
                return
            self._history = self._history[: self._history_index + 1]
        self._history.append(text)
        if len(self._history) > 50:
            self._history = self._history[-50:]
        self._history_index = len(self._history) - 1
        self._update_history_buttons()

    def _update_history_buttons(self) -> None:
        can_back = (not self._query_busy) and self._history_index > 0
        can_forward = (not self._query_busy) and (
            0 <= self._history_index < len(self._history) - 1
        )
        self.back_button.setEnabled(can_back)
        self.forward_button.setEnabled(can_forward)

    def _history_back(self) -> None:
        if self._query_busy or self._history_index <= 0:
            return
        target_index = self._history_index - 1
        target = self._history[target_index]
        self.identity_combo.setEditText(target)
        self._start_search(
            target, push_history=False, pending_history_index=target_index
        )

    def _history_forward(self) -> None:
        if self._query_busy or not (
            0 <= self._history_index < len(self._history) - 1
        ):
            return
        target_index = self._history_index + 1
        target = self._history[target_index]
        self.identity_combo.setEditText(target)
        self._start_search(
            target, push_history=False, pending_history_index=target_index
        )

    def search(
        self,
        query_text: str | None = None,
        *,
        push_history: bool = True,
    ) -> bool:
        if isinstance(query_text, str):
            self.identity_combo.setEditText(query_text)
        return self._start_search(
            self.identity_combo.currentText(),
            push_history=push_history,
            pending_history_index=None,
        )

    def _search_or_cancel(self) -> None:
        if self._query_busy:
            self._cancel_search()
        else:
            self.search()

    def _cancel_search(self) -> None:
        self._query_request += 1
        self._nav_request += 1
        self._lower_request += 1
        self._design_request += 1
        self._preview_request = self._lower_request
        self._design_loading = False
        self._design_locating = False
        self._update_design_busy_ui()
        service = self._service
        if service is not None:
            try:
                service.abort()
            except Exception:
                pass
        self._set_query_busy(False)
        self._set_lower_busy(False)
        self.status_label.setText("查询已取消。")
        self._show_placeholder("查询已取消，可修改名称或图号后重新搜索。")

    def _start_search(
        self,
        raw_text: str,
        *,
        push_history: bool = True,
        pending_history_index: int | None = None,
    ) -> bool:
        self._refresh_config_mode()
        query_text = str(raw_text or "").strip()
        if not query_text:
            QMessageBox.warning(
                self, "图纸查询", "请输入图号、图纸文件名或名称片段。"
            )
            return False
        try:
            settings = self._settings()
        except QueryServiceError as exc:
            QMessageBox.warning(self, "图纸查询", str(exc))
            return False

        self._query_request += 1
        self._nav_request += 1
        self._lower_request += 1
        self._preview_request = self._lower_request
        request_id = self._query_request

        self._set_query_busy(True)
        self.status_label.setText(
            (
                "正在读取离线夹具并查询 %s…"
                if self._fixture_mode
                else "正在连接 CAXA 并查询 %s…"
            )
            % query_text
        )
        self._show_placeholder("正在匹配图号或文件名…")

        def _worker():
            service = self._service_instance()
            service.connect(settings)
            result = service.search_parts(query_text)
            matches = result["matches"]
            identities = {row["identity"] for row in matches}
            if not matches:
                raise QueryServiceError("未找到匹配的零件")
            parsed = result["query"]
            if parsed.get("has_display_name") and parsed.get("code"):
                exact_matches = [
                    row for row in matches if row["identity"] == parsed["code"]
                ]
                if len(exact_matches) == 1:
                    matches = exact_matches
            if len(identities) == 1 and len(matches) > 1:
                raise QueryServiceError(
                    "图号 %s 对应多个 Part，请先人工清理重复零件"
                    % next(iter(identities))
                )
            if len(matches) > 1:
                return ("choices", matches)
            identity = matches[0]["identity"]
            navigation = service.navigate(identity)
            documents = service.documents(navigation["part"]["object_id"])
            return ("done", identity, navigation, documents)

        run_in_daemon(
            _worker,
            on_result=lambda res, rid=request_id, qt=query_text, ph=push_history, phi=pending_history_index: self._on_search_worker_result(
                rid, qt, res, ph, phi
            ),
            on_error=lambda exc, rid=request_id, qt=query_text: self._on_search_error(
                rid, qt, exc
            ),
            parent=self,
            name="caxa-qt-search",
        )
        return True

    def _on_search_worker_result(
        self,
        request_id: int,
        query_text: str,
        outcome: tuple,
        push_history: bool,
        pending_history_index: int | None,
    ) -> None:
        if self._closed or request_id != self._query_request:
            return
        kind = outcome[0]
        if kind == "choices":
            matches = outcome[1]
            self._set_query_busy(False)
            dlg = PartSearchChoiceDialog(self, query_text, matches)
            if (
                dlg.exec() != QDialog.DialogCode.Accepted
                or not dlg.selected_identity
            ):
                self.status_label.setText(
                    "查询匹配到 %d 个零件，已取消选择。" % len(matches)
                )
                self._show_placeholder("已取消零件选择。")
                return
            selected = dlg.selected_identity
            try:
                settings = self._settings()
            except QueryServiceError as exc:
                self._set_query_busy(False)
                QMessageBox.warning(self, "图纸查询", str(exc))
                return
            self._set_query_busy(True)
            self.status_label.setText("正在加载 %s…" % selected)
            self._show_placeholder("正在加载所选零件的装配关系和文档…")

            def _load_selected():
                service = self._connected_service(settings)
                navigation = service.navigate(selected)
                documents = service.documents(navigation["part"]["object_id"])
                return (selected, navigation, documents)

            run_in_daemon(
                _load_selected,
                on_result=lambda res, rid=request_id, ph=push_history, phi=pending_history_index: self._on_search_done(
                    rid, res[0], res[1], res[2], ph, phi
                ),
                on_error=lambda exc, rid=request_id, sel=selected: self._on_search_error(
                    rid, sel, exc
                ),
                parent=self,
                name="caxa-qt-search-load",
            )
            return

        _tag, identity, navigation, documents = outcome
        self._on_search_done(
            request_id,
            identity,
            navigation,
            documents,
            push_history,
            pending_history_index,
        )

    def _on_search_error(
        self, request_id: int, identity: str, exc: Exception
    ) -> None:
        if self._closed or request_id != self._query_request:
            return
        stage = str(getattr(exc, "stage", "") or "").strip()
        message = str(exc)
        detail = str(getattr(exc, "detail", "") or "").strip()
        if stage and stage.casefold() not in message.casefold():
            message = "%s：%s" % (stage, message)
        if detail and detail.casefold() not in message.casefold():
            message += "\n%s" % detail
        self._set_query_busy(False)
        self._set_lower_busy(False)
        self.status_label.setText("查询失败：%s" % message)
        self._show_placeholder("查询失败。")
        QMessageBox.critical(
            self,
            "图纸查询失败",
            "%s\n\n%s" % (identity, message),
        )

    def _on_search_done(
        self,
        request_id: int,
        identity: str,
        navigation: dict[str, Any],
        documents: list[dict[str, Any]],
        push_history: bool,
        pending_history_index: int | None = None,
    ) -> None:
        if self._closed or request_id != self._query_request:
            return
        self._nav_cache.clear()
        self._cache_part_result(navigation, documents)
        self._root_navigation = navigation
        self._navigation = navigation
        self._documents = documents
        self._current_document = None

        self._set_query_busy(False)
        self._set_lower_busy(False)
        self._fill_navigation(navigation)
        self._fill_documents(documents)
        self._set_initial_pane_split()

        part = navigation["part"]
        resolved_code = str(part.get("identity") or identity).strip()
        self._record_recent_query(resolved_code)
        if push_history:
            self._push_history(resolved_code)
        elif (
            pending_history_index is not None
            and 0 <= pending_history_index < len(self._history)
        ):
            self._history_index = pending_history_index
        self._update_history_buttons()
        self._update_doc_action_buttons()

        warnings = navigation.get("warnings") or []
        self.status_label.setText(
            "查询完成：%s %s；%d 个文档，%d 个直接子项。%s"
            % (
                resolved_code,
                part.get("name") or "",
                len(documents),
                len(navigation.get("children") or []),
                (" " + "；".join(warnings)) if warnings else "",
            )
        )

        first_document = documents[0] if documents else None
        if first_document is not None:
            self._select_document_in_table(first_document)
            self._preview_document(first_document)
        else:
            self._show_part_properties(navigation)

        self._start_document_sizes_if_needed(documents)

        pending_locate = self._pending_auto_locate_code
        if pending_locate:
            self._pending_auto_locate_code = ""
            if resolved_code.casefold() == pending_locate.casefold():
                root_item = self.nav_tree.topLevelItem(0)
                for row_idx in range(self.nav_tree.topLevelItemCount()):
                    candidate = self.nav_tree.topLevelItem(row_idx)
                    crow = candidate.data(0, Qt.ItemDataRole.UserRole)
                    if isinstance(crow, dict) and crow.get("kind") == "part":
                        root_item = candidate
                        break
                if root_item is not None:
                    self.nav_tree.setCurrentItem(root_item)
                self._locate_nav_in_design_tree()

    # ------------------------------------------------------------------
    # Navigation Tree & Caching
    # ------------------------------------------------------------------

    def _cache_part_result(
        self, navigation: dict[str, Any], documents: list[dict[str, Any]]
    ) -> None:
        part = navigation.get("part") or {}
        part_id = int(part.get("object_id") or 0)
        identity = str(part.get("identity") or "").strip().casefold()
        entry = (navigation, documents)
        if part_id > 0:
            self._nav_cache[("id", part_id)] = entry
        if identity:
            self._nav_cache[("code", identity)] = entry

    def _lookup_cached_part(
        self, part_id: int, identity: str
    ) -> tuple[dict[str, Any], list[dict[str, Any]]] | None:
        if part_id > 0 and ("id", part_id) in self._nav_cache:
            return self._nav_cache[("id", part_id)]
        code_key = str(identity or "").strip().casefold()
        if code_key and ("code", code_key) in self._nav_cache:
            return self._nav_cache[("code", code_key)]
        return None

    def _fill_navigation(self, navigation: dict[str, Any]) -> None:
        self.left_tabs.setCurrentIndex(1)
        self.nav_tree.blockSignals(True)
        try:
            self.nav_tree.clear()
            self._nav_nodes.clear()

            kind_labels = {
                "folder": "目录",
                "product": "产品",
                "parent": "归属上级",
                "part": "原件",
                "child_own": "归属子项",
                "child_borrow": "借用子项",
            }
            color_map = {
                "folder": PALETTE["tree_folder"],
                "product": PALETTE["tree_product"],
                "part": PALETTE["tree_nav_part"],
                "parent": PALETTE["tree_parent"],
                "child_own": PALETTE["success"],
                "child_borrow": PALETTE["tree_borrow"],
            }

            rows = query_logic.build_navigation_rows(navigation)
            center_item: QTreeWidgetItem | None = None

            for row in rows:
                kind = row["kind"]
                item = QTreeWidgetItem(
                    [row["text"], kind_labels.get(kind, "")]
                )
                item.setData(0, Qt.ItemDataRole.UserRole, row)
                item.setToolTip(0, row["text"])
                item.setTextAlignment(1, Qt.AlignmentFlag.AlignCenter)

                fg_hex = color_map.get(kind)
                if fg_hex:
                    brush = QBrush(QColor(fg_hex))
                    item.setForeground(0, brush)
                    item.setForeground(1, brush)
                if kind in ("product", "part"):
                    bold_font = QFont(self.nav_tree.font())
                    bold_font.setBold(True)
                    item.setFont(0, bold_font)
                    item.setFont(1, bold_font)
                if kind == "part":
                    bg_brush = QBrush(QColor(PALETTE["tree_highlight_bg"]))
                    item.setBackground(0, bg_brush)
                    item.setBackground(1, bg_brush)

                parent_iid = row["parent"]
                if parent_iid and parent_iid in self._nav_nodes:
                    self._nav_nodes[parent_iid].addChild(item)
                else:
                    self.nav_tree.addTopLevelItem(item)

                item.setExpanded(True)
                self._nav_nodes[row["iid"]] = item
                if kind == "part" and center_item is None:
                    center_item = item

            if center_item is not None:
                self.nav_tree.scrollToItem(center_item)
        finally:
            self.nav_tree.blockSignals(False)

        children = navigation.get("children") or []
        own_count = sum(not bool(c.get("reference")) for c in children)
        borrow_count = len(children) - own_count
        parent_count = len(navigation.get("own_parents") or [])
        self.nav_title_label.setText(
            "装配关系 · 上级 %d · 直接子项 %d（归属 %d / 借用 %d）"
            % (parent_count, len(children), own_count, borrow_count)
        )

    def _selected_nav_row(self) -> dict[str, Any] | None:
        item = self.nav_tree.currentItem()
        if item is None:
            selected = self.nav_tree.selectedItems()
            item = selected[0] if selected else None
        if item is None:
            return None
        row = item.data(0, Qt.ItemDataRole.UserRole)
        return row if isinstance(row, dict) else None

    def _on_navigation_select(self) -> None:
        row = self._selected_nav_row()
        if row is None:
            return
        kind = row.get("kind")
        data = row.get("data") or {}
        if kind == "folder":
            self._nav_request += 1
            self._lower_request += 1
            self._preview_request = self._lower_request
            self._set_lower_busy(False)
            self._update_doc_action_buttons()
            self._show_property_table(
                "目录属性 · " + str(data.get("path") or ""),
                [
                    ("类型", "ProductFolder"),
                    ("路径", data.get("path") or ""),
                ],
            )
            return
        if kind == "product":
            self._nav_request += 1
            self._lower_request += 1
            self._preview_request = self._lower_request
            self._set_lower_busy(False)
            self._update_doc_action_buttons()
            self._show_property_table(
                "产品属性 · %s %s"
                % (
                    data.get("product_identity") or "",
                    data.get("product_name") or "",
                ),
                [
                    ("产品代号", data.get("product_identity") or ""),
                    ("产品名称", data.get("product_name") or ""),
                    ("Product ID", data.get("product_id") or ""),
                    (
                        "ProductFolder",
                        " / ".join(data.get("folder_paths") or []),
                    ),
                ],
            )
            return

        part_id = 0
        identity = ""
        if kind == "part":
            part_id = int(data.get("object_id") or 0)
            identity = str(data.get("identity") or "").strip()
        elif kind == "parent":
            part_id = int(data.get("parent_id") or 0)
            identity = str(data.get("parent_identity") or "").strip()
        elif kind in ("child_own", "child_borrow"):
            part_id = int(data.get("child_id") or 0)
            identity = str(data.get("child_identity") or "").strip()
        if identity:
            self._activate_part_identity(part_id, identity)

    def _activate_part_identity(self, part_id: int, identity: str) -> None:
        identity = str(identity or "").strip()
        if not identity:
            return
        self._nav_request += 1
        self._lower_request += 1
        self._preview_request = self._lower_request
        self._current_document = None

        cached = self._lookup_cached_part(part_id, identity)
        if cached is not None:
            cached_nav, cached_docs = cached
            already_same = (
                self._navigation is not None
                and int(self._navigation["part"].get("object_id") or 0)
                == int(cached_nav["part"].get("object_id") or 0)
            )
            self._navigation = cached_nav
            if not already_same:
                self._documents = cached_docs
                self._fill_documents(cached_docs)
            self._set_lower_busy(False)
            self._show_part_properties(cached_nav)
            self._update_doc_action_buttons()
            self.status_label.setText(
                "已选择 %s %s：%d 个文档，%d 个直接子项。"
                % (
                    cached_nav["part"].get("identity") or identity,
                    cached_nav["part"].get("name") or "",
                    len(cached_docs),
                    len(cached_nav.get("children") or []),
                )
            )
            if not already_same:
                self._start_document_sizes_if_needed(cached_docs)
            return

        try:
            settings = self._settings()
        except QueryServiceError as exc:
            self._set_lower_busy(False)
            self._update_doc_action_buttons()
            self.status_label.setText(str(exc))
            self._show_placeholder(str(exc))
            return

        request_id = self._nav_request
        self._set_lower_busy(True)
        self._update_doc_action_buttons()
        self.status_label.setText("正在读取 %s 的零件属性与文档…" % identity)
        self._show_placeholder("正在读取所选零件属性与文档…")

        def _worker():
            service = self._connected_service(settings)
            nav = service.navigate(identity)
            docs = service.documents(nav["part"]["object_id"])
            return (nav, docs)

        run_in_daemon(
            _worker,
            on_result=lambda res, rid=request_id, ident=identity: self._on_nav_part_done(
                rid, ident, res[0], res[1]
            ),
            on_error=lambda exc, rid=request_id, ident=identity: self._on_nav_part_error(
                rid, ident, exc
            ),
            parent=self,
            name="caxa-qt-nav-part",
        )

    def _on_nav_part_done(
        self,
        request_id: int,
        identity: str,
        navigation: dict[str, Any],
        documents: list[dict[str, Any]],
    ) -> None:
        if self._closed or request_id != self._nav_request:
            return
        self._set_lower_busy(False)
        self._cache_part_result(navigation, documents)
        self._navigation = navigation
        self._documents = documents
        self._fill_documents(documents)
        self._show_part_properties(navigation)
        self._update_doc_action_buttons()
        self.status_label.setText(
            "已选择 %s %s：%d 个文档，%d 个直接子项。"
            % (
                navigation["part"].get("identity") or identity,
                navigation["part"].get("name") or "",
                len(documents),
                len(navigation.get("children") or []),
            )
        )
        self._start_document_sizes_if_needed(documents)

    def _on_nav_part_error(
        self, request_id: int, identity: str, exc: Exception
    ) -> None:
        if self._closed or request_id != self._nav_request:
            return
        self._set_lower_busy(False)
        self._show_placeholder("读取所选零件属性失败：%s" % exc)
        self.status_label.setText("读取所选零件失败：%s" % identity)

    def _on_navigation_double_click(
        self, item: QTreeWidgetItem, _column: int
    ) -> None:
        if self._query_busy:
            return
        row = item.data(0, Qt.ItemDataRole.UserRole)
        if not isinstance(row, dict):
            return
        identity = self._nav_row_part_identity(row)
        if identity and row.get("kind") in (
            "parent",
            "child_own",
            "child_borrow",
        ):
            self.identity_combo.setEditText(identity)
            self._start_search(identity, push_history=True)

    def _nav_row_part_identity(self, row: dict[str, Any]) -> str:
        kind = row.get("kind")
        data = row.get("data") or {}
        if kind == "part":
            return str(data.get("identity") or "").strip()
        if kind == "parent":
            return str(data.get("parent_identity") or "").strip()
        if kind in ("child_own", "child_borrow"):
            return str(data.get("child_identity") or "").strip()
        if kind == "product":
            return str(data.get("product_identity") or "").strip()
        return ""

    def _nav_row_part_name(self, row: dict[str, Any]) -> str:
        kind = row.get("kind")
        data = row.get("data") or {}
        if kind == "part":
            return str(data.get("name") or "").strip()
        if kind == "parent":
            return str(data.get("parent_name") or "").strip()
        if kind in ("child_own", "child_borrow"):
            return str(data.get("child_name") or "").strip()
        if kind == "product":
            return str(data.get("product_name") or "").strip()
        return ""

    def _show_nav_menu(self, pos) -> None:
        item = self.nav_tree.itemAt(pos)
        if item is not None:
            self.nav_tree.setCurrentItem(item)
        row = self._selected_nav_row()
        if not row:
            return
        kind = row.get("kind")
        is_part = kind in ("part", "parent", "child_own", "child_borrow")
        is_folder = kind == "folder"
        has_code = bool(self._nav_row_part_identity(row))

        self._nav_action_requery.setEnabled(
            (not self._query_busy) and is_part and kind != "part" and has_code
        )
        self._nav_action_locate_design.setEnabled(
            bool(has_code or kind in ("folder", "product"))
        )
        self._nav_action_export.setEnabled(is_part and has_code)
        self._nav_action_copy_code.setEnabled(has_code)
        self._nav_action_copy_label.setEnabled(has_code)
        self._nav_action_copy_folder.setEnabled(is_folder)

        self.nav_menu.exec(self.nav_tree.viewport().mapToGlobal(pos))

    def _requery_selected_nav_part(self) -> None:
        if self._query_busy:
            return
        row = self._selected_nav_row()
        if not row:
            return
        identity = self._nav_row_part_identity(row)
        if not identity:
            return
        self.identity_combo.setEditText(identity)
        self._start_search(identity, push_history=True)

    def _copy_nav_text(self, mode: str) -> None:
        row = self._selected_nav_row()
        if not row:
            return
        if mode == "folder":
            text = str((row.get("data") or {}).get("path") or "").strip()
        elif mode == "code":
            text = self._nav_row_part_identity(row)
        else:
            code = self._nav_row_part_identity(row)
            name = self._nav_row_part_name(row)
            text = " ".join(part for part in (code, name) if part)
        if not text:
            return
        self._copy_text_to_clipboard(text)
        self.status_label.setText("已复制：%s" % text)

    def _copy_text_to_clipboard(self, text: str) -> None:
        clipboard = QApplication.clipboard()
        if clipboard is not None:
            clipboard.setText(str(text))

    # ------------------------------------------------------------------
    # Documents Table & Background Size Fill
    # ------------------------------------------------------------------

    def _document_state_color(self, state_text: str) -> str:
        text = str(state_text or "").strip()
        if "发布" in text:
            return PALETTE["success"]
        if "设计" in text:
            return PALETTE["info_blue"]
        if any(token in text for token in ("审", "校", "签", "批")):
            return PALETTE["warning"]
        return ""

    def _fill_documents(self, documents: list[dict[str, Any]]) -> None:
        self._doc_generation += 1
        self._document_items.clear()
        grouped = query_logic.documents_by_category(documents)

        first_nonempty_tab: int | None = None
        for tab_idx, (category, label) in enumerate(query_logic.DOCUMENT_TABS):
            table = self._doc_tables[category]
            rows = grouped.get(category, [])

            table.blockSignals(True)
            table.setSortingEnabled(False)
            try:
                table.setRowCount(0)
                for index, document in enumerate(rows, 1):
                    row = table.rowCount()
                    table.insertRow(row)

                    size_val = int(document.get("file_size") or 0)
                    doc_name = str(
                        document.get("name") or document.get("file_name") or ""
                    )
                    state_str = str(document.get("file_state") or "")
                    type_str = str(document.get("file_type") or "")
                    redline_str = str(document.get("redline") or "")
                    date_str = str(document.get("creation_date") or "")
                    creator_str = str(document.get("creator") or "")

                    idx_item = _SortableTableItem(str(index), index)
                    idx_item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
                    idx_item.setData(Qt.ItemDataRole.UserRole, document)

                    name_item = _SortableTableItem(
                        doc_name, doc_name.casefold()
                    )
                    name_item.setToolTip(doc_name)

                    state_item = _SortableTableItem(
                        state_str, state_str.casefold()
                    )
                    state_item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)

                    type_item = _SortableTableItem(
                        type_str, type_str.casefold()
                    )
                    type_item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)

                    size_item = _SortableTableItem(
                        query_logic.format_file_size(size_val),
                        (1 if size_val <= 0 else 0, size_val),
                    )
                    size_item.setTextAlignment(
                        Qt.AlignmentFlag.AlignRight
                        | Qt.AlignmentFlag.AlignVCenter
                    )

                    redline_item = _SortableTableItem(
                        redline_str, redline_str.casefold()
                    )
                    date_item = _SortableTableItem(
                        date_str, date_str.casefold()
                    )
                    creator_item = _SortableTableItem(
                        creator_str, creator_str.casefold()
                    )

                    items = (
                        idx_item,
                        name_item,
                        state_item,
                        type_item,
                        size_item,
                        redline_item,
                        date_item,
                        creator_item,
                    )
                    is_borrowed = bool(document.get("reference"))
                    fg_hex = (
                        PALETTE["tree_borrow"]
                        if is_borrowed
                        else PALETTE["success"]
                    )
                    fg_brush = QBrush(QColor(fg_hex)) if fg_hex else None
                    relation_tip = (
                        "借用关系（Reference=True）"
                        if is_borrowed
                        else "归属关系（Reference=False）"
                    )
                    name_item.setToolTip(
                        (doc_name + "\n" if doc_name else "") + relation_tip
                    )
                    for col_idx, cell in enumerate(items):
                        if fg_brush is not None:
                            cell.setForeground(fg_brush)
                        table.setItem(row, col_idx, cell)

                    self._document_items[
                        (
                            int(document.get("class_id") or 0),
                            int(document.get("object_id") or 0),
                        )
                    ] = (category, table, idx_item)
            finally:
                table.setSortingEnabled(True)
                table.blockSignals(False)

            self.doc_tabs.setTabText(tab_idx, "%s (%d)" % (label, len(rows)))
            if rows and first_nonempty_tab is None:
                first_nonempty_tab = tab_idx

        if first_nonempty_tab is not None:
            self.doc_tabs.setCurrentIndex(first_nonempty_tab)

    def _select_document_in_table(self, document: dict[str, Any]) -> None:
        key = (
            int(document.get("class_id") or 0),
            int(document.get("object_id") or 0),
        )
        entry = self._document_items.get(key)
        if entry is None:
            return
        _category, table, idx_item = entry
        row = idx_item.row()
        if row < 0:
            return
        table.blockSignals(True)
        try:
            table.selectRow(row)
            table.scrollToItem(idx_item)
        finally:
            table.blockSignals(False)

    def _start_document_sizes_if_needed(
        self, documents: list[dict[str, Any]]
    ) -> None:
        if not any(not doc.get("file_size") for doc in documents):
            return
        try:
            settings = self._settings()
        except QueryServiceError:
            return
        doc_gen = self._doc_generation
        snapshot = list(documents)

        def _worker(progress_cb):
            service = self._connected_service(settings)
            for doc in snapshot:
                if self._closed or doc_gen != self._doc_generation:
                    return
                if doc.get("file_size"):
                    continue
                try:
                    path = service.download_version(doc)
                    size = os.path.getsize(path)
                except Exception:
                    continue
                progress_cb(
                    (
                        doc_gen,
                        int(doc.get("class_id") or 0),
                        int(doc.get("object_id") or 0),
                        int(size),
                    )
                )

        run_in_daemon(
            _worker,
            on_progress=self._apply_document_size,
            pass_progress=True,
            parent=self,
            name="caxa-qt-doc-sizes",
        )

    def _apply_document_size(self, payload: Any) -> None:
        if self._closed or not isinstance(payload, tuple) or len(payload) != 4:
            return
        doc_generation, class_id, object_id, size = payload
        if doc_generation != self._doc_generation:
            return
        entry = self._document_items.get((class_id, object_id))
        if entry is None:
            return
        _category, table, idx_item = entry
        row = idx_item.row()
        if row < 0:
            return
        document = idx_item.data(Qt.ItemDataRole.UserRole)
        if isinstance(document, dict):
            document["file_size"] = int(size)
        size_item = table.item(row, 4)
        if size_item is not None:
            size_item.setText(query_logic.format_file_size(size))
            if isinstance(size_item, _SortableTableItem):
                size_item.set_sort_key((1 if size <= 0 else 0, int(size)))

    def _active_document_table(self) -> tuple[str, QTableWidget] | None:
        widget = self.doc_tabs.currentWidget()
        for category, table in self._doc_tables.items():
            if table is widget:
                return category, table
        return None

    def _document_from_table(
        self, table: QTableWidget | None = None, row: int | None = None
    ) -> dict[str, Any] | None:
        if table is None:
            active = self._active_document_table()
            if active is None:
                return None
            table = active[1]
        if row is None:
            row = table.currentRow()
        if row is None or row < 0:
            return None
        item = table.item(row, 0)
        if item is None:
            return None
        doc = item.data(Qt.ItemDataRole.UserRole)
        return doc if isinstance(doc, dict) else None

    def _on_document_selected(
        self, _category: str, table: QTableWidget
    ) -> None:
        doc = self._document_from_table(table)
        if doc is None:
            return
        if (
            doc is self._current_document
            and self._active_lower_mode == "preview"
        ):
            return
        self._preview_document(doc)

    def _on_document_clicked(
        self, _category: str, table: QTableWidget, item: QTableWidgetItem
    ) -> None:
        doc = self._document_from_table(table, item.row())
        if doc is None:
            return
        if (
            doc is self._current_document
            and self._active_lower_mode != "preview"
        ):
            self._preview_document(doc)

    def _on_document_double_click(
        self, _category: str, table: QTableWidget, row: int
    ) -> None:
        doc = self._document_from_table(table, row)
        if doc is None:
            return
        self._current_document = doc
        self._update_doc_action_buttons()
        self._view_document(doc)

    def _selected_documents_from_table(
        self, table: QTableWidget
    ) -> list[dict[str, Any]]:
        selection = table.selectionModel()
        rows = (
            sorted(index.row() for index in selection.selectedRows())
            if selection is not None
            else []
        )
        documents = []
        for row in rows:
            document = self._document_from_table(table, row)
            if document is not None:
                documents.append(document)
        return documents

    def _show_document_menu(
        self,
        category: str,
        table: QTableWidget,
        pos,
        *,
        execute: bool = True,
    ) -> None:
        item = table.itemAt(pos)
        doc = self._document_from_table(table) if item is None else None
        if item is not None:
            selected_rows = {
                index.row()
                for index in table.selectionModel().selectedRows()
            }
            if item.row() not in selected_rows:
                table.clearSelection()
                table.selectRow(item.row())
            doc = self._document_from_table(table, item.row())

        selected_docs = self._selected_documents_from_table(table)
        self._borrow_menu_documents = [
            dict(document) for document in selected_docs
        ]
        if doc is not None:
            self._current_document = doc
            self._update_doc_action_buttons()

        has_doc = doc is not None
        process_selection = bool(selected_docs) and all(
            query_logic.is_process_document(document)
            for document in selected_docs
        )
        can_paste = (
            category == "process"
            and self._borrowed_document_clipboard is not None
        )
        self._paste_borrow_menu_available = can_paste
        for action in (
            self._doc_view_action,
            self._doc_versions_action,
            self._doc_workflows_action,
            self._doc_copy_action,
        ):
            action.setVisible(has_doc)
        self._borrow_action.setVisible(
            category == "process"
            and process_selection
            and not self._borrow_write_busy
        )
        self._borrow_action.setText(
            "借用（%d）" % len(selected_docs)
            if len(selected_docs) > 1
            else "借用"
        )
        self._paste_borrow_action.setVisible(can_paste)
        pending_count = len(
            (self._borrowed_document_clipboard or {}).get("documents") or []
        )
        self._paste_borrow_action.setText(
            "粘贴（%d）" % pending_count
            if pending_count > 1
            else "粘贴"
        )
        can_upgrade_doc = (
            len(selected_docs) == 1
            and self._upload_page is not None
            and self._can_upgrade_document(doc)
        )
        if self._doc_upgrade_action is not None:
            self._doc_upgrade_action.setVisible(can_upgrade_doc)
            self._doc_upgrade_action.setEnabled(
                can_upgrade_doc
                and (not self._upload_page.is_busy())
                and (not self._single_upgrade_busy)
            )
        if not any(
            action.isVisible() for action in self.document_menu.actions()
        ):
            return
        if execute:
            self.document_menu.exec(table.viewport().mapToGlobal(pos))

    def _can_upgrade_document(self, doc: dict | None) -> bool:
        part = (self._navigation or {}).get("part") or {}
        return bool(
            doc
            and int(doc.get("object_id") or 0) > 0
            and int(doc.get("class_id") or 0) in (1002, 1003)
            and int(part.get("object_id") or 0) > 0
            and drawing_bundle.is_valid_code(part.get("identity"))
        )

    def _document_action(self, action: str) -> None:
        if action == "borrow":
            self._borrow_selected_documents()
            return
        if action == "paste_borrow":
            self._paste_borrowed_documents()
            return
        doc = self._current_document or self._document_from_table()
        if doc is None:
            QMessageBox.warning(self, "图纸查询", "请先选择一条文档。")
            return
        if action == "upgrade":
            if not self._can_upgrade_document(doc):
                return
            nav = self._navigation or {}
            part = nav.get("part") or {}
            part_code = drawing_bundle.normalize_code(part.get("identity"))
            is_process = query_logic.is_process_document(doc)
            if is_process:
                doc_code = drawing_bundle.normalize_code(
                    doc.get("draw_no") or doc.get("name")
                )
                inferred_kind, inferred_machine = drawing_bundle.infer_kind(doc_code)
                target_code = doc_code if drawing_bundle.is_valid_code(doc_code) else part_code
                target_kind = "process_doc"
                target_machine = part_code or inferred_machine or ""
            else:
                target_code = part_code
                target_kind, target_machine = drawing_bundle.infer_kind(part_code)
            products = nav.get("products") or []
            p0 = products[0] if products else {}
            paths = p0.get("folder_paths") or []
            doc_filename = str(
                doc.get("file_name") or doc.get("name") or ""
            ).strip()
            self._upgrade_selected_drawing(
                target_code=target_code,
                target_name=str(part.get("name") or "").strip(),
                target_kind=target_kind,
                target_machine=target_machine or "",
                target_filename=(
                    doc_filename
                    if doc_filename.lower().endswith(".pdf")
                    else ""
                ),
                series_product_name=str(p0.get("product_name") or "").strip(),
                series_product_folder=str(paths[0] if paths else "").strip(),
                current_document=doc,
                target_part_id=int(part.get("object_id") or 0) or None,
            )
            return
        self._current_document = doc
        self._update_doc_action_buttons()
        if action == "view":
            self._view_document(doc)
        elif action == "versions":
            self._show_versions(doc)
        elif action == "workflows":
            self._show_workflows(doc)

    def _borrow_selected_documents(self) -> None:
        documents = [
            dict(document) for document in self._borrow_menu_documents
        ]
        if not documents:
            QMessageBox.warning(self, "借用", "请先选择工艺文档。")
            return
        if any(
            not query_logic.is_process_document(document)
            for document in documents
        ):
            QMessageBox.warning(
                self, "借用", "只能选择“工艺文档”页签中的文档。"
            )
            return
        navigation = self._navigation
        if navigation is None:
            QMessageBox.warning(self, "借用", "请先查询来源整机。")
            return
        source_part = dict(navigation.get("part") or {})
        if int(source_part.get("object_id") or 0) <= 0:
            QMessageBox.warning(
                self, "借用", "来源零件信息不完整。"
            )
            return
        self._borrowed_document_clipboard = {
            "source_part": source_part,
            "documents": documents,
        }
        self.status_label.setText(
            "已选择 %d 个工艺文档。请切换到目标整机的“工艺文档”页签，"
            "右键选择“粘贴”。" % len(documents)
        )

    def _paste_borrowed_documents(self) -> None:
        if self._borrow_write_busy:
            return
        clipboard = self._borrowed_document_clipboard
        if not clipboard:
            QMessageBox.warning(
                self, "粘贴", "请先在来源整机的工艺文档中右键“借用”。"
            )
            return
        documents = [
            dict(document) for document in clipboard.get("documents") or []
        ]
        source_part = dict(clipboard.get("source_part") or {})
        source_part_id = int(source_part.get("object_id") or 0)
        if not documents or source_part_id <= 0:
            QMessageBox.warning(
                self, "粘贴", "借用剪贴板内容不完整，请重新选择文档。"
            )
            return
        navigation = self._navigation
        target_part = (
            dict(navigation.get("part") or {})
            if navigation is not None
            else {}
        )
        target_id = int(target_part.get("object_id") or 0)
        target_identity = str(target_part.get("identity") or "")
        if (
            target_id <= 0
            or not query_logic.is_process_borrow_target_part(target_part)
        ):
            QMessageBox.warning(
                self,
                "粘贴",
                "当前必须定位到 02 半成品或 03 整机零件。",
            )
            return

        answer = QMessageBox.question(
            self,
            "粘贴",
            "将 %d 个工艺文档借用到\n%s %s？\n\n"
            "只新增借用关系，不复制、移动或重新上传文件。"
            % (
                len(documents),
                target_identity,
                target_part.get("name") or "",
            ),
            QMessageBox.StandardButton.Yes
            | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        try:
            settings = self._settings()
            service = self._connected_service(settings)
        except QueryServiceError as exc:
            QMessageBox.warning(self, "粘贴", str(exc))
            return

        self._borrow_write_busy = True
        self._set_lower_busy(True)
        self.status_label.setText(
            "正在粘贴 %d 个工艺文档…" % len(documents)
        )

        def _worker():
            succeeded = []
            failures = []
            uncertain = False
            for document in documents:
                try:
                    result = service.borrow_process_document(
                        source_part_id,
                        document,
                        target_id,
                    )
                    succeeded.append(
                        {
                            "document": document,
                            "already_present": bool(
                                result.get("already_present")
                            ),
                        }
                    )
                except Exception as exc:
                    failures.append(
                        {
                            "document": document,
                            "error": str(exc),
                            "uncertain": bool(
                                getattr(exc, "uncertain", False)
                            ),
                        }
                    )
                    if getattr(exc, "uncertain", False):
                        uncertain = True
                        break
            refreshed = None
            try:
                refreshed = service.documents(target_id)
            except Exception:
                refreshed = None
            return {
                "succeeded": succeeded,
                "failures": failures,
                "uncertain": uncertain,
                "documents": refreshed,
                "target_id": target_id,
                "target_identity": target_identity,
            }

        run_in_daemon(
            _worker,
            on_result=self._on_paste_borrow_done,
            on_error=self._on_paste_borrow_error,
            parent=self,
            name="caxa-paste-borrow-process-documents",
        )

    def _on_paste_borrow_done(self, result: dict[str, Any]) -> None:
        if self._closed:
            return
        self._borrow_write_busy = False
        self._set_lower_busy(False)
        self._borrowed_document_clipboard = None
        self._borrow_menu_documents = []

        documents = result.get("documents")
        navigation = self._navigation
        current_target_id = (
            int((navigation or {}).get("part", {}).get("object_id") or 0)
        )
        if (
            isinstance(documents, list)
            and current_target_id == int(result.get("target_id") or 0)
        ):
            self._documents = [
                dict(document)
                for document in documents
                if isinstance(document, dict)
            ]
            self._current_document = None
            self._fill_documents(self._documents)
            self._start_document_sizes_if_needed(self._documents)
        process_table = self._doc_tables.get("process")
        if process_table is not None:
            self.doc_tabs.setCurrentWidget(process_table)

        succeeded = list(result.get("succeeded") or [])
        failures = list(result.get("failures") or [])
        total = len(succeeded) + len(failures)
        message = "粘贴完成：成功 %d 项，失败 %d 项。" % (
            len(succeeded),
            len(failures),
        )
        if failures:
            names = "\n".join(
                "· %s：%s"
                % (
                    (row.get("document") or {}).get("name") or "",
                    row.get("error") or "未知错误",
                )
                for row in failures[:8]
            )
            message += "\n\n" + names
            if len(failures) > 8:
                message += "\n…另有 %d 项失败。" % (len(failures) - 8)
        if result.get("uncertain"):
            message += (
                "\n\n存在结果不明确的写入。请重新查询目标整机工艺文档核实，"
                "不要直接重复粘贴。"
            )
        if total == 0:
            message = "未写入任何工艺文档。"
        self.status_label.setText(message.splitlines()[0])
        if failures or result.get("uncertain"):
            QMessageBox.warning(self, "粘贴", message)
        else:
            QMessageBox.information(self, "粘贴", message)
        if succeeded:
            self.sync_after_caxa_write(
                {
                    "codes": [str(result.get("target_identity") or "")],
                    "reason": "paste_borrow_process",
                }
            )

    def _on_paste_borrow_error(self, exc: Exception) -> None:
        if self._closed:
            return
        self._borrow_write_busy = False
        self._set_lower_busy(False)
        self.status_label.setText("粘贴失败：%s" % exc)
        QMessageBox.warning(self, "粘贴失败", str(exc))

    def _preview_current_document(self) -> None:
        doc = self._current_document or self._document_from_table()
        if doc is None:
            QMessageBox.warning(self, "图纸查询", "请先选择一条文档。")
            return
        self._preview_document(doc)

    def _copy_selected_document(self) -> None:
        doc = self._document_from_table() or self._current_document
        if doc is None:
            return
        self.status_label.setText(
            "正在准备图纸文件：%s…"
            % (doc.get("name") or doc.get("file_name") or "")
        )
        self._copy_document_version(doc, version_object_id=None)

    def _copy_document_version(
        self, document: dict[str, Any], *, version_object_id: int | None
    ) -> None:
        try:
            settings = self._settings()
        except QueryServiceError as exc:
            self._on_copy_file_error(exc)
            return

        def _worker():
            path = self._connected_service(settings).download_version(
                document, version_object_id=version_object_id
            )
            clipboard_files.set_file_clipboard([path])
            return path

        run_in_daemon(
            _worker,
            on_result=lambda path, doc=document: self._on_copy_file_ready(
                doc, path
            ),
            on_error=self._on_copy_file_error,
            parent=self,
            name="caxa-qt-copy-file",
        )

    def _on_copy_file_ready(self, document: dict[str, Any], path: str) -> None:
        if self._closed:
            return
        self._current_document = document
        self.status_label.setText(
            "已复制图纸文件：%s（可在资源管理器或邮件中粘贴）"
            % os.path.basename(path)
        )

    def _on_copy_file_error(self, exc: Exception) -> None:
        if self._closed:
            return
        self.status_label.setText("复制图纸文件失败")
        QMessageBox.critical(self, "复制图纸失败", str(exc))

    def _view_document(
        self, document: dict[str, Any], *, version_object_id: int | None = None
    ) -> None:
        try:
            settings = self._settings()
        except QueryServiceError as exc:
            QMessageBox.critical(self, "查看文件失败", str(exc))
            return
        self.status_label.setText(
            "正在下载供外部查看：%s…" % (document.get("name") or "")
        )

        def _worker():
            return self._connected_service(settings).download_version(
                document, version_object_id=version_object_id
            )

        run_in_daemon(
            _worker,
            on_result=lambda path, doc=document: self._on_view_ready(doc, path),
            on_error=lambda exc: (
                QMessageBox.critical(self, "查看文件失败", str(exc))
                if not self._closed
                else None
            ),
            parent=self,
            name="caxa-qt-view-file",
        )

    def _on_view_ready(self, document: dict[str, Any], path: str) -> None:
        if self._closed:
            return
        try:
            os.startfile(path)
        except Exception as exc:
            QMessageBox.critical(
                self,
                "无法打开文件",
                "Windows 文件关联打开失败：%s\n\n文件：%s" % (exc, path),
            )
        else:
            self.status_label.setText(
                "已交给 Windows 文件关联打开：%s"
                % (document.get("name") or path)
            )

    # ------------------------------------------------------------------
    # Lower Pane: Placeholder, Properties, Versions, Workflows, PDF Preview
    # ------------------------------------------------------------------

    def _set_active_lower_mode(self, mode: str) -> None:
        self._active_lower_mode = mode
        for key, btn in self._lower_mode_buttons.items():
            target = "true" if key == mode else "false"
            if btn.property("active") != target:
                btn.setProperty("active", target)
                _repolish(btn)

    def _show_placeholder(self, message: str) -> None:
        self.placeholder_label.setText(message)
        self.lower_stack.setCurrentWidget(self.placeholder_label)

    def _show_selected_part_properties_action(self) -> None:
        if self._navigation is None:
            return
        self._lower_request += 1
        self._preview_request = self._lower_request
        self._set_lower_busy(False)
        self._show_part_properties(self._navigation)

    def _show_part_properties(self, navigation: dict[str, Any]) -> None:
        part = navigation["part"]
        products = navigation.get("products") or []
        product_text = " / ".join(
            " ".join(
                value
                for value in (
                    str(product.get("product_identity") or "").strip(),
                    str(product.get("product_name") or "").strip(),
                )
                if value
            )
            for product in products
        )
        folder_text = " / ".join(
            sorted(
                {
                    str(path).strip()
                    for product in products
                    for path in product.get("folder_paths") or []
                    if str(path).strip()
                }
            )
        )
        parent_text = " / ".join(
            " ".join(
                value
                for value in (
                    str(parent.get("parent_identity") or "").strip(),
                    str(parent.get("parent_name") or "").strip(),
                )
                if value
            )
            for parent in navigation.get("own_parents") or []
        )
        children = navigation.get("children") or []
        own_children = sum(not bool(child.get("reference")) for child in children)
        borrow_children = len(children) - own_children
        rows = [
            ("图号", part.get("identity") or ""),
            ("名称", part.get("name") or ""),
            ("对象类型", "Part"),
            ("Object ID", part.get("object_id") or ""),
            ("物料编码", part.get("MaterialNo") or ""),
            ("所属产品", product_text),
            ("ProductFolder", folder_text),
            ("真实归属上级", parent_text),
            (
                "直接子项",
                "共 %d 项（归属 %d，借用 %d）"
                % (len(children), own_children, borrow_children),
            ),
            ("描述", part.get("description") or ""),
            ("创建人", part.get("creator") or ""),
            ("创建时间", part.get("creationdate") or ""),
            ("最后修改人", part.get("lastmodifier") or ""),
            ("最后修改时间", part.get("lastmodifydate") or ""),
        ]
        self._set_active_lower_mode("props")
        self._show_property_table(
            "所选零件属性 · %s %s"
            % (part.get("identity") or "", part.get("name") or ""),
            rows,
        )

    def _show_property_table(
        self, title: str, rows: list[tuple[str, Any]]
    ) -> None:
        self.lower_title_label.setText(title)
        table = self.props_table
        table.setSortingEnabled(False)
        table.setRowCount(0)
        for name, value in rows:
            row = table.rowCount()
            table.insertRow(row)
            val_text = str(value) if value not in (None, "") else "-"
            name_item = QTableWidgetItem("")
            name_item.setData(Qt.ItemDataRole.UserRole, str(name))
            val_item = QTableWidgetItem("")
            val_item.setData(Qt.ItemDataRole.UserRole, val_text)
            table.setItem(row, 0, name_item)
            table.setItem(row, 1, val_item)
            for column, text in ((0, str(name)), (1, val_text)):
                editor = QLineEdit(text, table)
                editor.setReadOnly(True)
                editor.setFrame(False)
                editor.setCursorPosition(0)
                editor.setToolTip(text)
                editor.setContextMenuPolicy(
                    Qt.ContextMenuPolicy.CustomContextMenu
                )
                editor.customContextMenuRequested.connect(
                    lambda pos, target=editor, target_row=row: (
                        self._show_prop_editor_menu(
                            target, target_row, pos
                        )
                    )
                )
                editor.setStyleSheet(
                    "QLineEdit { border: 0; background: transparent; "
                    f"color: {PALETTE['text_primary']}; "
                    f"padding: 0 4px; selection-background-color: {PALETTE['inline_sel_bg']}; "
                    f"selection-color: {PALETTE['inline_sel_fg']}; }}"
                )
                copy_sc = QShortcut(
                    QKeySequence.StandardKey.Copy,
                    editor,
                    context=Qt.ShortcutContext.WidgetShortcut,
                )
                copy_sc.activated.connect(editor.copy)
                table.setCellWidget(row, column, editor)
        self.lower_stack.setCurrentWidget(table)

    def _show_prop_editor_menu(
        self, editor: QLineEdit, row: int, pos
    ) -> None:
        menu = QMenu(editor)
        selected = editor.selectedText()
        copy_selected = menu.addAction(
            "复制选中文字"
            if selected
            else "复制当前文字"
        )
        copy_value = menu.addAction("复制属性值")
        copy_pair = menu.addAction("复制属性与值")
        select_all = menu.addAction("全选")
        chosen = menu.exec(editor.mapToGlobal(pos))
        if chosen is copy_selected:
            self._copy_text_to_clipboard(selected or editor.text())
        elif chosen is copy_value:
            self.props_table.setCurrentCell(row, 1)
            self._copy_prop_row("value")
        elif chosen is copy_pair:
            self.props_table.setCurrentCell(row, 1)
            self._copy_prop_row("pair")
        elif chosen is select_all:
            editor.selectAll()

    def _show_props_menu(self, pos) -> None:
        item = self.props_table.itemAt(pos)
        if item is not None:
            self.props_table.selectRow(item.row())
        if self.props_table.currentRow() >= 0:
            self._props_menu.exec(self.props_table.viewport().mapToGlobal(pos))

    def _copy_prop_row(self, mode: str) -> None:
        row = self.props_table.currentRow()
        if row < 0:
            selected = self.props_table.selectedIndexes()
            if selected:
                row = selected[0].row()
        if row < 0:
            return
        k_item = self.props_table.item(row, 0)
        v_item = self.props_table.item(row, 1)
        if k_item is None or v_item is None:
            return
        value_text = str(
            v_item.data(Qt.ItemDataRole.UserRole) or ""
        )
        name_text = str(
            k_item.data(Qt.ItemDataRole.UserRole) or ""
        )
        text = (
            value_text
            if mode == "value"
            else "%s: %s" % (name_text, value_text)
        )
        self._copy_text_to_clipboard(text)
        self.status_label.setText("已复制：%s" % text)

    # --- PDF Preview ---

    def _preview_title_for_page(
        self,
        document: dict[str, Any],
        label_suffix: str,
        page_index: int,
        page_count: int,
    ) -> str:
        base_name = (document.get("name") or "") + (label_suffix or "")
        if page_count > 1:
            return "预览（第 %d/%d 页）· %s" % (
                page_index + 1,
                page_count,
                base_name,
            )
        return "预览（PDF 第一页）· " + base_name

    def _preview_document(
        self,
        document: dict[str, Any],
        *,
        version_object_id: int | None = None,
        label_suffix: str = "",
        page_index: int = 0,
        existing_pdf_path: str | None = None,
        preserve_view: bool = False,
    ) -> None:
        self._current_document = document
        self._update_doc_action_buttons()
        self._set_active_lower_mode("preview")

        self._lower_request += 1
        self._preview_request = self._lower_request
        request_id = self._lower_request
        target_page = max(0, int(page_index))
        doc_title = (document.get("name") or "") + label_suffix

        if not query_logic.is_pdf_document(document):
            self._set_lower_busy(False)
            self.lower_title_label.setText("预览 · " + doc_title)
            self._show_placeholder(
                "当前文件不是 PDF（%s），无法嵌入预览。\n"
                "请双击文档或右键选择“查看”，由 Windows 文件关联打开。"
                % (document.get("file_type") or "未知类型")
            )
            return

        self._set_lower_busy(True)
        self.lower_title_label.setText("预览 · " + doc_title)
        if existing_pdf_path and os.path.isfile(existing_pdf_path):
            self.status_label.setText(
                "正在渲染 PDF 第 %d/%d 页…"
                % (target_page + 1, self.preview_widget.page_count)
            )
        else:
            self._show_placeholder("正在下载 PDF 并渲染预览…")

        try:
            settings = self._settings()
        except QueryServiceError as exc:
            self._set_lower_busy(False)
            self._show_placeholder(str(exc))
            return

        def _worker():
            service = self._service_instance()
            if existing_pdf_path and os.path.isfile(existing_pdf_path):
                pdf_path = existing_pdf_path
            else:
                service.connect(settings)
                pdf_path = service.download_version(
                    document, version_object_id=version_object_id
                )
            preview_path, actual_index, total_pages = service.render_pdf_page(
                pdf_path, page_index=target_page
            )
            return (pdf_path, preview_path, actual_index, total_pages)

        run_in_daemon(
            _worker,
            on_result=lambda res, rid=request_id, doc=document, suf=label_suffix, pv=preserve_view: self._on_preview_done(
                rid, doc, res[0], res[1], suf, res[2], res[3], pv
            ),
            on_error=lambda exc, rid=request_id, doc=document: self._on_preview_error(
                rid, doc, exc
            ),
            parent=self,
            name="caxa-qt-preview",
        )

    def _on_preview_page_requested(self, target_index: int) -> None:
        doc = self.preview_widget.document_obj or self._current_document
        if doc is None:
            return
        cached_pdf = self.preview_widget.pdf_path or None
        suffix = self.preview_widget.label_suffix
        self._preview_document(
            doc,
            label_suffix=suffix,
            page_index=target_index,
            existing_pdf_path=cached_pdf,
            preserve_view=True,
        )

    def _on_preview_done(
        self,
        request_id: int,
        document: dict[str, Any],
        pdf_path: str,
        preview_path: str,
        label_suffix: str,
        page_index: int,
        page_count: int,
        preserve_view: bool,
    ) -> None:
        if self._closed or request_id != self._lower_request:
            return
        self._set_lower_busy(False)
        self._set_active_lower_mode("preview")
        loaded = self.preview_widget.set_preview(
            preview_path,
            document=document,
            label_suffix=label_suffix,
            pdf_path=pdf_path,
            page_index=page_index,
            page_count=page_count,
            preserve_view=preserve_view,
        )
        if not loaded:
            self._show_placeholder("PDF 预览图片载入失败：%s" % preview_path)
            return
        self.lower_stack.setCurrentWidget(self.preview_widget)
        self.lower_title_label.setText(
            self._preview_title_for_page(
                document, label_suffix, page_index, page_count
            )
        )
        self.status_label.setText(
            "PDF 第 %d/%d 页预览已载入。" % (page_index + 1, page_count)
        )

    def _on_preview_error(
        self, request_id: int, document: dict[str, Any], exc: Exception
    ) -> None:
        if self._closed or request_id != self._lower_request:
            return
        self._set_lower_busy(False)
        self._show_placeholder("PDF 预览失败：%s\n可右键选择“查看”。" % exc)
        self.status_label.setText("预览失败：%s" % (document.get("name") or ""))

    # --- Versions Table ---

    def _show_versions(self, document: dict[str, Any]) -> None:
        if self._navigation is None:
            return
        part_id = int(self._navigation["part"]["object_id"])
        self._set_active_lower_mode("versions")
        self._lower_request += 1
        self._preview_request = self._lower_request
        request_id = self._lower_request

        self._set_lower_busy(True)
        self.lower_title_label.setText("工作版本 · " + (document.get("name") or ""))
        self._show_placeholder("正在读取版本历史并下载各版本文件…")

        try:
            settings = self._settings()
        except QueryServiceError as exc:
            self._on_versions_error(request_id, exc)
            return

        def _worker():
            return self._connected_service(settings).work_versions(
                part_id, document
            )

        run_in_daemon(
            _worker,
            on_result=lambda res, rid=request_id, doc=document: self._on_versions_done(
                rid, doc, res[0], res[1]
            ),
            on_error=lambda exc, rid=request_id: self._on_versions_error(
                rid, exc
            ),
            parent=self,
            name="caxa-qt-versions",
        )

    def _on_versions_done(
        self,
        request_id: int,
        document: dict[str, Any],
        versions: list[dict[str, Any]],
        errors: list[str],
    ) -> None:
        if self._closed or request_id != self._lower_request:
            return
        self._set_lower_busy(False)
        self._set_active_lower_mode("versions")
        self._versions_document = document

        table = self.versions_table
        table.setSortingEnabled(False)
        table.setRowCount(0)
        for index, vrow in enumerate(versions, 1):
            row = table.rowCount()
            table.insertRow(row)

            size_val = int(vrow.get("file_size") or 0)
            itr = str(vrow.get("iterator_no") or "")
            creator = str(vrow.get("creator") or "")
            cdate = str(vrow.get("creation_date") or "")
            desc = str(vrow.get("description") or "")
            baseline = str(vrow.get("baseline") or "")

            idx_item = _SortableTableItem(str(index), index)
            idx_item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
            idx_item.setData(Qt.ItemDataRole.UserRole, vrow)

            itr_item = _SortableTableItem(itr, itr.casefold())
            itr_item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)

            creator_item = _SortableTableItem(creator, creator.casefold())
            date_item = _SortableTableItem(cdate, cdate.casefold())
            desc_item = _SortableTableItem(desc, desc.casefold())

            size_item = _SortableTableItem(
                query_logic.format_file_size(size_val),
                (1 if size_val <= 0 else 0, size_val),
            )
            size_item.setTextAlignment(
                Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter
            )

            base_item = _SortableTableItem(baseline, baseline.casefold())
            base_item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)

            for col_idx, cell in enumerate(
                (
                    idx_item,
                    itr_item,
                    creator_item,
                    date_item,
                    desc_item,
                    size_item,
                    base_item,
                )
            ):
                table.setItem(row, col_idx, cell)

        table.setSortingEnabled(True)
        self.lower_stack.setCurrentWidget(table)
        self.lower_title_label.setText(
            "工作版本 · " + (document.get("name") or "")
        )
        status = "工作版本读取完成：%d 个版本。" % len(versions)
        if errors:
            status += " 有 %d 个版本文件未能下载，大小留空。" % len(errors)
        self.status_label.setText(status)

    def _on_versions_error(self, request_id: int, exc: Exception) -> None:
        if self._closed or request_id != self._lower_request:
            return
        self._set_lower_busy(False)
        self._show_placeholder("读取工作版本失败：%s" % exc)
        self.status_label.setText("工作版本读取失败")

    def _selected_version_row(self, row: int | None = None) -> dict[str, Any] | None:
        if row is None:
            row = self.versions_table.currentRow()
        if row is None or row < 0:
            return None
        item = self.versions_table.item(row, 0)
        if item is None:
            return None
        data = item.data(Qt.ItemDataRole.UserRole)
        return data if isinstance(data, dict) else None

    def _open_version_row(self, row: int) -> None:
        vrow = self._selected_version_row(row)
        doc = self._versions_document
        if not vrow or doc is None:
            return
        vid = int(vrow.get("object_id") or 0) or None
        self._view_document(doc, version_object_id=vid)

    def _open_selected_version(self) -> None:
        self._open_version_row(self.versions_table.currentRow())

    def _copy_selected_version(self) -> None:
        vrow = self._selected_version_row()
        doc = self._versions_document
        if not vrow or doc is None:
            return
        vid = int(vrow.get("object_id") or 0) or None
        self.status_label.setText(
            "正在准备版本文件 %s…" % (vrow.get("iterator_no") or "")
        )
        self._copy_document_version(doc, version_object_id=vid)

    def _preview_selected_version(self) -> None:
        vrow = self._selected_version_row()
        doc = self._versions_document
        if not vrow or doc is None:
            return
        vid = int(vrow.get("object_id") or 0) or None
        itr = vrow.get("iterator_no") or ""
        suffix = (" [%s]" % itr) if itr else ""
        self._preview_document(doc, version_object_id=vid, label_suffix=suffix)

    def _show_versions_menu(self, pos) -> None:
        item = self.versions_table.itemAt(pos)
        if item is None:
            return
        self.versions_table.selectRow(item.row())
        doc = self._versions_document
        is_pdf = doc is not None and query_logic.is_pdf_document(doc)
        self._ver_action_preview.setVisible(is_pdf)
        self._versions_menu.exec(self.versions_table.viewport().mapToGlobal(pos))

    # --- Workflows Table ---

    def _show_workflows(self, document: dict[str, Any]) -> None:
        self._set_active_lower_mode("workflows")
        self._lower_request += 1
        self._preview_request = self._lower_request
        request_id = self._lower_request

        self._set_lower_busy(True)
        self.lower_title_label.setText("流程 · " + (document.get("name") or ""))
        self._show_placeholder("正在反查 DocumentOfWFInstance…")

        try:
            settings = self._settings()
        except QueryServiceError as exc:
            self._on_workflows_error(request_id, exc)
            return

        def _worker():
            return self._connected_service(settings).workflows(document)

        run_in_daemon(
            _worker,
            on_result=lambda wfs, rid=request_id, doc=document: self._on_workflows_done(
                rid, doc, wfs
            ),
            on_error=lambda exc, rid=request_id: self._on_workflows_error(
                rid, exc
            ),
            parent=self,
            name="caxa-qt-workflows",
        )

    def _on_workflows_done(
        self,
        request_id: int,
        document: dict[str, Any],
        workflows: list[dict[str, Any]],
    ) -> None:
        if self._closed or request_id != self._lower_request:
            return
        self._set_lower_busy(False)
        self._set_active_lower_mode("workflows")

        table = self.workflows_table
        table.setSortingEnabled(False)
        table.setRowCount(0)
        for index, wrow in enumerate(workflows, 1):
            row = table.rowCount()
            table.insertRow(row)

            name = str(
                wrow.get("name") or wrow.get("process_instance_id") or ""
            )
            desc = str(wrow.get("description") or "")
            state_label = str(wrow.get("state") or "")
            creator = str(wrow.get("creator") or "")
            cdate = str(wrow.get("creation_date") or "")
            tpl = str(wrow.get("template") or "")

            idx_item = _SortableTableItem(str(index), index)
            idx_item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)

            name_item = _SortableTableItem(name, name.casefold())
            desc_item = _SortableTableItem(desc, desc.casefold())

            state_item = _SortableTableItem(
                state_label, state_label.casefold()
            )
            state_item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)

            creator_item = _SortableTableItem(creator, creator.casefold())
            date_item = _SortableTableItem(cdate, cdate.casefold())

            tpl_item = _SortableTableItem(tpl, tpl.casefold())
            tpl_item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)

            fg_hex = ""
            if "运行" in state_label:
                fg_hex = PALETTE["warning"]
            elif "完成" in state_label:
                fg_hex = PALETTE["success"]
            fg_brush = QBrush(QColor(fg_hex)) if fg_hex else None

            for col_idx, cell in enumerate(
                (
                    idx_item,
                    name_item,
                    desc_item,
                    state_item,
                    creator_item,
                    date_item,
                    tpl_item,
                )
            ):
                if fg_brush is not None:
                    cell.setForeground(fg_brush)
                table.setItem(row, col_idx, cell)

        table.setSortingEnabled(True)
        self.lower_stack.setCurrentWidget(table)
        self.lower_title_label.setText("流程 · " + (document.get("name") or ""))
        self.status_label.setText("流程读取完成：%d 个流程实例。" % len(workflows))

    def _on_workflows_error(self, request_id: int, exc: Exception) -> None:
        if self._closed or request_id != self._lower_request:
            return
        self._set_lower_busy(False)
        self._show_placeholder("读取流程失败：%s" % exc)
        self.status_label.setText("流程读取失败")

    # ------------------------------------------------------------------
    # Busy States & Batch Export
    # ------------------------------------------------------------------

    def _update_doc_action_buttons(self) -> None:
        has_doc = self._current_document is not None
        for btn in self._doc_action_buttons:
            btn.setEnabled(has_doc)
        self._part_props_button.setEnabled(self._navigation is not None)
        self.export_button.setEnabled(
            self._navigation is not None and not self._query_busy
        )

    def _update_progress_bar(self) -> None:
        active = self._query_busy or self._lower_busy
        if active:
            self.progress_bar.setRange(0, 0)
            self.progress_bar.show()
        else:
            self.progress_bar.setRange(0, 100)
            self.progress_bar.setValue(0)
            self.progress_bar.hide()

    def _set_query_busy(self, busy: bool) -> None:
        self._query_busy = bool(busy)
        self._set_query_controls()
        self._update_history_buttons()
        self._update_doc_action_buttons()
        self._update_progress_bar()

    def _set_lower_busy(self, busy: bool) -> None:
        self._lower_busy = bool(busy)
        self._update_progress_bar()

    def _set_query_controls(self) -> None:
        enabled = not self._query_busy
        self.identity_combo.setEnabled(enabled)
        self.search_button.setEnabled(True)
        self.search_button.setText("取消" if self._query_busy else "查询")
        self.search_button.setToolTip(
            "停止当前查询" if self._query_busy else ""
        )
        self.clear_button.setEnabled(enabled)

        conn_enabled = (not self._query_busy) and (not self._fixture_mode)
        self.settings_button.setEnabled(conn_enabled)
        self.reuse_check.setEnabled(conn_enabled)

        indep_enabled = (
            (not self._fixture_mode)
            and (not self._query_busy)
            and (not self.reuse_check.isChecked())
        )
        for widget in self._independent_widgets:
            widget.setEnabled(indep_enabled)

    def _open_export_dialog_for_current(self) -> None:
        if self._navigation is None:
            return
        part = self._navigation.get("part") or {}
        identity = str(part.get("identity") or "").strip()
        name = str(part.get("name") or "").strip()
        if identity:
            self._open_export_dialog(identity, name)

    def _open_export_dialog_for_nav(self) -> None:
        row = self._selected_nav_row()
        if not row:
            return
        identity = self._nav_row_part_identity(row)
        name = self._nav_row_part_name(row)
        if identity:
            self._open_export_dialog(identity, name)

    def _open_export_dialog(
        self,
        root_identity: str,
        root_name: str = "",
        *,
        activate_code_list: bool = False,
    ) -> None:
        try:
            settings = self._settings()
        except QueryServiceError as exc:
            QMessageBox.warning(self, "打包导出图纸", str(exc))
            return
        dlg = QtExportDrawingsDialog(
            self,
            service_provider=self._service_instance,
            root_identity=root_identity,
            root_name=root_name,
            settings=settings,
            initial_code_list=self._staged_export_codes,
            activate_code_list=activate_code_list,
            on_clear_staged=self._clear_staged_export_codes,
        )
        dlg.exec()

    def apply_theme(self) -> None:
        """Refresh tree item brushes and child widget colors after theme switch."""
        self._design_brushes = {}
        self._ensure_design_brushes_and_fonts()

        def _restyle_design(tree_item: QTreeWidgetItem) -> None:
            row = tree_item.data(0, Qt.ItemDataRole.UserRole)
            if isinstance(row, dict):
                if row.get("placeholder") or row.get("load_more"):
                    muted = self._design_brushes["muted"]
                    tree_item.setForeground(0, muted)
                    tree_item.setForeground(1, muted)
                else:
                    self._style_design_item(
                        tree_item, row, cycle=bool(row.get("cycle"))
                    )
            for idx in range(tree_item.childCount()):
                _restyle_design(tree_item.child(idx))

        for idx in range(self.design_tree.topLevelItemCount()):
            _restyle_design(self.design_tree.topLevelItem(idx))

        nav_color_map = {
            "folder": PALETTE["tree_folder"],
            "product": PALETTE["tree_product"],
            "part": PALETTE["tree_nav_part"],
            "parent": PALETTE["tree_parent"],
            "child_own": PALETTE["success"],
            "child_borrow": PALETTE["tree_borrow"],
        }

        def _restyle_nav(tree_item: QTreeWidgetItem) -> None:
            row = tree_item.data(0, Qt.ItemDataRole.UserRole)
            if isinstance(row, dict):
                kind = str(row.get("kind") or "")
                fg_hex = nav_color_map.get(kind)
                if fg_hex:
                    brush = QBrush(QColor(fg_hex))
                    tree_item.setForeground(0, brush)
                    tree_item.setForeground(1, brush)
                if kind == "part":
                    bg_brush = QBrush(QColor(PALETTE["tree_highlight_bg"]))
                    tree_item.setBackground(0, bg_brush)
                    tree_item.setBackground(1, bg_brush)
            for idx in range(tree_item.childCount()):
                _restyle_nav(tree_item.child(idx))

        for idx in range(self.nav_tree.topLevelItemCount()):
            _restyle_nav(self.nav_tree.topLevelItem(idx))

        for table in self._doc_tables.values():
            for row_idx in range(table.rowCount()):
                first = table.item(row_idx, 0)
                doc = first.data(Qt.ItemDataRole.UserRole) if first else None
                if isinstance(doc, dict):
                    fg_hex = (
                        PALETTE["tree_borrow"]
                        if bool(doc.get("reference"))
                        else PALETTE["success"]
                    )
                    brush = QBrush(QColor(fg_hex))
                    for col_idx in range(table.columnCount()):
                        cell = table.item(row_idx, col_idx)
                        if cell is not None:
                            cell.setForeground(brush)

        for row_idx in range(self.props_table.rowCount()):
            for col_idx in range(self.props_table.columnCount()):
                editor = self.props_table.cellWidget(row_idx, col_idx)
                if isinstance(editor, QLineEdit):
                    editor.setStyleSheet(
                        "QLineEdit { border: 0; background: transparent; "
                        f"color: {PALETTE['text_primary']}; "
                        f"padding: 0 4px; selection-background-color: {PALETTE['inline_sel_bg']}; "
                        f"selection-color: {PALETTE['inline_sel_fg']}; }}"
                    )

        self.preview_widget.apply_theme()
