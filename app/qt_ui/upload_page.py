"""PySide6 / Qt6 Upload Page mirroring 100% of the CAXA uploader workflow."""

from __future__ import annotations

import json
import os
import sqlite3
import sys
import time
import uuid
from pathlib import Path

import config
import drawing_bundle
import journal as journal_module
import query_logic
import update_checker
import upload_ui_logic as ui_logic
from part_context import UpgradeDocumentRequest
from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtGui import QFont
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QFileDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QSplitter,
    QVBoxLayout,
    QWidget,
)
from recovery_verifier import (
    RecoveryEvidenceError,
    RecoveryVerifier,
    recovery_evidence_summary,
    upload_part_locator,
)
from upload_core import (
    PendingVerificationError,
    apply_manual_borrows,
    batch_unlinked_borrows,
    batch_undoable_borrows,
    collect_machine_targets,
    content_digest,
    precheck_with_caxa,
    preview_bundle,
    undo_batch_borrow,
    upload_bundle,
)
from version import __version__

from qt_ui import LINK_TYPE_LABEL
from qt_ui.query_dialogs import QtUpgradeDrawingDialog
from qt_ui.upload_design_tree import UploadDesignTreePanel
from qt_ui.upload_dialogs import (
    AddRelationDialog,
    EditItemDialog,
    PendingEvidenceDialog,
    ask_workflow_process_id,
    choose_pending_recovery_action,
)
from qt_ui.upload_tree import (
    UploadTreeWidget,
    series_product_items,
    series_product_plan_item,
)
from qt_ui.workers import run_in_daemon


class QtUploadPage(QWidget):
    """Main drawing upload tab for the Qt6 frontend."""

    _log_signal = Signal(str)
    locateCodeRequested = Signal(str)
    viewUploadedVersionRequested = Signal(object)
    caxaWriteCompleted = Signal(dict)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("Workspace")
        self.setAcceptDrops(True)

        self.cfg: dict = config.load()
        self.manifest_path: Path | None = None
        self.bundle: dict | None = None
        self.items: list[dict] = []
        self.manual_borrows: list[dict] = []
        self.relations: list[dict] = []
        self.external_nodes: dict[str, dict] = {}
        self.busy = False
        self._closed = False
        self._last_identity: tuple[str, int, str] | None = None
        self._last_result: dict | None = None
        self._last_precheck_info: dict | None = None
        self._series_product_required_codes: set[str] = set()
        self._batch_id = ""

        self.update_state: update_checker.UpdateStateStore | None = None
        self._available_update: update_checker.UpdateInfo | None = None
        self._pending_update: tuple[update_checker.UpdateInfo, Path] | None = None
        self._update_busy = False
        self._update_busy_label = ""
        self._daily_update_timer: QTimer | None = None
        self._relaunch_timer: QTimer | None = None
        self._side_tree_sync_timer = QTimer(self)
        self._side_tree_sync_timer.setSingleShot(True)
        self._side_tree_sync_timer.setInterval(0)
        self._side_tree_sync_timer.timeout.connect(
            self._sync_side_design_tree_selection
        )

        self.action_buttons: list[QPushButton] = []
        self._settings_inputs: list[QWidget] = []

        self._log_signal.connect(self._append_ui_log)
        self._build_ui()
        self._init_update_state()

    # ------------------------------------------------------------------
    # Public API required by MainWindow / QtQueryPage
    # ------------------------------------------------------------------

    def current_connection_settings(self) -> dict:
        """Return live CAXA connection values for shared query reuse."""
        settings = {
            "server_ip": self.ip_edit.text().strip(),
            "server_port": self.port_edit.text().strip(),
            "user": self.user_edit.text().strip(),
            "password": self.password_edit.text(),
        }
        if self._password_decrypt_failed:
            settings["password_decrypt_failed"] = True
        return settings

    def _on_password_text_edited(self, _text: str) -> None:
        self._password_decrypt_failed = False

    def is_busy(self) -> bool:
        return bool(self.busy)

    def shutdown(self) -> None:
        self._closed = True
        for timer in (
            self._daily_update_timer,
            self._relaunch_timer,
            self._side_tree_sync_timer,
        ):
            if timer is not None:
                try:
                    timer.stop()
                except Exception:
                    pass
        self._daily_update_timer = None
        self._relaunch_timer = None
        try:
            self.tree.cancel_inline_edit()
        except Exception:
            pass
        if hasattr(self, "side_design_tree"):
            try:
                self.side_design_tree.shutdown()
            except Exception:
                pass

    # ------------------------------------------------------------------
    # UI Construction
    # ------------------------------------------------------------------

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(12, 12, 12, 12)
        root.setSpacing(10)

        # --- Top Header + Toolbar + Collapsible Settings Card ---
        top_card = QFrame(self)
        top_card.setObjectName("CardPanel")
        top_layout = QVBoxLayout(top_card)
        top_layout.setContentsMargins(14, 12, 14, 12)
        top_layout.setSpacing(8)

        header_row = QHBoxLayout()
        header_row.setSpacing(8)
        title_col = QVBoxLayout()
        title_col.setSpacing(2)
        title_label = QLabel("图纸上传", top_card)
        title_label.setObjectName("TitleLabel")
        self.bundle_label = QLabel("未导入图纸", top_card)
        self.bundle_label.setObjectName("MutedLabel")
        self.bundle_label.setWordWrap(True)
        title_col.addWidget(title_label)
        title_col.addWidget(self.bundle_label)
        header_row.addLayout(title_col, 1)

        self.settings_button = QPushButton("展开连接与流程设置", top_card)
        self.settings_button.clicked.connect(self._toggle_settings)
        header_row.addWidget(self.settings_button, 0, Qt.AlignmentFlag.AlignTop)

        self.update_button = QPushButton("检查更新", top_card)
        self.update_button.clicked.connect(self.on_update_button)
        header_row.addWidget(self.update_button, 0, Qt.AlignmentFlag.AlignTop)
        self.action_buttons.append(self.update_button)
        top_layout.addLayout(header_row)

        toolbar_row = QHBoxLayout()
        toolbar_row.setSpacing(6)
        for text, handler in (
            ("打开上传包…", self.open_bundle),
            ("打开上传包目录…", self.open_bundle_dir),
            ("添加图纸…", self.add_pdfs),
            ("添加文件夹…", self.add_pdf_folder),
        ):
            btn = QPushButton(text, top_card)
            btn.clicked.connect(handler)
            toolbar_row.addWidget(btn)
            self.action_buttons.append(btn)

        toolbar_row.addStretch(1)

        self.precheck_button = QPushButton("规范并预检", top_card)
        self.precheck_button.clicked.connect(self.normalize_and_precheck)
        toolbar_row.addWidget(self.precheck_button)
        self.action_buttons.append(self.precheck_button)

        self.upload_button = QPushButton("开始上传", top_card)
        self.upload_button.setObjectName("PrimaryButton")
        self.upload_button.clicked.connect(lambda: self.start_upload())
        toolbar_row.addWidget(self.upload_button)
        self.action_buttons.append(self.upload_button)
        top_layout.addLayout(toolbar_row)

        self._build_settings_panel(top_card)
        top_layout.addWidget(self.settings_panel)
        if not self.ip_edit.text().strip() or not self.user_edit.text().strip():
            self._set_settings_visible(True)
        else:
            self._set_settings_visible(False)

        root.addWidget(top_card)

        # --- Middle Upload Plan Card ---
        plan_card = QFrame(self)
        plan_card.setObjectName("CardPanel")
        plan_layout = QVBoxLayout(plan_card)
        plan_layout.setContentsMargins(14, 12, 14, 12)
        plan_layout.setSpacing(8)

        action_row = QHBoxLayout()
        action_row.setSpacing(6)
        plan_heading = QLabel("上传清单", plan_card)
        plan_heading.setObjectName("SectionLabel")
        action_row.addWidget(plan_heading)
        action_row.addSpacing(8)

        for text, handler in (
            ("借用已有零件", self.add_relation_dialog),
            ("切换归属 / 借用", lambda: self.toggle_selected_relation_type()),
            ("移除计划关系", lambda: self.delete_selected_relation()),
        ):
            btn = QPushButton(text, plan_card)
            btn.clicked.connect(handler)
            action_row.addWidget(btn)
            self.action_buttons.append(btn)

        action_row.addStretch(1)

        for text, handler in (
            ("核实待定结果", self.recover_pending),
            ("发起审核打印", self.start_workflow_only),
        ):
            btn = QPushButton(text, plan_card)
            btn.clicked.connect(handler)
            action_row.addWidget(btn)
            self.action_buttons.append(btn)

        self.toggle_design_tree_button = QPushButton("显示设计树", plan_card)
        self.toggle_design_tree_button.setCheckable(True)
        self.toggle_design_tree_button.setChecked(False)
        self.toggle_design_tree_button.setToolTip(
            "在右侧展开可拖宽、可收起的 CAXA 只读设计树，与上传清单同屏联动"
        )
        self.toggle_design_tree_button.toggled.connect(self.set_design_tree_visible)
        action_row.addWidget(self.toggle_design_tree_button)

        plan_layout.addLayout(action_row)

        self.tree = UploadTreeWidget(plan_card)
        self._connect_tree_signals()
        plan_layout.addWidget(self.tree, 1)

        tree_hint = QLabel(
            "拖入 PDF 或 PDF 文件夹 · 图纸命名：图号 名称.pdf｜工艺文档：图号.pdf"
            " · 双击编辑，F2 行内重命名",
            plan_card,
        )
        tree_hint.setObjectName("MutedLabel")
        plan_layout.addWidget(tree_hint)

        self.workspace_splitter = QSplitter(Qt.Orientation.Horizontal, self)
        self.workspace_splitter.addWidget(plan_card)
        self.side_design_tree = UploadDesignTreePanel(
            self.workspace_splitter,
            settings_provider=self.current_connection_settings,
        )
        self.side_design_tree.collapseRequested.connect(
            lambda: self.set_design_tree_visible(False)
        )
        self.side_design_tree.addExternalNodesRequested.connect(
            self.add_external_nodes
        )
        self.caxaWriteCompleted.connect(
            self.side_design_tree.sync_after_caxa_write
        )
        self.side_design_tree.hide()
        self.workspace_splitter.addWidget(self.side_design_tree)
        self.workspace_splitter.setStretchFactor(0, 3)
        self.workspace_splitter.setStretchFactor(1, 2)
        root.addWidget(self.workspace_splitter, 1)

        # --- Bottom Status & Collapsible Log Card ---
        status_card = QFrame(self)
        status_card.setObjectName("CardPanel")
        status_layout = QVBoxLayout(status_card)
        status_layout.setContentsMargins(14, 8, 14, 8)
        status_layout.setSpacing(6)

        status_row = QHBoxLayout()
        status_row.setSpacing(10)
        self.status_label = QLabel("就绪", status_card)
        self.status_label.setWordWrap(True)
        status_row.addWidget(self.status_label, 1)

        self.progress_bar = QProgressBar(status_card)
        self.progress_bar.setTextVisible(False)
        self.progress_bar.setFixedWidth(150)
        self.progress_bar.setRange(0, 1)
        self.progress_bar.setValue(0)
        status_row.addWidget(self.progress_bar)

        self.log_button = QPushButton("展开日志", status_card)
        self.log_button.clicked.connect(self._toggle_log)
        status_row.addWidget(self.log_button)
        status_layout.addLayout(status_row)

        self.log_container = QWidget(status_card)
        log_layout = QVBoxLayout(self.log_container)
        log_layout.setContentsMargins(0, 4, 0, 0)
        log_layout.setSpacing(0)
        self.log_edit = QPlainTextEdit(self.log_container)
        self.log_edit.setReadOnly(True)
        self.log_edit.setMaximumBlockCount(5000)
        self.log_edit.setFixedHeight(140)
        mono = QFont("Consolas", 9)
        mono.setStyleHint(QFont.StyleHint.Monospace)
        self.log_edit.setFont(mono)
        log_layout.addWidget(self.log_edit)
        self.log_container.setVisible(False)
        status_layout.addWidget(self.log_container)

        root.addWidget(status_card)

    def _build_settings_panel(self, parent: QWidget) -> None:
        self.settings_panel = QWidget(parent)
        grid = QGridLayout(self.settings_panel)
        grid.setContentsMargins(0, 6, 0, 0)
        grid.setHorizontalSpacing(10)
        grid.setVerticalSpacing(6)

        self.ip_edit = QLineEdit(str(self.cfg.get("caxa_server_ip") or ""), self.settings_panel)
        self.port_edit = QLineEdit(str(self.cfg.get("caxa_server_port") or "8900"), self.settings_panel)
        self.user_edit = QLineEdit(str(self.cfg.get("caxa_user") or ""), self.settings_panel)
        password_text, password_ok = config.get_password_status(self.cfg)
        self._password_decrypt_failed = not password_ok
        self.password_edit = QLineEdit(password_text, self.settings_panel)
        self.password_edit.setEchoMode(QLineEdit.EchoMode.Password)
        self.password_edit.textEdited.connect(self._on_password_text_edited)
        if self._password_decrypt_failed:
            self.password_edit.setPlaceholderText(
                "已保存密码无法在当前 Windows 用户下解密，请重新输入"
            )
        self.performer_edit = QLineEdit(str(self.cfg.get("workflow_performer") or ""), self.settings_panel)

        fields = (
            ("CAXA 服务器地址", self.ip_edit),
            ("端口", self.port_edit),
            ("用户名", self.user_edit),
            ("密码（可留空）", self.password_edit),
            ("审核人", self.performer_edit),
        )
        for col, (label_text, widget) in enumerate(fields):
            grid.setColumnStretch(col, 1)
            lbl = QLabel(label_text, self.settings_panel)
            grid.addWidget(lbl, 0, col)
            grid.addWidget(widget, 1, col)
            self._settings_inputs.append(widget)

        grid.addWidget(QLabel("重复图号处理", self.settings_panel), 2, 0)
        self.duplicate_combo = QComboBox(self.settings_panel)
        self.duplicate_combo.addItems(list(ui_logic.DUPLICATE_POLICY_LABELS.values()))
        current_label = ui_logic.duplicate_policy_label(self.cfg.get("duplicate_policy"))
        idx = self.duplicate_combo.findText(current_label)
        if idx >= 0:
            self.duplicate_combo.setCurrentIndex(idx)
        grid.addWidget(self.duplicate_combo, 2, 1)
        self._settings_inputs.append(self.duplicate_combo)

        self.workflow_check = QCheckBox("上传成功后发起“审核打印”流程", self.settings_panel)
        self.workflow_check.setChecked(bool(self.cfg.get("start_workflow_after_upload", False)))
        grid.addWidget(self.workflow_check, 2, 2, 1, 3)
        self._settings_inputs.append(self.workflow_check)

        hint = QLabel("升版会为已有图纸追加版次。复用会沿用已有图纸。", self.settings_panel)
        hint.setObjectName("MutedLabel")
        grid.addWidget(hint, 3, 0, 1, 5)

    def _connect_tree_signals(self) -> None:
        self.tree.externalFilesDropped.connect(self._on_external_files_dropped)
        self.tree.rowsReparented.connect(self._on_rows_reparented)
        self.tree.uploadToggled.connect(self._on_upload_toggled)
        self.tree.upgradeOnlyToggled.connect(self._on_upgrade_only_toggled)
        self.tree.inlineFilenameCommitted.connect(self._on_inline_filename_committed)
        self.tree.inlineProductCommitted.connect(self._on_inline_product_committed)
        self.tree.inlineMachinePartCommitted.connect(
            self._on_inline_machine_part_committed
        )
        self.tree.inlineSeriesCommitted.connect(self._on_inline_series_committed)
        self.tree.editItemRequested.connect(self._edit_item)
        self.tree.addRelationRequested.connect(self.add_relation_dialog)
        self.tree.toggleRelationTypeRequested.connect(self.toggle_selected_relation_type)
        self.tree.removeRelationRequested.connect(self.delete_selected_relation)
        self.tree.undoBatchBorrowRequested.connect(self.undo_selected_batch_borrow)
        self.tree.normalizeRequested.connect(lambda: self.normalize_filenames())
        self.tree.deleteDrawingsRequested.connect(self.delete_selected_drawings)
        self.tree.locateInUploadDesignTreeRequested.connect(
            self.locate_in_side_design_tree
        )
        self.tree.viewUploadedVersionRequested.connect(self.view_uploaded_version)
        self.tree.viewPendingEvidenceRequested.connect(self.view_pending_evidence)
        self.tree.removeExternalNodeRequested.connect(self.remove_external_node)
        self.tree.warningRequested.connect(
            lambda title, msg: QMessageBox.warning(self, title, msg)
        )
        self.tree.itemSelectionChanged.connect(
            self._schedule_side_design_tree_sync
        )
        self.tree.currentItemChanged.connect(
            lambda _cur, _prev: self._schedule_side_design_tree_sync()
        )

    def _set_settings_visible(self, visible: bool) -> None:
        self.settings_panel.setVisible(visible)
        self.settings_button.setText(
            "收起连接与流程设置" if visible else "展开连接与流程设置"
        )

    def _toggle_settings(self) -> None:
        self._set_settings_visible(not self.settings_panel.isVisible())

    def _toggle_log(self) -> None:
        show = not self.log_container.isVisible()
        self.log_container.setVisible(show)
        self.log_button.setText("收起日志" if show else "展开日志")
        if show:
            sb = self.log_edit.verticalScrollBar()
            sb.setValue(sb.maximum())

    # ------------------------------------------------------------------
    # Logging, Status & Busy Guardrails
    # ------------------------------------------------------------------

    def log(self, message: str) -> None:
        if not self._closed:
            self._log_signal.emit(str(message))

    def _append_ui_log(self, message: str) -> None:
        if self._closed:
            return
        self.log_edit.appendPlainText(str(message).rstrip())
        sb = self.log_edit.verticalScrollBar()
        sb.setValue(sb.maximum())

    def _set_status(self, text: str) -> None:
        if not self._closed:
            self.status_label.setText(str(text))

    def set_busy(self, busy: bool) -> None:
        """Freeze every mutating entry point for the duration of one task."""
        self.busy = bool(busy)
        for btn in self.action_buttons:
            btn.setEnabled(not self.busy)
        for widget in self._settings_inputs:
            widget.setEnabled(not self.busy)
        self.tree.set_busy(self.busy)
        if self.busy:
            self.progress_bar.setRange(0, 0)
        elif not self._update_busy:
            self.progress_bar.setRange(0, 1)
            self.progress_bar.setValue(0)
        self._refresh_update_button()
        if not self.busy:
            self._maybe_start_pending_update()

    def _blocked_by_busy(self) -> bool:
        if self.busy:
            self._set_status("当前任务进行中，暂时不能修改清单或再次提交")
            return True
        return False

    def _blocked_by_update(self) -> bool:
        if self._update_busy or self._pending_update is not None:
            self._set_status("正在下载或安装更新，暂时不能开始 CAXA 写入")
            return True
        return False

    # ------------------------------------------------------------------
    # Page-level Drag & Drop fallback
    # ------------------------------------------------------------------

    def dragEnterEvent(self, event) -> None:  # noqa: N802
        if self.busy:
            event.ignore()
            return
        mime = event.mimeData()
        if mime.hasUrls() and any(url.isLocalFile() for url in mime.urls()):
            event.acceptProposedAction()
            return
        event.ignore()

    def dropEvent(self, event) -> None:  # noqa: N802
        if self.busy:
            event.ignore()
            return
        mime = event.mimeData()
        if mime.hasUrls():
            paths = [
                url.toLocalFile()
                for url in mime.urls()
                if url.isLocalFile() and url.toLocalFile()
            ]
            if paths:
                self.add_pdfs(paths)
            event.acceptProposedAction()
            return
        event.ignore()

    # ------------------------------------------------------------------
    # Update Checker Integration
    # ------------------------------------------------------------------

    def _init_update_state(self) -> None:
        self.update_state = update_checker.UpdateStateStore()
        checked_today = self.update_state.checked_today()
        self._available_update = (
            self.update_state.cached_update(__version__) if checked_today else None
        )
        self._refresh_update_button()
        if self._automatic_update_check_enabled() and not checked_today:
            self._daily_update_timer = QTimer(self)
            self._daily_update_timer.setSingleShot(True)
            self._daily_update_timer.timeout.connect(self._start_daily_update_check)
            self._daily_update_timer.start(700)

    def _automatic_update_check_enabled(self) -> bool:
        disabled = os.environ.get("CAXA_DISABLE_UPDATE_CHECK", "").strip()
        if disabled.lower() in ("1", "true", "yes", "on"):
            return False
        forced = os.environ.get("CAXA_ENABLE_UPDATE_CHECK", "").strip()
        return bool(getattr(sys, "frozen", False)) or forced.lower() in (
            "1",
            "true",
            "yes",
            "on",
        )

    def _start_daily_update_check(self) -> None:
        if self._closed or self.update_state is None:
            return
        if self.update_state.checked_today():
            return
        if self.busy or self._update_busy:
            if self._daily_update_timer is not None:
                self._daily_update_timer.start(700)
            return
        self._start_update_check(manual=False)

    def _refresh_update_button(self) -> None:
        if self._update_busy:
            text = self._update_busy_label or "检查中…"
            enabled = False
        elif self._pending_update is not None:
            text = "更新待安装"
            enabled = False
        elif self.busy:
            text = "检查更新"
            enabled = False
        elif self._available_update is not None:
            text = "下载 v%s" % self._available_update.latest_version
            enabled = True
        else:
            text = "检查更新"
            enabled = True
        self.update_button.setText(text)
        self.update_button.setEnabled(enabled)

    def on_update_button(self) -> None:
        if self.busy:
            self._set_status("当前任务进行中，暂时不能检查或下载更新")
            return
        if self._update_busy:
            return
        if self._available_update is not None:
            self._start_update_download()
            return
        self._start_update_check(manual=True)

    def _start_update_check(self, *, manual: bool) -> None:
        if self._update_busy or self.busy:
            return
        self._update_busy = True
        self._update_busy_label = "检查中…"
        self._refresh_update_button()
        self._set_status("正在检查 GitHub 最新版本…")

        def worker():
            info = update_checker.check_for_update(__version__)
            if self.update_state is not None:
                try:
                    self.update_state.mark_attempt(success=True, info=info)
                except Exception:
                    pass
            return info

        def on_error(exc: Exception) -> None:
            if self.update_state is not None:
                try:
                    self.update_state.mark_attempt(
                        success=False,
                        error="%s: %s" % (type(exc).__name__, exc),
                    )
                except Exception:
                    pass
            self._handle_update_error(exc, manual=manual)

        run_in_daemon(
            worker,
            on_result=lambda info: self._handle_update_checked(info, manual=manual),
            on_error=on_error,
            parent=self,
            name="caxa-qt-update-check",
        )

    def _handle_update_checked(
        self, info: update_checker.UpdateInfo, *, manual: bool
    ) -> None:
        if self._closed:
            return
        self._update_busy = False
        self._update_busy_label = ""
        if info.available:
            self._available_update = info
            message = (
                "发现新版本 v%s，点击“下载 v%s”从 GitHub 获取。"
                % (info.latest_version, info.latest_version)
            )
            self.log(message)
            self._set_status(message)
            if manual:
                QMessageBox.information(
                    self,
                    "发现新版本",
                    "%s\n\n当前版本：v%s\n最新版本：v%s"
                    % (message, __version__, info.latest_version),
                )
        else:
            self._available_update = None
            message = "当前已是最新版本 v%s" % __version__
            self.log(message)
            self._set_status(message)
            if manual:
                QMessageBox.information(self, "检查更新", message)
        self._refresh_update_button()

    def _handle_update_error(self, exc: Exception, *, manual: bool) -> None:
        if self._closed:
            return
        self._update_busy = False
        self._update_busy_label = ""
        message = "检查更新失败：%s: %s" % (type(exc).__name__, exc)
        self.log(message)
        self._set_status("检查更新失败")
        if manual:
            QMessageBox.warning(self, "检查更新", message)
        self._refresh_update_button()

    def _start_update_download(self) -> None:
        if self._update_busy or self.busy or self._available_update is None:
            return
        info = self._available_update
        self._update_busy = True
        self._update_busy_label = "下载中…"
        self._refresh_update_button()
        self.progress_bar.setRange(0, 0)
        self._set_status("正在从 GitHub 下载 v%s…" % info.latest_version)

        run_in_daemon(
            lambda: update_checker.download_update(info),
            on_result=lambda path: self._handle_update_downloaded(info, path),
            on_error=lambda exc: self._handle_update_download_error(info, exc),
            parent=self,
            name="caxa-qt-update-download",
        )

    def _handle_update_downloaded(
        self, info: update_checker.UpdateInfo, path
    ) -> None:
        if self._closed:
            return
        local_path = Path(path)
        if self.busy:
            self._pending_update = (info, local_path)
            self._update_busy = False
            self._update_busy_label = ""
            message = (
                "新版本 v%s 已下载并校验；当前任务完成后再自动覆盖并重启。"
                % info.latest_version
            )
            self.log(message)
            self._set_status(message)
            self._refresh_update_button()
            return
        self._launch_downloaded_update(info, local_path)

    def _maybe_start_pending_update(self) -> None:
        if self._pending_update is None or self.busy or self._update_busy:
            return
        info, path = self._pending_update
        self._pending_update = None
        self._launch_downloaded_update(
            info, path, status_text="当前任务已完成，正在启动新版…"
        )

    def _launch_downloaded_update(
        self,
        info: update_checker.UpdateInfo,
        path: Path,
        *,
        status_text: str = "更新已下载，正在启动新版…",
    ) -> None:
        self._update_busy = True
        self._update_busy_label = "启动新版…"
        self._refresh_update_button()
        self.progress_bar.setRange(0, 0)
        self.log(
            "新版本 v%s 已下载并通过 SHA-256 校验，正在启动新版：%s"
            % (info.latest_version, path)
        )
        self._set_status(status_text)

        def relaunch():
            install_target = (
                Path(sys.executable)
                if getattr(sys, "frozen", False)
                else None
            )
            update_checker.launch_update(
                path,
                install_target=install_target,
                parent_pid=os.getpid(),
            )
            return path

        run_in_daemon(
            relaunch,
            on_result=lambda launched: self._handle_update_relaunch_ready(
                info, launched
            ),
            on_error=lambda exc: self._handle_update_relaunch_error(info, exc),
            parent=self,
            name="caxa-qt-update-relaunch",
        )

    def _handle_update_download_error(
        self, info: update_checker.UpdateInfo, exc: Exception
    ) -> None:
        if self._closed:
            return
        self._update_busy = False
        self._update_busy_label = ""
        self._available_update = None
        if not self.busy:
            self.progress_bar.setRange(0, 1)
            self.progress_bar.setValue(0)
        if self.update_state is not None:
            try:
                self.update_state.clear_cached_update()
            except OSError as cache_error:
                self.log("无法清除更新缓存：%s" % cache_error)
        self._refresh_update_button()
        message = "下载 v%s 失败：%s: %s" % (
            info.latest_version,
            type(exc).__name__,
            exc,
        )
        self.log(message)
        self._set_status("更新下载失败")
        QMessageBox.critical(
            self,
            "更新下载失败",
            message + "\n请点击“检查更新”后重试。",
        )

    def _handle_update_relaunch_ready(
        self, _info: update_checker.UpdateInfo, path: Path
    ) -> None:
        if self._closed:
            return
        # Keep CAXA writes blocked until the old process has exited.
        self.log("新版本已启动，正在关闭当前版本：%s" % path)
        self._set_status("新版本已启动，正在关闭当前版本…")
        self._relaunch_timer = QTimer(self)
        self._relaunch_timer.setSingleShot(True)
        self._relaunch_timer.timeout.connect(self._close_for_update)
        self._relaunch_timer.start(250)

    def _close_for_update(self) -> None:
        win = self.window()
        if win is not None:
            win.close()

    def _handle_update_relaunch_error(
        self, info: update_checker.UpdateInfo, exc: Exception
    ) -> None:
        if self._closed:
            return
        self._update_busy = False
        self._update_busy_label = ""
        if not self.busy:
            self.progress_bar.setRange(0, 1)
            self.progress_bar.setValue(0)
        self._refresh_update_button()
        message = "新版本 v%s 已下载，但无法启动：%s" % (
            info.latest_version,
            exc,
        )
        self.log(message)
        self._set_status("新版启动失败")
        QMessageBox.critical(self, "更新启动失败", message)

    # ------------------------------------------------------------------
    # Bundle, PDFs & Tree State Management
    # ------------------------------------------------------------------

    def _ensure_batch_id(self) -> str:
        if self.bundle is None:
            return ""
        current = str(self.bundle.get("batch_id") or "").strip()
        if current:
            self._batch_id = current
            return current
        self._batch_id = "B%s-%s" % (
            time.strftime("%Y%m%d%H%M%S"),
            uuid.uuid4().hex[:12],
        )
        self.bundle["batch_id"] = self._batch_id
        return self._batch_id

    def _ensure_bundle_container(self) -> dict:
        if self.bundle is None:
            self.bundle = {
                "schema": "caxa-drawing-upload-bundle",
                "schema_version": 1,
                "items": self.items,
                "assemblies": [],
                "manual_borrows": self.manual_borrows,
                "relations": self.relations,
                "external_nodes": self.external_nodes,
                "warnings": [],
            }
        else:
            self.bundle["items"] = self.items
            self.bundle["relations"] = self.relations
            self.bundle["manual_borrows"] = self.manual_borrows
            self.bundle["external_nodes"] = self.external_nodes
        self._ensure_batch_id()
        return self.bundle

    def refresh_tree(self) -> None:
        self.tree.populate(
            self.items,
            self.relations,
            series_product_required_codes=self._series_product_required_codes,
            external_nodes=self.external_nodes,
        )
        self._sync_side_design_tree_plan()
        self._sync_side_design_tree_selection()

    def set_design_tree_visible(
        self,
        visible: bool,
        *,
        sync_selection: bool = True,
    ) -> None:
        show = bool(visible)
        if hasattr(self, "toggle_design_tree_button"):
            self.toggle_design_tree_button.blockSignals(True)
            try:
                self.toggle_design_tree_button.setChecked(show)
                self.toggle_design_tree_button.setText(
                    "收起设计树" if show else "显示设计树"
                )
            finally:
                self.toggle_design_tree_button.blockSignals(False)
        if not hasattr(self, "side_design_tree"):
            return
        self.side_design_tree.setVisible(show)
        if show:
            total = max(800, self.workspace_splitter.width())
            left_w = int(total * 0.62)
            self.workspace_splitter.setSizes([left_w, max(280, total - left_w)])
            self.side_design_tree.ensure_initialized(sync_if_stale=True)
            self._sync_side_design_tree_plan()
            if sync_selection:
                self._sync_side_design_tree_selection()

    def locate_in_side_design_tree(self, code: str) -> None:
        """Locate an upload row or its planned target in the docked design tree."""
        if self._side_tree_sync_timer.isActive():
            self._side_tree_sync_timer.stop()
        normalized = drawing_bundle.normalize_code(code)
        if not normalized:
            return
        if self.side_design_tree.isHidden():
            self.set_design_tree_visible(True, sync_selection=False)
        else:
            self._sync_side_design_tree_plan()
        self.side_design_tree.locate_upload_target(
            normalized,
            self.items,
            self.relations,
            self.external_nodes,
            self._last_precheck_info,
        )

    def _sync_side_design_tree_plan(self) -> None:
        if not hasattr(self, "side_design_tree"):
            return
        self.side_design_tree.sync_planned_nodes(
            self.items,
            self.relations,
            self.external_nodes,
            self._last_precheck_info,
        )

    def _schedule_side_design_tree_sync(self) -> None:
        if (
            self._closed
            or not hasattr(self, "side_design_tree")
            or self.side_design_tree.isHidden()
        ):
            return
        self._side_tree_sync_timer.start()

    def _sync_side_design_tree_selection(self) -> None:
        if self._side_tree_sync_timer.isActive():
            self._side_tree_sync_timer.stop()
        if (
            not hasattr(self, "side_design_tree")
            or self.side_design_tree.isHidden()
        ):
            return
        code = self._selected_target_code_for_tree()
        self.side_design_tree.locate_upload_target(
            code,
            self.items,
            self.relations,
            self.external_nodes,
            self._last_precheck_info,
        )

    def _selected_target_code_for_tree(self) -> str:
        selected = self.tree.selectedItems()
        if not selected:
            return ""
        cur = self.tree.currentItem()
        meta = self.tree.node_meta(cur if cur in selected else selected[0])
        relation = meta.get("relation")
        if isinstance(relation, dict):
            rel_child = drawing_bundle.normalize_code(relation.get("child_code"))
            if rel_child:
                return rel_child
        for key in ("code", "product_code"):
            code = drawing_bundle.normalize_code(meta.get(key))
            if code:
                return code
        return ""

    def _batch_codes(self) -> set[str]:
        return {
            drawing_bundle.normalize_code(it.get("code"))
            for it in self.items
            if drawing_bundle.is_valid_code(it.get("code"))
        }

    def add_external_nodes(self, nodes: list[dict]) -> dict:
        """Add CAXA design-tree nodes to Upload Page as ordinary draggable objects."""
        if self._blocked_by_busy():
            return {"added": 0, "updated": 0, "codes": []}
        self._ensure_bundle_container()
        added = 0
        updated = 0
        codes: list[str] = []
        batch_codes = self._batch_codes()
        item_by_code = {
            drawing_bundle.normalize_code(it.get("code")): it
            for it in self.items
            if drawing_bundle.normalize_code(it.get("code"))
        }
        for raw in nodes or []:
            if not isinstance(raw, dict):
                continue
            code = drawing_bundle.normalize_code(raw.get("code") or raw.get("identity"))
            if not code or not drawing_bundle.is_valid_code(code):
                continue
            name = str(raw.get("name") or "").strip()
            object_id = int(raw.get("object_id") or 0)
            series_name = str(raw.get("series_product_name") or "").strip()
            series_folder = str(raw.get("series_product_folder") or "").strip()
            if code in batch_codes:
                item = item_by_code.get(code)
                if item is not None:
                    if series_name and not str(item.get("series_product_name") or "").strip():
                        item["series_product_name"] = series_name
                    if series_folder and not str(item.get("series_product_folder") or "").strip():
                        item["series_product_folder"] = series_folder
                updated += 1
                codes.append(code)
                continue
            existed = code in self.external_nodes
            entry = {
                "code": code,
                "name": name or str((self.external_nodes.get(code) or {}).get("name") or ""),
                "object_id": object_id or int((self.external_nodes.get(code) or {}).get("object_id") or 0),
                "series_product_name": series_name or str((self.external_nodes.get(code) or {}).get("series_product_name") or ""),
                "series_product_folder": series_folder or str((self.external_nodes.get(code) or {}).get("series_product_folder") or ""),
                "source": "design_tree",
            }
            self.external_nodes[code] = entry
            if existed:
                updated += 1
            else:
                added += 1
            codes.append(code)
        if codes:
            if not self.manifest_path and not self.items:
                self.bundle_label.setText(
                    "设计树引用对象（%d 项），可自由拖拽建立归属/借用关系"
                    % len(self.external_nodes)
                )
            self.refresh_tree()
            self._set_status(
                "已从设计树添加到上传页：新增 %d 项%s"
                % (added, ("，更新 %d 项" % updated) if updated else "")
            )
            self.log("从设计树添加到上传页：%s" % "、".join(codes))
        return {"added": added, "updated": updated, "codes": codes}

    def remove_external_node(self, code: str) -> None:
        if self._blocked_by_busy():
            return
        norm = drawing_bundle.normalize_code(code)
        if not norm or norm not in self.external_nodes:
            return
        self.external_nodes.pop(norm, None)
        to_remove = [
            rel
            for rel in self.relations
            if drawing_bundle.normalize_code(rel.get("parent_code")) == norm
            or drawing_bundle.normalize_code(rel.get("child_code")) == norm
        ]
        if to_remove:
            self._remove_relations(to_remove)
        if self.bundle is not None:
            self.bundle["external_nodes"] = self.external_nodes
        self.refresh_tree()
        self._set_status("已从上传页移除外部对象：%s" % norm)

    def apply_series_folder_from_design_tree(self, folder_path: str) -> dict:
        """Apply a design-tree ProductFolder path to selected (or all) 03 targets."""
        clean_path = "/".join(
            part.strip()
            for part in str(folder_path or "").replace("\\", "/").split("/")
            if part.strip()
        )
        if not clean_path or self._blocked_by_busy():
            return {"updated": 0}
        selected_codes: set[str] = set()
        for tw_item in self.tree.selectedItems():
            meta = self.tree.node_meta(tw_item)
            for candidate in (
                meta.get("product_code"),
                meta.get("code"),
                (meta.get("item") or {}).get("machine") if isinstance(meta.get("item"), dict) else "",
            ):
                norm = drawing_bundle.normalize_code(candidate)
                if norm.startswith("03."):
                    selected_codes.add(norm)
        updated = 0
        for item in self.items:
            kind = str(item.get("kind") or "")
            if kind == "machine_drawing":
                machine = drawing_bundle.normalize_code(item.get("code"))
            elif kind == "process_doc":
                machine = drawing_bundle.normalize_code(item.get("machine"))
            else:
                continue
            if not machine.startswith("03."):
                continue
            if selected_codes and machine not in selected_codes:
                continue
            item["series_product_folder"] = clean_path
            updated += 1
        for ext_code, ext in self.external_nodes.items():
            if not ext_code.startswith("03."):
                continue
            if selected_codes and ext_code not in selected_codes:
                continue
            ext["series_product_folder"] = clean_path
            updated += 1
        if updated:
            self.refresh_tree()
            msg = "已设为目标系列目录：%s（更新 %d 项）" % (clean_path, updated)
            self._set_status(msg)
            self.log(msg)
        else:
            self._set_status("当前上传页没有可应用的 03 整机条目（可先添加图纸或 03 整机）")
        return {"updated": updated, "folder_path": clean_path}

    def _manual_only_borrow_relations(self) -> list[dict]:
        batch_codes = self._batch_codes()
        return [
            relation
            for relation in self.relations
            if str(relation.get("link_type") or "borrow") == "borrow"
            and (
                relation.get("source") == "manual"
                or drawing_bundle.normalize_code(
                    relation.get("child_code")
                )
                not in batch_codes
            )
        ]

    def _sync_relation_item_fields(self) -> None:
        own_parent_by_child: dict[str, str] = {}
        borrow_parent_by_child: dict[str, str] = {}
        for relation in self.relations:
            child = drawing_bundle.normalize_code(relation.get("child_code"))
            parent = drawing_bundle.normalize_code(relation.get("parent_code"))
            if child and parent:
                if str(relation.get("link_type") or "") == "own":
                    own_parent_by_child[child] = parent
                elif str(relation.get("link_type") or "") == "borrow":
                    borrow_parent_by_child.setdefault(child, parent)
        for item in self.items:
            code = drawing_bundle.normalize_code(item.get("code"))
            own_parent = own_parent_by_child.get(code, "")
            borrow_parent = borrow_parent_by_child.get(code, "")
            item["borrow"] = bool(borrow_parent)
            item["borrow_to"] = borrow_parent
            item["parent_code"] = own_parent
            planned_parent = drawing_bundle.normalize_code(
                item.get("planned_parent_code")
            )
            if own_parent and planned_parent and own_parent != planned_parent:
                for key in (
                    "planned_parent_code",
                    "planned_parent_part_id",
                    "planned_parent_name",
                    "planned_parent_source",
                ):
                    item.pop(key, None)
            status = str(item.get("status") or "")
            if item["borrow"] and status in ("", "待上传"):
                item["status"] = "待上传（次级条目）"
            elif not item["borrow"] and status == "待上传（次级条目）":
                item["status"] = "待上传"

    def _add_relation(
        self,
        parent_code: str,
        child_code: str,
        *,
        link_type: str | None = None,
        source: str = "manual",
        manual_override: bool = False,
        link_only: bool = False,
        refresh: bool = True,
    ) -> bool:
        parent = drawing_bundle.normalize_code(parent_code)
        child = drawing_bundle.normalize_code(child_code)
        if (
            not drawing_bundle.is_valid_code(parent)
            or not drawing_bundle.is_valid_code(child)
            or parent == child
        ):
            return False
        resolved_type = (
            link_type
            if link_type in ("own", "borrow")
            else drawing_bundle.default_link_type(parent, child, self._batch_codes())
        )
        for existing in self.relations:
            if (
                drawing_bundle.normalize_code(existing.get("parent_code")) == parent
                and drawing_bundle.normalize_code(existing.get("child_code")) == child
            ):
                if manual_override or link_type in ("own", "borrow"):
                    existing["link_type"] = resolved_type
                    existing["manual_override"] = bool(manual_override)
                if link_only:
                    existing["link_only"] = True
                self._sync_relation_item_fields()
                if refresh:
                    self.refresh_tree()
                return False

        # One ownership parent at most per drawing.
        if resolved_type == "own":
            self.relations = [
                existing
                for existing in self.relations
                if not (
                    drawing_bundle.normalize_code(existing.get("child_code")) == child
                    and str(existing.get("link_type") or "") == "own"
                )
            ]
        self.relations.append(
            {
                "parent_code": parent,
                "child_code": child,
                "link_type": resolved_type,
                "source": source,
                "manual_override": bool(manual_override),
                "link_only": bool(link_only),
                "link_status": "",
            }
        )
        self._ensure_bundle_container()
        self._sync_relation_item_fields()
        if refresh:
            self.refresh_tree()
        return True

    def _remove_relations(self, relations: list[dict]) -> None:
        pairs = {
            (
                drawing_bundle.normalize_code(rel.get("parent_code")),
                drawing_bundle.normalize_code(rel.get("child_code")),
            )
            for rel in relations
        }
        self.relations = [
            rel
            for rel in self.relations
            if (
                drawing_bundle.normalize_code(rel.get("parent_code")),
                drawing_bundle.normalize_code(rel.get("child_code")),
            )
            not in pairs
        ]
        self._sync_relation_item_fields()
        if self.bundle is not None:
            self.bundle["relations"] = self.relations

    def open_bundle(self) -> None:
        if self._blocked_by_busy():
            return
        path, _ = QFileDialog.getOpenFileName(
            self,
            "选择 manifest.json 或上传包目录内的 manifest.json",
            "",
            "上传包清单 (manifest.json);;JSON (*.json)",
        )
        if path:
            self._load_bundle_from_path(path)

    def open_bundle_dir(self) -> None:
        if self._blocked_by_busy():
            return
        path = QFileDialog.getExistingDirectory(self, "选择图纸上传包目录")
        if path:
            self._load_bundle_from_path(path)

    def _load_bundle_from_path(self, path: str) -> None:
        if self._blocked_by_busy():
            return
        try:
            manifest_path, bundle = drawing_bundle.load_bundle(path)
            self.tree.cancel_inline_edit()
            self._series_product_required_codes.clear()
            self._last_precheck_info = None
            self.manifest_path = manifest_path
            self.bundle = bundle
            self._ensure_batch_id()
            self.items = list(bundle.get("items") or [])
            self.manual_borrows = list(bundle.get("manual_borrows") or [])
            self.relations = drawing_bundle.normalize_manifest_relations(bundle)
            self.external_nodes = {
                drawing_bundle.normalize_code(k): dict(v)
                for k, v in (bundle.get("external_nodes") or {}).items()
                if drawing_bundle.normalize_code(k) and isinstance(v, dict)
            }
            self._hydrate_batch_undoable_borrows()
            self._sync_relation_item_fields()
            self.bundle_label.setText(str(manifest_path.parent))
            self.refresh_tree()
            inferred = int(bundle.get("auto_prefix_relation_count") or 0)
            self._set_status(
                "已加载 %d 项%s，可点击“上传”列切换选择"
                % (
                    len(self.items),
                    "，按图号自动匹配 %d 条子级关系" % inferred if inferred else "",
                )
            )
            self.log("已打开上传包：%s" % manifest_path.parent)
        except Exception as exc:
            QMessageBox.critical(self, "打开失败", str(exc))

    def _hydrate_batch_undoable_borrows(self) -> None:
        if self.bundle is None or not self.relations:
            return
        try:
            ip = self.ip_edit.text().strip()
            user = self.user_edit.text().strip()
            port = int(self.port_edit.text().strip() or "0")
        except (TypeError, ValueError):
            return
        if not ip or not user or port <= 0:
            return
        try:
            account = {"ip": ip, "port": port, "user": user, "password": ""}
            unlinked = batch_unlinked_borrows(self.bundle, account)
            for parent_code, child_code in sorted(unlinked):
                cleaned = ui_logic.remove_unlinked_relation(
                    self.relations,
                    self.manual_borrows,
                    parent_code,
                    child_code,
                )
                self.relations = cleaned["relations"]
                self.manual_borrows = cleaned["manual_borrows"]
            if unlinked:
                self.bundle["relations"] = self.relations
                self.bundle["manual_borrows"] = self.manual_borrows
                self._sync_relation_item_fields()
            undoable = batch_undoable_borrows(self.bundle, account)
            ui_logic.hydrate_batch_undoable_borrows(self.relations, undoable)
        except Exception:
            pass

    def add_pdf_folder(self) -> None:
        if self._blocked_by_busy():
            return
        path = QFileDialog.getExistingDirectory(self, "选择包含 PDF 的文件夹")
        if path:
            self.add_pdfs([path])

    def add_pdfs(self, paths=None, parent_code: str = "") -> None:
        if self._blocked_by_busy():
            return
        if paths is None:
            paths, _ = QFileDialog.getOpenFileNames(
                self,
                "选择已拆分并重命名的 PDF",
                "",
                "PDF (*.pdf)",
            )
        if not paths:
            return
        collection = ui_logic.collect_pdf_paths(paths)
        pdf_paths = collection["files"]
        ignored_count = int(collection["ignored"] or 0)
        for error in collection["errors"]:
            self.log("文件夹读取失败：%s" % error)
        if not pdf_paths:
            message = "未找到 PDF 文件"
            if ignored_count:
                message += "；已忽略 %d 个文件夹或非 PDF 文件" % ignored_count
            if collection["errors"]:
                message += "；读取失败 %d 个路径" % len(collection["errors"])
            QMessageBox.information(self, "没有可导入的 PDF", message)
            self._set_status(message)
            return

        existing = {
            os.path.normcase(os.path.abspath(item.get("file_path") or ""))
            for item in self.items
            if item.get("file_path")
        }
        added = 0
        duplicate_count = 0
        added_codes: set[str] = set()
        norm_parent = drawing_bundle.normalize_code(parent_code)
        for raw_path in pdf_paths:
            path = os.path.abspath(str(raw_path))
            if os.path.normcase(path) in existing:
                duplicate_count += 1
                continue
            code, name, errors = drawing_bundle.parse_drawing_filename(path)
            kind, machine = drawing_bundle.infer_kind(code)
            relation_type = (
                drawing_bundle.default_link_type(norm_parent, code)
                if norm_parent and kind == "component"
                else ""
            )
            borrow = relation_type == "borrow"
            if kind == "component" and norm_parent.startswith("03."):
                machine = norm_parent
            elif norm_parent and kind == "process_doc" and not machine:
                machine = norm_parent if norm_parent.startswith("03.") else ""
            item = {
                "source": os.path.basename(path),
                "page": 1,
                "file_path": path,
                "code": code,
                "name": (
                    "" if drawing_bundle.is_single_letter_process_code(code) else name
                ),
                "machine": machine,
                "series_product_folder": (
                    drawing_bundle.series_product_folder(machine)
                    if kind == "machine_drawing"
                    else ""
                ),
                "kind": kind,
                "borrow": borrow,
                "borrow_to": norm_parent if borrow else "",
                "parent_code": norm_parent if relation_type == "own" else "",
                "upload_sel": not errors,
                "status": (
                    "文件名不符合"
                    if errors
                    else ("待上传（次级条目）" if borrow else "待上传")
                ),
                "target": "",
                "note": "；".join(errors),
            }
            drawing_bundle.register_fingerprint(item, force=True)
            self.items.append(item)
            existing.add(os.path.normcase(path))
            added += 1
            if code:
                added_codes.add(code)
            if norm_parent and kind == "component":
                self._add_relation(
                    norm_parent,
                    code,
                    link_type=relation_type or None,
                    source="drag",
                    refresh=False,
                )

        if added:
            bundle = self._ensure_bundle_container()
            inferred = drawing_bundle.infer_code_relations(
                bundle,
                child_codes=added_codes,
                log=self.log,
            )
            self.relations = list(bundle["relations"])
            bundle["relations"] = self.relations
            self._sync_relation_item_fields()
            self.bundle_label.setText("手工拖入的 PDF：%d 项" % len(self.items))
            self.refresh_tree()
            message = "已加入 %d 项" % added
            if inferred:
                message += "，按图号自动匹配 %d 条子级关系" % len(inferred)
            if duplicate_count:
                message += "，跳过已存在 %d 项" % duplicate_count
            if ignored_count:
                message += "，忽略 %d 个文件夹或非 PDF 文件" % ignored_count
            if collection["errors"]:
                message += "，%d 个路径读取失败" % len(collection["errors"])
            message += "；标红行可双击修正或点“规范并预检”"
            self._set_status(message)
            self.log(message)
        elif duplicate_count:
            self._set_status("所选 %d 项 PDF 已在上传清单中" % duplicate_count)

    # ------------------------------------------------------------------
    # Tree Slot Handlers (Toggle, Edit, DnD, Delete, Relations)
    # ------------------------------------------------------------------

    def _on_external_files_dropped(
        self, paths: list[str], target_code: str, target_label: str
    ) -> None:
        self.add_pdfs(paths, parent_code=target_code)
        if target_code:
            self.log("拖入的图纸作为 %s 的次级条目" % (target_label or target_code))

    def _on_rows_reparented(self, source_codes: list[str], target_code: str) -> None:
        if self._blocked_by_busy():
            return
        batch_codes = self._batch_codes()
        item_by_code = {
            drawing_bundle.normalize_code(it.get("code")): it
            for it in self.items
            if drawing_bundle.normalize_code(it.get("code"))
        }
        target_ext = self.external_nodes.get(
            drawing_bundle.normalize_code(target_code)
        ) or {}
        changed_codes: list[str] = []
        unchanged_codes: list[str] = []
        for child_code in source_codes:
            if not child_code or child_code == target_code:
                continue
            is_external_child = child_code not in batch_codes
            if is_external_child:
                added_new = self._add_relation(
                    target_code,
                    child_code,
                    link_type="borrow",
                    source="drag",
                    link_only=True,
                    refresh=False,
                )
            else:
                added_new = self._add_relation(
                    target_code,
                    child_code,
                    source="drag",
                    refresh=False,
                )
                if target_ext and child_code in item_by_code:
                    child_item = item_by_code[child_code]
                    ext_name = str(target_ext.get("series_product_name") or "").strip()
                    ext_folder = str(target_ext.get("series_product_folder") or "").strip()
                    if ext_name and not str(child_item.get("series_product_name") or "").strip():
                        child_item["series_product_name"] = ext_name
                    if ext_folder and not str(child_item.get("series_product_folder") or "").strip():
                        child_item["series_product_folder"] = ext_folder
            if added_new:
                changed_codes.append(child_code)
            else:
                unchanged_codes.append(child_code)
        if changed_codes or unchanged_codes:
            self._sync_relation_item_fields()
            if self.bundle is not None:
                self.bundle["relations"] = self.relations
            self.refresh_tree()
            if len(changed_codes) + len(unchanged_codes) == 1:
                child_code = (changed_codes or unchanged_codes)[0]
                msg = "%s：%s ← %s" % (
                    "已建立次级条目" if changed_codes else "关系已存在",
                    target_code,
                    child_code,
                )
            else:
                msg = "已处理 %d 项到父级 %s：新建/移动 %d 项，已存在 %d 项" % (
                    len(changed_codes) + len(unchanged_codes),
                    target_code,
                    len(changed_codes),
                    len(unchanged_codes),
                )
            self._set_status(msg)
            self.log(msg)

    def _on_upload_toggled(self, item: dict, selected: bool) -> None:
        if self._blocked_by_busy():
            return
        item["upload_sel"] = bool(selected)
        self.refresh_tree()

    def _on_upgrade_only_toggled(self, item: dict, upgrade_only: bool) -> None:
        if self._blocked_by_busy():
            return
        if not item.get("existing_original"):
            return
        item["upgrade_only"] = bool(upgrade_only)
        item["upgrade_only_user_set"] = True
        item["upgrade_only_defaulted"] = False
        code = drawing_bundle.normalize_code(item.get("code"))
        if item["upgrade_only"]:
            self._set_status("%s：处理图纸，跳过归属和借用关系" % code)
        else:
            self._set_status("%s：处理图纸后，按上传计划借用" % code)
        self.refresh_tree()

    def _confirmed_pdf_fingerprint(self, item: dict) -> dict | None:
        path = str(item.get("file_path") or "")
        if not path or not os.path.isfile(path):
            return {}
        digest, size = drawing_bundle.compute_fingerprint(path)
        expected_hash = str(item.get("sha256") or "").lower()
        expected_size = item.get("size")
        changed = (
            (expected_hash and expected_hash != digest)
            or (expected_size is not None and str(expected_size) != str(size))
        )
        if changed:
            answer = QMessageBox.question(
                self,
                "PDF 内容已变更",
                "文件与导入时的内容不同：\n%s\n\n确认使用当前 PDF 内容？" % path,
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
            if answer != QMessageBox.StandardButton.Yes:
                return None
        return {
            "sha256": digest,
            "size": size,
            "fingerprint_source": item.get("fingerprint_source") or "import",
        }

    def _migrate_renamed_code(
        self, target_item: dict, old_code: str, new_code: str
    ) -> None:
        if not new_code or not old_code or old_code == new_code:
            return
        for relation in self.relations:
            if drawing_bundle.normalize_code(relation.get("child_code")) == old_code:
                relation["child_code"] = new_code
            if drawing_bundle.normalize_code(relation.get("parent_code")) == old_code:
                relation["parent_code"] = new_code
        for other in self.items:
            if other is target_item:
                continue
            if drawing_bundle.normalize_code(other.get("parent_code")) == old_code:
                other["parent_code"] = new_code
            if drawing_bundle.normalize_code(other.get("borrow_to")) == old_code:
                other["borrow_to"] = new_code

    def _set_series_product_name(self, code: str, name: str) -> None:
        clean_name = str(name or "").strip()
        for item in series_product_items(self.items, code):
            item["series_product_name"] = clean_name

    def _set_machine_part_name(self, code: str, name: str) -> None:
        clean_name = str(name or "").strip()
        for item in series_product_items(self.items, code):
            item["machine_part_name"] = clean_name
            item["machine_part_name_resolved"] = clean_name

    def _on_inline_filename_committed(self, item: dict, value: str) -> None:
        if self._blocked_by_busy():
            return
        text = str(value or "").strip()
        if text.lower().endswith(".pdf"):
            text = text[:-4].rstrip()
        code, name, parse_errors = drawing_bundle.parse_drawing_filename(
            (text or "未命名") + ".pdf"
        )
        if parse_errors:
            QMessageBox.warning(self, "文件名不符合", "；".join(parse_errors))
            return
        old_code = drawing_bundle.normalize_code(item.get("code"))
        old_name = str(item.get("name") or "").strip()
        if code == old_code and name == old_name:
            return
        new_kind, inferred_machine = drawing_bundle.infer_kind(code)
        new_machine = (
            inferred_machine
            if inferred_machine
            else (
                drawing_bundle.normalize_code(item.get("machine"))
                if new_kind == "component"
                else ""
            )
        )
        candidate = dict(item)
        candidate.update(
            code=code,
            name="" if drawing_bundle.is_single_letter_process_code(code) else name,
            kind=new_kind,
            machine=new_machine,
        )
        if new_kind == "machine_drawing":
            candidate["series_product_folder"] = (
                str(item.get("series_product_folder") or "").strip()
                or drawing_bundle.series_product_folder(code)
            )
        elif new_kind == "component":
            candidate["series_product_name"] = ""
            candidate["series_product_folder"] = ""
            candidate["machine_part_name"] = ""
        problems = drawing_bundle.item_problems(candidate, check_content=False)
        if problems:
            QMessageBox.warning(self, "信息不完整", "；".join(problems))
            return
        try:
            fingerprint = self._confirmed_pdf_fingerprint(item)
        except OSError as exc:
            QMessageBox.warning(self, "读取 PDF 失败", str(exc))
            return
        if fingerprint is None:
            return

        self._migrate_renamed_code(item, old_code, code)
        item.update(candidate)
        item.update(fingerprint)
        if self.bundle is not None:
            self.bundle["items"] = self.items
            self.bundle["relations"] = self.relations
        ui_logic.invalidate_item(item, "文件名已原地修改，需重新上传")
        self.refresh_tree()
        msg = "已原地修改文件名：%s" % text
        self._set_status(msg)
        self.log(msg)

    def _on_inline_product_committed(self, code: str, value: str) -> None:
        if self._blocked_by_busy():
            return
        members = series_product_items(self.items, code)
        if not members:
            return
        new_name = str(value or "").strip()
        if all(
            str(item.get("series_product_name") or "").strip() == new_name
            for item in members
        ):
            return
        self._set_series_product_name(code, new_name)
        if self.bundle is not None:
            self.bundle["items"] = self.items
        self.refresh_tree()
        msg = "已保存到当前上传计划：%s · %s" % (
            code,
            new_name or "已清空产品名称",
        )
        self._set_status(msg)
        self.log(msg)

    def _on_inline_machine_part_committed(self, code: str, value: str) -> None:
        if self._blocked_by_busy():
            return
        members = series_product_items(self.items, code)
        if not members:
            return
        new_name = str(value or "").strip()
        if all(
            str(
                item.get("machine_part_name")
                or item.get("machine_part_name_resolved")
                or ""
            ).strip()
            == new_name
            for item in members
        ):
            return
        self._set_machine_part_name(code, new_name)
        for item in members:
            if item.get("status") == ui_logic.ITEM_DONE or item.get("drawing_id"):
                ui_logic.invalidate_item(item, "整机零件名称已修改，需重新上传")
        norm_code = drawing_bundle.normalize_code(code)
        if isinstance(self._last_precheck_info, dict):
            for row in self._last_precheck_info.get("machine_products") or ():
                if (
                    drawing_bundle.normalize_code(row.get("code")) == norm_code
                    and not row.get("machine_part_name_locked")
                    and not row.get("part_exists")
                ):
                    row["effective_machine_part_name"] = new_name
                    if row.get("machine_part_name_required") or not new_name:
                        row["machine_part_name_required"] = not bool(new_name)
        if self.bundle is not None:
            self.bundle["items"] = self.items
        self.refresh_tree()
        msg = "已保存到当前上传计划：%s · 整机零件名称 %s" % (
            code,
            new_name or "已清空",
        )
        self._set_status(msg)
        self.log(msg)

    def _on_inline_series_committed(self, old_path: str, value: str) -> None:
        if self._blocked_by_busy():
            return
        clean_old = str(old_path or "").strip("/")
        target_path = str(value or "").strip().strip("/").replace("\\", "/")
        if not clean_old:
            return
        if not target_path:
            QMessageBox.warning(
                self, "目标系列无效", "请填写上传时要挂载的系列目录路径。"
            )
            return
        if target_path == clean_old:
            return
        for item in self.items:
            folder = str(item.get("series_product_folder") or "").strip("/")
            if folder == clean_old:
                item["series_product_folder"] = target_path
            elif folder.startswith(clean_old + "/"):
                item["series_product_folder"] = target_path + folder[len(clean_old):]
        if self.bundle is not None:
            self.bundle["items"] = self.items
            self.bundle["relations"] = self.relations
        self.refresh_tree()
        action = (
            "已修改上传计划系列；上传时目录必须已存在，"
            "Product 可在既有目录下复用或新建"
        )
        self._set_status(action)
        self.log("%s：%s → %s" % (action, clean_old, target_path))

    def _edit_item(self, item: dict | None = None, product_code: str = "") -> None:
        if self._blocked_by_busy():
            return
        target_item = item
        if target_item is None and product_code:
            target_item = series_product_plan_item(self.items, product_code)
        if target_item is None:
            return

        dialog = EditItemDialog(target_item, self.relations, parent=self)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        data = dialog.result_data()
        if not data or not data.get("changed"):
            return

        old_code = data["old_code"]
        new_code = data["code"]
        old_parent = data["old_parent"]
        new_link_type = data["link_type"]
        new_parent = data["parent_code"]

        self._migrate_renamed_code(target_item, old_code, new_code)
        if old_parent and (not new_link_type or new_parent != old_parent):
            self.relations = [
                rel
                for rel in self.relations
                if not (
                    drawing_bundle.normalize_code(rel.get("parent_code")) == old_parent
                    and drawing_bundle.normalize_code(rel.get("child_code")) == new_code
                )
            ]

        target_item.update(
            code=new_code,
            name=data["name"],
            machine=data["machine"],
            kind=data["kind"],
            borrow=new_link_type == "borrow",
            borrow_to=new_parent if new_link_type == "borrow" else "",
            parent_code=new_parent if new_link_type == "own" else "",
            series_product_name=data["series_product_name"],
            series_product_folder=data["series_product_folder"],
            machine_part_name=data.get("machine_part_name") or "",
        )
        machine_override = data.get("manual_machine_override")
        if machine_override:
            target_item["manual_machine_override"] = dict(machine_override)
        else:
            target_item.pop("manual_machine_override", None)
        if data["kind"] == "machine_drawing":
            if new_code.startswith("03."):
                self._set_series_product_name(
                    new_code, data["series_product_name"]
                )
                self._set_machine_part_name(
                    new_code, data.get("machine_part_name") or ""
                )
        elif (
            data["kind"] == "process_doc"
            and drawing_bundle.normalize_code(data["machine"]).startswith("03.")
        ):
            machine_code = drawing_bundle.normalize_code(data["machine"])
            self._set_series_product_name(
                machine_code, data["series_product_name"]
            )
            self._set_machine_part_name(
                machine_code, data.get("machine_part_name") or ""
            )
        if new_link_type and new_parent:
            self._add_relation(
                new_parent,
                new_code,
                link_type=new_link_type,
                source="manual",
                manual_override=True,
                refresh=False,
            )
        self._sync_relation_item_fields()
        if self.bundle is not None:
            self.bundle["relations"] = self.relations
        target_item["ok"] = bool(target_item.get("code"))
        ui_logic.invalidate_item(target_item, "条目已修改，需重新上传")
        self.refresh_tree()

    def add_relation_dialog(self, parent_code: str = "") -> None:
        if self._blocked_by_busy():
            return
        if not parent_code:
            parent_code = self.tree.selected_code()
        dialog = AddRelationDialog(parent=self, parent_code=parent_code)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        pair = dialog.relation_pair()
        if not pair:
            return
        parent, child = pair
        if not self._add_relation(
            parent,
            child,
            link_type="borrow",
            source="manual",
            manual_override=True,
            link_only=True,
            refresh=False,
        ):
            QMessageBox.information(self, "提示", "该借用关系已在上传计划中。")
        self.refresh_tree()
        self.log("已添加借用计划：%s ← %s" % (parent, child))

    def toggle_selected_relation_type(self, relation: dict | None = None) -> None:
        if self._blocked_by_busy():
            return
        rel = relation if isinstance(relation, dict) else self.tree.selected_relation()
        if rel is None:
            return
        current = str(rel.get("link_type") or "borrow")
        new_type = "borrow" if current == "own" else "own"
        child = drawing_bundle.normalize_code(rel.get("child_code"))
        if new_type == "own":
            self.relations = [
                candidate
                for candidate in self.relations
                if candidate is rel
                or not (
                    drawing_bundle.normalize_code(candidate.get("child_code")) == child
                    and str(candidate.get("link_type") or "") == "own"
                )
            ]
        rel["link_type"] = new_type
        rel["manual_override"] = True
        self._sync_relation_item_fields()
        if self.bundle is not None:
            self.bundle["relations"] = self.relations
        self.refresh_tree()
        self.log(
            "关系类型已手动切换：%s ← %s 设为【%s】"
            % (
                rel.get("parent_code"),
                rel.get("child_code"),
                LINK_TYPE_LABEL.get(new_type, new_type),
            )
        )

    def delete_selected_relation(
        self, relation: dict | None = None, parent_code: str = ""
    ) -> None:
        if self._blocked_by_busy():
            return
        rel = relation if isinstance(relation, dict) else self.tree.selected_relation()
        if rel is not None:
            self._remove_relations([rel])
            self.refresh_tree()
            return
        parent = drawing_bundle.normalize_code(parent_code or self.tree.selected_code())
        if parent:
            removed = [
                candidate
                for candidate in self.relations
                if drawing_bundle.normalize_code(candidate.get("parent_code")) == parent
            ]
            self._remove_relations(removed)
            self.refresh_tree()
            self.log("已删除父级 %s 下的 %d 条关系" % (parent, len(removed)))

    def delete_selected_drawings(self, selected_items: list[dict] | None = None) -> None:
        """Remove selected drawing rows from the upload plan only."""
        if self._blocked_by_busy():
            return
        chosen = (
            selected_items
            if selected_items is not None
            else self.tree.selected_drawing_items()
        )
        if not chosen:
            QMessageBox.information(self, "从列表删除图纸", "请先选中要移除的图纸行。")
            return
        removed_codes = {
            drawing_bundle.normalize_code(item.get("code"))
            for item in chosen
            if drawing_bundle.normalize_code(item.get("code"))
        }
        removed_ids = {id(item) for item in chosen}
        display_count = len(removed_codes) or len(removed_ids)
        answer = QMessageBox.question(
            self,
            "从列表中删除所选图纸",
            "将从当前上传列表移除 %d 项图纸，并清理相关次级/借用关系。\n"
            "仅从列表移除，不改本地 PDF，也不删除 CAXA 远端对象。\n\n"
            "是否继续？" % display_count,
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        cleaned = ui_logic.remove_planned_drawings(
            self.items,
            self.relations,
            self.manual_borrows,
            removed_codes,
        )
        self.items = [
            item for item in cleaned["items"] if id(item) not in removed_ids
        ]
        self.relations = cleaned["relations"]
        self.manual_borrows = cleaned["manual_borrows"]
        remaining_products = ui_logic.machine_product_codes(self.items)
        self._series_product_required_codes.intersection_update(remaining_products)
        if self.bundle is not None:
            self.bundle["items"] = self.items
            self.bundle["relations"] = self.relations
            self.bundle["manual_borrows"] = self.manual_borrows
        self.refresh_tree()
        self._set_status("已从列表移除 %d 项图纸" % display_count)
        self.log(
            "已从上传列表移除 %d 项图纸及关联关系；未修改本地文件或 CAXA"
            % display_count
        )

    # ------------------------------------------------------------------
    # Normalization, Settings & Precheck
    # ------------------------------------------------------------------

    def _build_settings(self) -> dict:
        return ui_logic.snapshot_settings(
            ip=self.ip_edit.text(),
            port=self.port_edit.text(),
            user=self.user_edit.text(),
            password=self.password_edit.text(),
            duplicate_policy=ui_logic.duplicate_policy_value(
                self.duplicate_combo.currentText()
            ),
            start_workflow=self.workflow_check.isChecked(),
            performer=self.performer_edit.text(),
        )

    def _save_settings(self) -> bool:
        if self._password_decrypt_failed:
            QMessageBox.warning(
                self,
                "需要重新输入 CAXA 密码",
                "配置文件中的 CAXA 密码密文无法在当前 Windows 用户下解密"
                "（常见于重装系统或恢复备份）。请重新输入密码后再试。",
            )
            self.password_edit.setFocus()
            return False
        try:
            password = self.password_edit.text()
            latest = config.load()
            latest["caxa_server_ip"] = self.ip_edit.text().strip()
            latest["caxa_server_port"] = self.port_edit.text().strip()
            latest["caxa_user"] = self.user_edit.text().strip()
            latest["start_workflow_after_upload"] = (
                self.workflow_check.isChecked()
            )
            latest["workflow_performer"] = self.performer_edit.text().strip()
            latest["duplicate_policy"] = ui_logic.duplicate_policy_value(
                self.duplicate_combo.currentText()
            )
            latest["caxa_password_enc"] = config._protect(password)
            config.save(latest)
            self.cfg = latest
            return True
        except Exception as exc:
            QMessageBox.critical(
                self, "配置保存失败", "无法保存 CAXA 配置：%s" % exc
            )
            return False

    def save_current_settings(self) -> bool:
        """Persist the current upload-page configuration for query reuse."""
        return self._save_settings()

    def _note_identity(self, settings: dict) -> None:
        key = ui_logic.identity_key(settings)
        if self._last_identity is not None and key != self._last_identity:
            self._last_precheck_info = None
            changed = ui_logic.invalidate_successes(
                self.items, "服务器/账号已变更，需重新上传"
            )
            for relation in self.relations:
                if relation.get("link_status") in ("已借用", "已归属", "已存在"):
                    relation["link_status"] = ""
                    relation["note"] = "服务器/账号已变更，需重新执行"
            if changed:
                self.log(
                    "CAXA 服务器或账号已变更，%d 项原成功状态已失效" % changed
                )
                self.refresh_tree()
        self._last_identity = key

    def current_upgrade_config(self) -> tuple[dict, dict]:
        """Return (settings, workflow_options) configured for single-drawing upgrade."""
        if self._password_decrypt_failed:
            raise ui_logic.SettingsError(
                "配置文件中的 CAXA 密码密文无法在当前 Windows 用户下解密，请先在上传页重新输入密码"
            )
        settings = dict(self._build_settings())
        settings["duplicate_policy"] = "append_iteration"
        return settings, self._workflow_options()

    def handle_upgrade_drawing_request(
        self,
        req: UpgradeDocumentRequest | dict,
        *,
        parent_widget: QWidget | None = None,
        service_provider=None,
        query_settings: dict | None = None,
    ) -> None:
        """Coordinate a single-drawing upgrade request from QtQueryPage."""
        host = parent_widget or self
        if self._closed:
            return
        if self.is_busy():
            QMessageBox.warning(
                host,
                "正在处理",
                "上传页当前有任务在执行，请等待完成后再发起升版。",
            )
            return
        if self._blocked_by_update():
            QMessageBox.warning(
                host,
                "正在更新",
                "正在下载或安装更新，暂时不能开始 CAXA 写入。",
            )
            return
        extra: dict = {}
        if isinstance(req, dict):
            extra = dict(req)
            inner = extra.get("request")
            if isinstance(inner, UpgradeDocumentRequest):
                req_obj = inner
            else:
                req_obj = UpgradeDocumentRequest(
                    part_id=int(
                        extra.get("target_part_id") or extra.get("part_id") or 0
                    ),
                    part_code=str(
                        extra.get("part_code") or extra.get("target_code") or ""
                    ),
                    part_name=str(
                        extra.get("part_name") or extra.get("target_name") or ""
                    ),
                    document=dict(
                        extra.get("current_document")
                        or extra.get("document")
                        or {}
                    ),
                    series_product_name=str(
                        extra.get("series_product_name") or ""
                    ),
                    series_product_folder=str(
                        extra.get("series_product_folder") or ""
                    ),
                )
        elif isinstance(req, UpgradeDocumentRequest):
            req_obj = req
        else:
            return
        doc = dict(req_obj.document or {})
        if (
            int(req_obj.part_id or 0) <= 0
            or int(doc.get("object_id") or 0) <= 0
            or int(doc.get("class_id") or 0) not in (1002, 1003)
            or not drawing_bundle.normalize_code(req_obj.part_code)
        ):
            QMessageBox.warning(host, "无法升版", "缺少有效的零件或文档对象。")
            return
        try:
            settings, wf_options = self.current_upgrade_config()
        except ui_logic.SettingsError as exc:
            QMessageBox.warning(
                host,
                "上传页配置不完整",
                "%s\n请先在上传页填写完整的 CAXA 服务器与账号配置。" % exc,
            )
            return
        if isinstance(query_settings, dict):
            q_ip = str(
                query_settings.get("server_ip") or query_settings.get("ip") or ""
            ).strip()
            q_port_raw = query_settings.get("server_port")
            if q_port_raw is None or q_port_raw == "":
                q_port_raw = query_settings.get("port")
            try:
                q_port = int(q_port_raw or 0)
            except (TypeError, ValueError):
                q_port = 0
            if q_ip and (
                q_ip.casefold() != str(settings.get("ip") or "").strip().casefold()
                or (q_port > 0 and q_port != int(settings.get("port") or 0))
            ):
                QMessageBox.warning(
                    host,
                    "CAXA 服务器或端口不同",
                    "请让查询页和上传页连接同一 CAXA 服务器及端口，再为所选文档升版。",
                )
                return

        part_code = drawing_bundle.normalize_code(req_obj.part_code)
        is_process = query_logic.is_process_document(doc)
        if is_process:
            doc_code = drawing_bundle.normalize_code(
                doc.get("draw_no") or doc.get("name")
            )
            _k, inferred_machine = drawing_bundle.infer_kind(doc_code)
            target_code = str(
                extra.get("target_code")
                or (doc_code if drawing_bundle.is_valid_code(doc_code) else part_code)
            )
            target_kind = str(extra.get("target_kind") or "process_doc")
            target_machine = str(
                extra.get("target_machine") or part_code or inferred_machine or ""
            )
        else:
            target_code = str(extra.get("target_code") or part_code)
            inferred_kind, inferred_machine = drawing_bundle.infer_kind(part_code)
            target_kind = str(extra.get("target_kind") or inferred_kind)
            if target_kind not in drawing_bundle.ITEM_KINDS:
                target_kind = "component"
            target_machine = str(
                extra.get("target_machine")
                or (inferred_machine if target_kind != "component" else "")
                or ""
            )
        doc_filename = str(doc.get("file_name") or doc.get("name") or "").strip()
        target_filename = str(
            extra.get("target_filename")
            or (doc_filename if doc_filename.lower().endswith(".pdf") else "")
        )

        local_pdf, _ = QFileDialog.getOpenFileName(
            host,
            "选择用于升版 %s 的本地 PDF 图纸" % target_code,
            "",
            "PDF (*.pdf)",
        )
        if not local_pdf:
            return
        dlg = QtUpgradeDrawingDialog(
            host,
            target_code=target_code,
            target_name=str(
                extra.get("target_name") or req_obj.part_name or ""
            ).strip(),
            target_kind=target_kind,
            target_machine=target_machine,
            target_filename=target_filename,
            series_product_name=str(req_obj.series_product_name or "").strip(),
            series_product_folder=str(req_obj.series_product_folder or "").strip(),
            local_pdf_path=local_pdf,
            upload_settings=settings,
            service_provider=service_provider,
            query_settings=query_settings,
            current_document=doc,
            target_part_id=int(req_obj.part_id),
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
        self._launch_single_upgrade(
            snapshot, settings, wf_options, item, host_widget=host
        )

    def _launch_single_upgrade(
        self,
        snapshot: dict,
        settings: dict,
        wf_options: dict,
        item: dict,
        *,
        host_widget: QWidget | None = None,
    ) -> None:
        host = host_widget or self
        code = str(item.get("code") or "")
        self.set_busy(True)
        self.log(
            "从图纸查询发起单图升版：%s（%s）"
            % (code, item.get("target") or item.get("source") or "")
        )
        self._set_status("正在升版 %s…" % code)

        def worker():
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
                log=self.log,
                force_new_task=True,
                auto_confirm="append_iteration",
            )

        def done(result: dict) -> None:
            if self._closed:
                return
            self.set_busy(False)
            summary = ui_logic.summary_message(result)
            if result.get("ok"):
                self._set_status("升版完成：%s" % code)
                QMessageBox.information(host, "升版完成", summary)
            else:
                self._set_status("升版未全部成功：%s" % code)
                QMessageBox.warning(host, "升版结果（需人工确认）", summary)
            folder = str(item.get("series_product_folder") or "").strip()
            self._emit_caxa_write_completed(
                codes=[code],
                folder_paths=[folder] if folder else None,
                reason="single_upgrade",
            )

        def error(exc: Exception) -> None:
            if self._closed:
                return
            self.set_busy(False)
            self.log(
                "单图升版失败 %s：%s: %s" % (code, type(exc).__name__, exc)
            )
            self._set_status("升版失败：%s" % exc)
            QMessageBox.critical(
                host, "升版失败", "%s: %s" % (type(exc).__name__, exc)
            )

        run_in_daemon(
            worker,
            on_result=done,
            on_error=error,
            parent=self,
            name="caxa-qt-single-upgrade",
        )

    def _emit_caxa_write_completed(
        self,
        *,
        codes: list[str] | None = None,
        parent_codes: list[str] | None = None,
        folder_paths: list[str] | None = None,
        reason: str = "",
    ) -> None:
        clean_codes = list(
            dict.fromkeys(
                drawing_bundle.normalize_code(c)
                for c in (codes or [])
                if drawing_bundle.normalize_code(c)
            )
        )
        clean_parents = list(
            dict.fromkeys(
                drawing_bundle.normalize_code(c)
                for c in (parent_codes or [])
                if drawing_bundle.normalize_code(c)
            )
        )
        clean_folders = list(
            dict.fromkeys(str(p or "").strip() for p in (folder_paths or []) if str(p or "").strip())
        )
        if not clean_codes and not clean_parents and not clean_folders:
            return
        self.caxaWriteCompleted.emit(
            {
                "codes": clean_codes,
                "parent_codes": clean_parents,
                "folder_paths": clean_folders,
                "reason": reason,
            }
        )

    def _workflow_options(self) -> dict:
        return {
            "template_id": int(self.cfg.get("workflow_template_id", 1)),
            "template_instance_id": int(
                self.cfg.get("workflow_template_instance_id", 31)
            ),
            "process_def_id": str(self.cfg.get("workflow_process_def_id", "2")),
            "activity_def_id": str(self.cfg.get("workflow_activity_def_id", "4")),
            "default_performer": str(self.cfg.get("workflow_performer") or ""),
        }

    def normalize_filenames(self, show_feedback: bool = True) -> dict:
        if self._blocked_by_busy():
            return {"updated": 0, "skipped": 0, "errors": []}
        if not self.items:
            if show_feedback:
                QMessageBox.information(self, "提示", "当前列表中没有图纸条目")
            return {"updated": 0, "skipped": 0, "errors": []}

        updated_count = 0
        skipped_errors: list[str] = []
        updates = []
        code_mapping: dict[str, str] = {}
        for item in self.items:
            file_path = str(item.get("file_path") or "")
            if not file_path or not os.path.isfile(file_path):
                continue
            fields, errors = ui_logic.normalized_filename_fields(item, file_path)
            if errors:
                skipped_errors.append(
                    "%s：%s" % (os.path.basename(file_path), "；".join(errors))
                )
                continue
            try:
                fingerprint = self._confirmed_pdf_fingerprint(item)
            except OSError as exc:
                skipped_errors.append(
                    "%s：读取 PDF 失败（%s）" % (os.path.basename(file_path), exc)
                )
                continue
            if fingerprint is None:
                skipped_errors.append(
                    "%s：PDF 内容变更尚未确认" % os.path.basename(file_path)
                )
                continue
            code = fields["code"]
            old_code = drawing_bundle.normalize_code(item.get("code"))
            if old_code and old_code != code:
                code_mapping[old_code] = code
            updates.append(
                (
                    item,
                    old_code,
                    str(item.get("kind") or ""),
                    drawing_bundle.normalize_code(item.get("machine")),
                    fields,
                    fingerprint,
                )
            )

        ui_logic.rekey_planned_codes(
            self.items,
            self.relations,
            self.manual_borrows,
            code_mapping,
        )
        for item, _old_code, old_kind, old_machine, fields, fingerprint in updates:
            content_changed = bool(
                item.get("sha256")
                and fingerprint.get("sha256")
                and str(item["sha256"]).lower() != fingerprint["sha256"]
            )
            item.update(fields)
            item.pop("manual_machine_override", None)
            if fields["kind"] == "machine_drawing":
                item["series_product_folder"] = (
                    str(item.get("series_product_folder") or "").strip()
                    or drawing_bundle.series_product_folder(fields["code"])
                )
            elif fields["kind"] == "component":
                item["series_product_name"] = ""
                item["series_product_folder"] = ""
            item.update(fingerprint)
            item["filename_error"] = ""
            item["note"] = ""
            if item.get("status") == "文件名不符合":
                item["upload_sel"] = True
                item["status"] = (
                    "待上传（次级条目）" if item.get("borrow") else "待上传"
                )
            elif content_changed or (
                _old_code,
                old_kind,
                old_machine,
            ) != (
                fields["code"],
                fields["kind"],
                fields["machine"],
            ):
                ui_logic.invalidate_item(item, "文件名已规范化，需重新上传")
            updated_count += 1

        self._series_product_required_codes.clear()
        if self.bundle is not None:
            self.bundle["items"] = self.items
            self.bundle["relations"] = self.relations
            self.bundle["manual_borrows"] = self.manual_borrows
        self.refresh_tree()
        msg = (
            "已按文件名补全 %d 项；上传时按规范目标名提交，源文件不改名"
            % updated_count
        )
        if skipped_errors:
            msg += "；另有 %d 项需人工双击修正：\n%s" % (
                len(skipped_errors),
                "\n".join(skipped_errors[:8]),
            )
            if show_feedback:
                QMessageBox.warning(self, "文件名规范化结果", msg)
            else:
                self._set_status(msg)
                self.log(msg)
        else:
            self._set_status(msg)
            self.log(msg)
        return {
            "updated": updated_count,
            "skipped": len(skipped_errors),
            "errors": skipped_errors,
        }

    def normalize_and_precheck(self) -> None:
        if self._blocked_by_busy() or self._blocked_by_update():
            return
        if not self.items:
            if self._manual_only_borrow_relations():
                self._set_status(
                    "当前只有借用关系计划，无需图纸规范或预检；"
                    "点击“开始上传”只写入关系。"
                )
                return
            QMessageBox.information(self, "提示", "当前列表中没有图纸条目")
            return
        self.tree.commit_inline_edit()
        result = self.normalize_filenames(show_feedback=False)
        message = "文件名规范完成：更新 %d 项" % result["updated"]
        if result["skipped"]:
            message += "，需人工修正 %d 项" % result["skipped"]
        message += "；继续执行本地检查与 CAXA 预检"
        self._set_status(message)
        self.log(message)
        self.check_bundle()

    def check_bundle(self) -> None:
        if self._blocked_by_busy() or self._blocked_by_update():
            return
        if not self.bundle:
            QMessageBox.warning(self, "提示", "请先打开上传包或添加 PDF")
            return
        self.tree.commit_inline_edit()
        self._ensure_batch_id()
        snapshot = ui_logic.snapshot_manifest(self.bundle)
        result = preview_bundle(snapshot)
        summary_line = (
            "总项 %(items)d，选择 %(selected)d，文件缺失 %(missing_files)d，"
            "命名/字段异常 %(invalid_names)d，内容校验失败 %(fingerprint_errors)d"
            % result
        )
        self._set_status(summary_line)
        if not result["ready"]:
            details = list(result.get("invalid_details") or [])[:8]
            details += list(result.get("fingerprint_details") or [])[:8]
            details += [
                issue["message"] for issue in result.get("relation_issues") or []
            ][:8]
            QMessageBox.warning(
                self,
                "本地检查未通过",
                summary_line
                + ("\n\n" + "\n".join(details) if details else "")
                + "\n\n可双击行修正，或点击「规范并预检」。",
            )
            return
        has_machine = bool(collect_machine_targets(self.items))
        if not self.relations and not has_machine:
            self._set_status(
                "本地检查通过；没有关系或02/03工艺目标，无需连接 CAXA 预检"
            )
            return
        try:
            settings = self._build_settings()
        except ui_logic.SettingsError as exc:
            QMessageBox.warning(self, "检查上传包", str(exc))
            return
        self._note_identity(settings)
        if not self._save_settings():
            return

        self.set_busy(True)
        self._set_status("正在连接 CAXA 预检图号层级与03整机所属产品…")
        run_in_daemon(
            lambda: precheck_with_caxa(
                snapshot, ui_logic.account_from(settings), log=self.log
            ),
            on_result=lambda info: self._on_precheck_done(snapshot, info),
            on_error=lambda exc: self._on_task_error(
                "预检失败 %s: %s" % (type(exc).__name__, exc)
            ),
            parent=self,
            name="caxa-qt-precheck",
        )

    def _on_precheck_done(self, snapshot: dict, info: dict) -> None:
        if self._closed:
            return
        self._last_precheck_info = dict(info) if isinstance(info, dict) else {}
        if hasattr(self, "side_design_tree"):
            self.side_design_tree.apply_precheck_info(self._last_precheck_info)
        ui_logic.apply_precheck_items(self.items, snapshot)
        ui_logic.apply_relation_result(self.relations, snapshot)
        self.set_busy(False)

        products = list(info.get("machine_products") or [])
        existing_products = sum(1 for row in products if row["exists"])
        missing_products = len(products) - existing_products
        missing_parts = list(info.get("missing_product_parts") or [])
        machine_part_name_fills = [
            row for row in products if row.get("part_name_will_update")
        ]
        machine_part_name_missing = [
            row
            for row in products
            if row.get("machine_part_name_required")
        ]
        missing_process_parts = list(info.get("missing_process_parts") or [])
        process_parts_will_create = list(
            info.get("process_parts_will_create") or []
        )
        duplicate_process_parts = list(
            info.get("duplicate_process_parts") or []
        )
        missing_folders = [
            row for row in products if not row.get("folder_exists", True)
        ]
        existing_originals = list(info.get("existing_original_items") or [])
        only_upgrade_count = int(info.get("only_upgrade_count") or 0)
        borrow_after_upgrade_count = int(
            info.get("borrow_after_upgrade_count") or 0
        )
        missing_borrow_positions = list(
            info.get("missing_borrow_positions") or []
        )
        duplicate_parts = list(info.get("duplicate_existing_parts") or [])
        planned_parents = list(
            info.get("planned_parent_items")
            or ui_logic.relation_parent_preview_by_code(
                self.items, self.relations
            ).values()
        )
        planned_parent_warnings = list(
            info.get("planned_parent_warnings")
            or [row for row in planned_parents if row.get("warnings")]
        )
        missing_names = [
            row
            for row in products
            if row.get("requires_product_name", not row["exists"])
            and not str(row.get("requested_name") or "").strip()
        ]
        self._series_product_required_codes = {
            drawing_bundle.normalize_code(row.get("code"))
            for row in products
            if row.get("requires_product_name", not row["exists"])
            and drawing_bundle.normalize_code(row.get("code"))
        }
        self.refresh_tree()
        if missing_names:
            self.tree.select_machine_code(missing_names[0]["code"])
        elif machine_part_name_missing:
            self.tree.select_machine_code(
                machine_part_name_missing[0]["code"],
                target="machine",
            )

        product_text = ""
        if products:
            product_text = (
                "；03整机产品已有 %d 个，待新建 %d 个，"
                "缺少整机零件 %d 个，缺少系列目录 %d 个"
                % (
                    existing_products,
                    missing_products,
                    len(missing_parts),
                    len(missing_folders),
                )
            )
        if missing_process_parts:
            product_text += "，缺少 02 半成品零件 %d 个" % len(
                missing_process_parts
            )
        if process_parts_will_create:
            product_text += "；02半成品叶子待创建 %d 个" % len(
                process_parts_will_create
            )
        self._set_status(
            "预检完成：已有原件 %d 个（不借用 %d，按计划借用 %d），"
            "共 %d 条关系（归属 %d，借用 %d）；"
            "预计上级提醒 %d 条%s"
            % (
                len(existing_originals),
                only_upgrade_count,
                borrow_after_upgrade_count,
                info["checked_relations"],
                info["own_count"],
                info["borrow_count"],
                len(planned_parent_warnings),
                product_text,
            )
        )

        planned_parent_detail = ""
        if planned_parents:
            planned_parent_detail = (
                "\n\n预计挂接上级（上传前请核对这些关系）：\n"
                + "\n".join(
                    ui_logic.relation_parent_preview_lines(
                        planned_parents, limit=40
                    )
                )
            )
            if len(planned_parents) > 40:
                planned_parent_detail += "\n…另有 %d 项可在层级树查看" % (
                    len(planned_parents) - 40
                )

        product_detail = ""
        if missing_products:
            product_detail = (
                "\n\n有 %d 个03整机所属产品尚不存在。"
                "请双击上传清单中对应的系列产品行填写各自的系列产品名称；"
                "上传时会以整机图号为产品代号创建。" % missing_products
            )
        part_detail = ""
        if missing_parts:
            part_detail = (
                "\n\n以下 03 整机的产品已存在，上传时会自动创建缺少的整机零件：\n"
                + "\n".join(
                    "%s%s"
                    % (
                        row.get("code") or "",
                        (
                            "（整机零件名称：%s）"
                            % row.get("requested_machine_part_name")
                            if row.get("requested_machine_part_name")
                            else "（未提供整机零件名称）"
                        ),
                    )
                    for row in missing_parts[:20]
                )
            )
        if machine_part_name_fills:
            part_detail += (
                "\n\n以下已有 03 整机零件名称为空，上传时会补写名称：\n"
                + "\n".join(
                    "%s → %s"
                    % (
                        row.get("code") or "",
                        row.get("requested_machine_part_name") or "",
                    )
                    for row in machine_part_name_fills[:20]
                )
            )
        if machine_part_name_missing:
            part_detail += (
                "\n\n以下 03 整机在预检时无法从已有整机零件或整机图推断出"
                "整机零件名称，已标记为必填；请双击对应的整机零件行填写：\n"
                + "\n".join(
                    str(row.get("code") or "")
                    for row in machine_part_name_missing[:20]
                )
            )
        process_detail = ""
        if missing_process_parts:
            process_detail = (
                "\n\n以下02半成品的既有分组或根产品不满足规则，"
                "上传已阻止。助手只允许创建已存在 02.x 分组下的叶子层级：\n"
                + "\n".join(
                    "%s（%s）"
                    % (
                        row.get("code") or "",
                        row.get("blocked_reason") or "不能自动建立",
                    )
                    for row in missing_process_parts[:20]
                )
            )
        process_create_detail = ""
        if process_parts_will_create:
            process_create_detail = (
                "\n\n以下 02 半成品零件会自动建在现有的最近上级零件下：\n"
                + "\n".join(
                    "%s（上级 %s）"
                    % (row.get("code") or "", row.get("parent_code") or "")
                    for row in process_parts_will_create[:20]
                )
            )
        folder_detail = ""
        if missing_folders:
            folder_detail = (
                "\n\n以下系列产品目录在 CAXA 中不存在，"
                "上传已阻止；请先在 CAXA 设计树中建立或修正：\n"
                + "\n".join(
                    "%s → %s" % (row.get("code"), row.get("folder") or "")
                    for row in missing_folders[:20]
                )
            )
        missing_links = list(info.get("missing_link_children") or [])
        link_detail = ""
        if missing_links:
            link_detail = (
                "\n\n以下手工借用子项在 CAXA 中不存在，将跳过并报错：\n"
                + "\n".join(missing_links[:20])
            )
        original_detail = ""
        existing_relations = list(info.get("existing_relation_items") or [])
        borrow_conversions = list(info.get("borrow_conversion_codes") or [])
        if existing_relations:
            original_detail = (
                "\n\n以下图号在 CAXA 中已有关系，"
                "预检将保留现有关系并只追加版次：\n"
                + "\n".join(
                    "%s ← %s（已有%s关系）"
                    % (
                        row.get("parent_code") or "",
                        row.get("code") or "",
                        "归属" if row.get("link_type") == "own" else "借用",
                    )
                    for row in existing_relations[:20]
                )
            )
        if borrow_conversions:
            original_detail += (
                "\n\n以下图号在 CAXA 中已有原件，"
                "但当前父级下未确认到同一条关系；"
                "预检将计划归属改为借用，可在「只升版」列调整：\n"
                + "\n".join(borrow_conversions[:20])
            )
        borrow_position_detail = ""
        if missing_borrow_positions:
            borrow_position_detail = (
                "\n\n以下已有原件选择了「按计划借用」，"
                "但没有设置借用父级，上传已阻止：\n"
                + "\n".join(missing_borrow_positions[:20])
            )
        duplicate_part_detail = ""
        if duplicate_parts:
            duplicate_part_detail = (
                "\n\n以下图号的原件查询结果不一致。"
                "请在 CAXA 设计树中检查重复显示的挂接及借用属性：\n"
                + "\n".join(duplicate_parts[:20])
            )
        if duplicate_process_parts:
            duplicate_part_detail += (
                "\n\n以下 02 半成品或其上级的原件无法确认，或存在多个归属挂接。"
                "请在 CAXA 设计树中检查后重试：\n"
                + "\n".join(
                    "%s（上级 %s）"
                    % (row.get("code") or "", row.get("parent_code") or "")
                    for row in duplicate_process_parts[:20]
                )
            )

        message = (
            "共 %d 条关系：归属子件 %d 条，借用 %d 条。\n"
            "可在层级树中双击或右键关系行进行人工勘误切换。"
            + planned_parent_detail
            + product_detail
            + part_detail
            + process_detail
            + process_create_detail
            + folder_detail
            + link_detail
            + original_detail
            + borrow_position_detail
            + duplicate_part_detail
        ) % (
            info["checked_relations"],
            info["own_count"],
            info["borrow_count"],
        )
        if (
            missing_names
            or missing_parts
            or missing_process_parts
            or missing_links
            or missing_folders
            or missing_borrow_positions
            or duplicate_parts
            or planned_parent_warnings
            or machine_part_name_missing
        ):
            QMessageBox.warning(self, "CAXA 预检需要处理", message)
        else:
            QMessageBox.information(self, "CAXA 设计树预检完成", message)

    # ------------------------------------------------------------------
    # Upload, Workflow Only, Manual Borrow, Undo Batch Borrow
    # ------------------------------------------------------------------

    def start_upload(self, force_new_task: bool = False) -> None:
        if self.busy:
            self._set_status("当前任务仍在进行，请等待完成")
            return
        if self._blocked_by_update():
            return
        if not self.bundle:
            QMessageBox.warning(self, "提示", "请先打开上传包")
            return
        try:
            settings = self._build_settings()
        except ui_logic.SettingsError as exc:
            QMessageBox.warning(self, "提示", str(exc))
            return
        self._note_identity(settings)
        self.tree.commit_inline_edit()

        selected_items = [
            item
            for item in self.items
            if bool(item.get("upload_sel", True))
            and drawing_bundle.normalize_code(item.get("code"))
        ]
        if not selected_items and self._manual_only_borrow_relations():
            self.start_manual_borrow()
            return

        required_missing = sorted(
            code
            for code in self._series_product_required_codes
            if (
                any(
                    item.get("upload_sel", True)
                    for item in series_product_items(self.items, code)
                )
                and not str(
                    (series_product_plan_item(self.items, code) or {}).get(
                        "series_product_name"
                    )
                    or ""
                ).strip()
            )
        )
        if required_missing:
            self.tree.select_machine_code(required_missing[0])
            self.tree.setFocus()
            QMessageBox.warning(
                self,
                "缺少系列产品名称",
                "以下03整机产品不存在，请双击清单中对应的系列产品行填写名称：\n"
                + "\n".join(required_missing[:20]),
            )
            return

        required_machine_part_names = sorted(
            target["machine"]
            for target in collect_machine_targets(selected_items)
            if target.get("family") == "03"
            and not str(target.get("machine_part_name") or "").strip()
            and any(
                bool(member.get("machine_part_name_required"))
                for member in target.get("members") or ()
            )
        )
        if required_machine_part_names:
            self.tree.select_machine_code(
                required_machine_part_names[0],
                target="machine",
            )
            self.tree.setFocus()
            QMessageBox.warning(
                self,
                "缺少整机零件名称",
                "以下03整机在预检时未能推断出整机零件名称，该项为必填。"
                "请双击对应的整机零件行填写名称后重试：\n"
                + "\n".join(required_machine_part_names[:20]),
            )
            return

        self._ensure_batch_id()
        snapshot = ui_logic.snapshot_manifest(self.bundle)
        if force_new_task:
            snapshot["force_new_task"] = True
        preview = preview_bundle(snapshot)
        if not preview["ready"]:
            details = list(preview.get("invalid_details") or [])[:8]
            details += list(preview.get("fingerprint_details") or [])[:8]
            details += [
                issue["message"] for issue in preview.get("relation_issues") or []
            ][:8]
            QMessageBox.critical(
                self,
                "检查未通过",
                "上传包内没有选中的图纸，或存在缺失 PDF/字段/内容校验异常。\n"
                + ("\n".join(details) if details else "")
                + "\n可点击「规范并预检」或双击行修正。",
            )
            return

        if settings["start_workflow"]:
            answer = QMessageBox.question(
                self,
                "确认发起流程",
                "图纸上传完成后将立即发起“审核打印”流程，审核人：%s。\n"
                "本批任一项上传失败、关系未成功或结果待核实时不会发起流程。是否继续？"
                % settings["performer"],
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
            if answer != QMessageBox.StandardButton.Yes:
                return

        if not self._save_settings():
            return
        options = self._workflow_options()
        bundle_dir = str(self.manifest_path.parent) if self.manifest_path else ""
        self._launch_upload_worker(
            snapshot,
            settings,
            options,
            bundle_dir,
            verify_anchors=True,
        )

    def start_workflow_only(self) -> None:
        if self.busy:
            self._set_status("当前任务仍在进行，请等待完成")
            return
        if self._blocked_by_update():
            return
        if not self.bundle:
            QMessageBox.warning(self, "提示", "请先打开包含已上传图纸的上传包")
            return
        selected = [
            item
            for item in self.items
            if bool(item.get("upload_sel", True))
            and drawing_bundle.normalize_code(item.get("code"))
        ]
        if not selected:
            QMessageBox.warning(self, "提示", "请先勾选要发起流程的图纸")
            return
        try:
            settings = self._build_settings()
        except ui_logic.SettingsError as exc:
            QMessageBox.warning(self, "提示", str(exc))
            return
        self._note_identity(settings)
        answer = QMessageBox.question(
            self,
            "单独发起流程",
            "将为当前勾选的 %d 项图纸发起“审核打印”流程，审核人：%s。\n"
            "本操作只使用本机已确认成功的上传记录，不会重新上传 PDF；"
            "若图纸上传尚未确认，或 CAXA 中缺少当前计划关系，将停止发起。\n\n"
            "是否继续？" % (len(selected), settings["performer"]),
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        settings = dict(settings)
        settings["start_workflow"] = True
        if not self._save_settings():
            return
        options = self._workflow_options()
        options["workflow_only"] = True
        self._ensure_batch_id()
        snapshot = ui_logic.snapshot_manifest(self.bundle)
        bundle_dir = str(self.manifest_path.parent) if self.manifest_path else ""
        self._launch_upload_worker(
            snapshot,
            settings,
            options,
            bundle_dir,
            status_text="发起流程中…",
        )

    def _launch_upload_worker(
        self,
        snapshot: dict,
        settings: dict,
        options: dict,
        bundle_dir: str,
        *,
        status_text: str = "上传中…",
        verify_anchors: bool = False,
    ) -> None:
        anchor_bundle = None
        if verify_anchors and hasattr(self, "side_design_tree"):
            query_settings = ui_logic.query_connection_settings(settings)
            try:
                anchor_bundle = (
                    self.side_design_tree.prepare_upload_anchor_verification(
                        query_settings,
                        self._last_precheck_info,
                    )
                )
            except Exception as exc:
                QMessageBox.warning(
                    self,
                    "上传锚点复核准备失败",
                    "%s: %s" % (type(exc).__name__, exc),
                )
                return
        self.set_busy(True)
        self._set_status(status_text)

        def worker(emit_progress):
            if anchor_bundle is not None:
                service, locator, requests = anchor_bundle
                if requests:
                    service.connect(query_settings)
                    verification = (
                        self.side_design_tree.verify_upload_anchor_requests(
                            service,
                            locator,
                            requests,
                        )
                    )
                    if not verification["ok"]:
                        raise RuntimeError(
                            "上传锚点复核失败："
                            + "；".join(verification["errors"])
                        )
            return upload_bundle(
                snapshot,
                ui_logic.account_from(settings),
                on_duplicate=settings["duplicate_policy"],
                borrow_missing=True,
                start_workflow=settings["start_workflow"],
                workflow_only=bool(options.get("workflow_only")),
                workflow_template_id=options["template_id"],
                workflow_template_instance_id=options["template_instance_id"],
                workflow_process_def_id=options["process_def_id"],
                workflow_activity_def_id=options["activity_def_id"],
                performer_name=(
                    settings["performer"] or options.get("default_performer") or ""
                ),
                log=self.log,
                progress=lambda done, total, text: emit_progress(done, total, text),
                force_new_task=bool(snapshot.get("force_new_task")),
                auto_confirm=ui_logic.should_auto_confirm(
                    settings["duplicate_policy"]
                ),
                bundle_path=bundle_dir,
            )

        def on_progress(payload) -> None:
            if self._closed:
                return
            if isinstance(payload, tuple) and len(payload) == 3:
                done, total, text = payload
                self._set_status("%s (%d/%d)" % (text, done, total))
                if isinstance(total, int) and total > 0:
                    self.progress_bar.setRange(0, total)
                    self.progress_bar.setValue(min(int(done), total))

        run_in_daemon(
            worker,
            on_result=lambda result: self._on_upload_done(
                snapshot, result, settings, bool(options.get("workflow_only"))
            ),
            on_error=lambda exc: self._on_task_error(
                "%s: %s" % (type(exc).__name__, exc)
            ),
            on_progress=on_progress,
            pass_progress=True,
            parent=self,
            name="caxa-qt-upload",
        )

    def _on_upload_done(
        self, snapshot: dict, result: dict, task_settings: dict, workflow_only: bool
    ) -> None:
        if self._closed:
            return
        try:
            identity_now = ui_logic.identity_key(self._build_settings())
        except Exception:
            identity_now = None
        same_identity = (
            identity_now is None
            or identity_now == ui_logic.identity_key(task_settings)
        )
        if same_identity:
            ui_logic.apply_upload_result(self.items, snapshot)
            ui_logic.apply_relation_result(self.relations, snapshot)
            if not workflow_only and result.get("task_id"):
                completed_codes = {
                    drawing_bundle.normalize_code(row.get("code"))
                    for row in result.get("results") or []
                    if row.get("status") == ui_logic.ITEM_DONE
                }
                origin = {
                    "task_id": result["task_id"],
                    "server": task_settings["ip"],
                    "port": task_settings["port"],
                    "login_user": task_settings["user"],
                    "digest": content_digest(snapshot, task_settings),
                }
                for item in self.items:
                    if drawing_bundle.normalize_code(item.get("code")) in completed_codes:
                        item["_upload_origin"] = origin
        else:
            ui_logic.invalidate_successes(
                self.items, "上传期间账号/服务器已变更，结果未合并"
            )
        self._last_result = result
        self.set_busy(False)
        self.refresh_tree()

        if same_identity and not workflow_only:
            written_codes = [
                str(row.get("code") or "")
                for row in result.get("rows") or []
                if row.get("status") in (ui_logic.ITEM_DONE, "已上传")
            ]
            written_parents = [
                str(row.get("parent_code") or "")
                for row in result.get("borrow_rows") or []
                if row.get("status") in ("已借用", "已归属")
            ]
            written_children = [
                str(row.get("child_code") or "")
                for row in result.get("borrow_rows") or []
                if row.get("status") in ("已借用", "已归属")
            ]
            folder_paths = [
                str(it.get("series_product_folder") or "")
                for it in self.items
                if str(it.get("series_product_folder") or "").strip()
            ]
            self._emit_caxa_write_completed(
                codes=written_codes + written_children,
                parent_codes=written_parents,
                folder_paths=folder_paths,
                reason="upload",
            )

        summary = ui_logic.summary_message(result)
        if result.get("ok"):
            self._set_status("完成")
            QMessageBox.information(self, "上传结果", summary)
        else:
            self._set_status("上传未全部成功")
            QMessageBox.warning(self, "上传结果（需人工确认）", summary)

        if result.get("duplicate") and not workflow_only:
            answer = QMessageBox.question(
                self,
                "相同批次已完成",
                summary
                + "\n\n是否作为“新任务”重新提交一次？\n"
                "（内容或账号变化会自动视为新任务；重传会新建版次）",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
            if answer == QMessageBox.StandardButton.Yes:
                self.start_upload(force_new_task=True)

    def start_manual_borrow(self) -> None:
        if self._blocked_by_busy() or self._blocked_by_update():
            return
        self._ensure_batch_id()
        snapshot = ui_logic.snapshot_manifest(self.bundle)
        batch_codes = self._batch_codes()
        existing_only = [
            relation
            for relation in snapshot.get("relations") or []
            if drawing_bundle.normalize_code(relation.get("child_code"))
            not in batch_codes
            or relation.get("source") == "manual"
        ]
        if not self.manual_borrows and not existing_only:
            QMessageBox.warning(self, "提示", "请先添加借用计划")
            return
        try:
            settings = self._build_settings()
        except ui_logic.SettingsError as exc:
            QMessageBox.warning(self, "提示", str(exc))
            return
        self._note_identity(settings)
        if not self._save_settings():
            return

        self.set_busy(True)
        self._set_status("执行手动借用…")
        run_in_daemon(
            lambda: apply_manual_borrows(
                snapshot, ui_logic.account_from(settings), log=self.log
            ),
            on_result=lambda result: self._on_manual_done(snapshot, result),
            on_error=lambda exc: self._on_task_error(
                "%s: %s" % (type(exc).__name__, exc)
            ),
            parent=self,
            name="caxa-qt-manual-borrow",
        )

    def _on_manual_done(self, snapshot: dict, result: dict) -> None:
        if self._closed:
            return
        ui_logic.apply_relation_result(self.relations, snapshot)
        self.set_busy(False)
        self.refresh_tree()
        if int(result.get("borrowed") or 0) > 0:
            rows = list(result.get("rows") or [])
            self._emit_caxa_write_completed(
                codes=[str(r.get("child_code") or "") for r in rows],
                parent_codes=[str(r.get("parent_code") or "") for r in rows],
                reason="manual_borrow",
            )
        self._set_status(
            "手动关系：完成 %d，已存在 %d，缺失 %d，失败 %d"
            % (
                result["borrowed"],
                result["skipped"],
                result["missing"],
                result["failed"],
            )
        )
        QMessageBox.information(
            self,
            "手动借用结果",
            "已建立/确认 %d 条，已存在 %d 条，缺对象 %d 条，失败 %d 条"
            % (
                result["borrowed"],
                result["skipped"],
                result["missing"],
                result["failed"],
            ),
        )

    def undo_selected_batch_borrow(self, relation: dict | None = None) -> None:
        if self._blocked_by_busy() or self._blocked_by_update():
            return
        target_rel = (
            relation if isinstance(relation, dict) else self.tree.selected_relation()
        )
        if not ui_logic.is_batch_undoable_borrow(target_rel):
            QMessageBox.warning(
                self,
                "不可撤回",
                "仅允许撤回本批新建且尚未发起审核流程的借用关系。",
            )
            return
        parent_code = drawing_bundle.normalize_code(target_rel.get("parent_code"))
        child_code = drawing_bundle.normalize_code(target_rel.get("child_code"))
        task_id = str(target_rel.get("batch_task_id") or "")
        try:
            settings = self._build_settings()
        except ui_logic.SettingsError as exc:
            QMessageBox.warning(self, "撤回本批借用", str(exc))
            return

        answer = QMessageBox.question(
            self,
            "撤回本批 CAXA 借用",
            "确认解除本批新建的借用关系？\n\n"
            "父级：%s\n"
            "子级：%s\n\n"
            "仅删除 CAXA 中本批新建的这一条借用链接，不会删除零件或图纸，"
            "也不会影响历史已有借用。" % (parent_code, child_code),
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        self._note_identity(settings)
        if not self._save_settings():
            return
        self._ensure_batch_id()
        snapshot = ui_logic.snapshot_manifest(self.bundle)
        self.set_busy(True)
        self._set_status("正在撤回本批借用：%s ← %s…" % (parent_code, child_code))

        def worker():
            try:
                result = undo_batch_borrow(
                    snapshot,
                    ui_logic.account_from(settings),
                    parent_code,
                    child_code,
                    task_id=task_id,
                    log=self.log,
                )
                return ("done", result)
            except PendingVerificationError as exc:
                return ("pending", str(exc))

        def on_result(outcome) -> None:
            kind, payload = outcome
            if kind == "done":
                self._on_undo_borrow_done(parent_code, child_code, payload)
            else:
                self._on_undo_borrow_pending(parent_code, child_code, payload)

        run_in_daemon(
            worker,
            on_result=on_result,
            on_error=lambda exc: self._on_task_error(
                "撤回借用失败 %s: %s" % (type(exc).__name__, exc)
            ),
            parent=self,
            name="caxa-qt-undo-borrow",
        )

    def _on_undo_borrow_done(
        self, parent_code: str, child_code: str, result: dict
    ) -> None:
        if self._closed:
            return
        cleaned = ui_logic.remove_unlinked_relation(
            self.relations,
            self.manual_borrows,
            parent_code,
            child_code,
        )
        self.relations = cleaned["relations"]
        self.manual_borrows = cleaned["manual_borrows"]
        if self.bundle is not None:
            self.bundle["relations"] = self.relations
            self.bundle["manual_borrows"] = self.manual_borrows
        self._sync_relation_item_fields()
        self.set_busy(False)
        self.refresh_tree()
        self._emit_caxa_write_completed(
            codes=[child_code],
            parent_codes=[parent_code],
            reason="undo_borrow",
        )
        self._set_status("已撤回本批借用：%s ← %s" % (parent_code, child_code))
        QMessageBox.information(
            self,
            "撤回本批借用",
            "%s ← %s：%s。\n"
            "本地上传计划已同步移除该错误借用；如需改挂其他父级，请在树中重新建立关系后点击“开始上传”。"
            % (
                parent_code,
                child_code,
                result.get("note") or "已解除本批新建借用",
            ),
        )

    def _on_undo_borrow_pending(
        self, parent_code: str, child_code: str, reason: str
    ) -> None:
        if self._closed:
            return
        for relation in self.relations:
            if (
                drawing_bundle.normalize_code(relation.get("parent_code"))
                == drawing_bundle.normalize_code(parent_code)
                and drawing_bundle.normalize_code(relation.get("child_code"))
                == drawing_bundle.normalize_code(child_code)
            ):
                relation["link_status"] = "待核实"
                relation["note"] = reason
                relation["created_by_batch"] = False
        self.set_busy(False)
        self.refresh_tree()
        self._set_status("撤回借用结果待核实：%s ← %s" % (parent_code, child_code))
        QMessageBox.warning(
            self,
            "撤回结果待核实",
            "%s\n\n请到“核实待定结果”中查看并确认 CAXA 实际状态。" % reason,
        )

    def _on_task_error(self, message: str) -> None:
        if self._closed:
            return
        self.set_busy(False)
        self.refresh_tree()
        self._set_status("失败")
        QMessageBox.critical(self, "任务失败", str(message))

    # ------------------------------------------------------------------
    # Pending Recovery Verification
    # ------------------------------------------------------------------

    def recover_pending(self) -> None:
        if self._blocked_by_busy() or self._blocked_by_update():
            return
        journal = None
        try:
            journal = journal_module.TaskJournal()
        except Exception as exc:
            QMessageBox.critical(
                self, "待核实结果", "无法打开本机任务日志：%s" % exc
            )
            return

        try:
            tasks = [
                (task, journal.pending_operations(task["task_id"]))
                for task in journal.list_tasks_with_pending_operations()
            ]
            pending_tasks = [(task, rows) for task, rows in tasks if rows]
            if not pending_tasks:
                QMessageBox.information(self, "待核实结果", "没有待核实的操作。")
                return

            action, selected = choose_pending_recovery_action(
                self,
                pending_tasks,
                on_inspect_evidence=self._open_pending_evidence_for_operation,
            )
            if action == "cancel":
                return

            if action in ("no_write", "no_write_retry"):
                active_digest = None
                if self.bundle is not None:
                    try:
                        active_digest = content_digest(
                            self.bundle, self._build_settings()
                        )
                    except ui_logic.SettingsError:
                        pass
                all_in_current_batch = bool(active_digest and selected) and all(
                    task.get("digest") == active_digest for task, _row in selected
                )
                for task, row in selected:
                    journal.resolve_operation(
                        task["task_id"],
                        row["kind"],
                        row["key"],
                        result="no_write",
                        note="UI 人工确认未写入",
                    )
                    if active_digest and task.get("digest") == active_digest:
                        ui_logic.mark_no_write_in_plan(
                            self.items, self.relations, row
                        )
                    self.log(
                        "已记录人工确认未写入：%s %s"
                        % (
                            ui_logic.recovery_kind_label(row.get("kind")),
                            ui_logic.recovery_operation_subject(row),
                        )
                    )
                if self.bundle is not None:
                    self.bundle["items"] = self.items
                    self.bundle["relations"] = self.relations
                self.refresh_tree()
                if action == "no_write_retry" and all_in_current_batch:
                    self._set_status(
                        "已确认 %d 项未写入，正在回到主界面重新上传…"
                        % len(selected)
                    )
                    QTimer.singleShot(0, self.start_upload)
                else:
                    guidance = (
                        "现在可点击“开始上传”重试。"
                        if all_in_current_batch
                        else "请打开对应上传批次并使用原 CAXA 账号，再点击“开始上传”。"
                    )
                    QMessageBox.information(
                        self,
                        "已确认未写入",
                        "已解除 %d 项待核实状态。%s" % (len(selected), guidance),
                    )
                    self._set_status("待核实已解除")
                return

            workflow_overrides: dict[tuple[str, str], str] = {}
            for task, row in selected:
                if (
                    str(row.get("kind") or "") == "workflow"
                    and not str(row.get("remote_id") or "").strip()
                ):
                    process_id = ask_workflow_process_id(self)
                    if process_id:
                        workflow_overrides[(task["task_id"], row["key"])] = process_id

            try:
                settings = self._build_settings()
            except ui_logic.SettingsError as exc:
                QMessageBox.warning(self, "待核实结果", str(exc))
                return
            items_by_code = {
                drawing_bundle.normalize_code(item.get("code")): dict(item)
                for item in self.items
                if drawing_bundle.normalize_code(item.get("code"))
            }
            active_digest = (
                content_digest(self.bundle, settings) if self.bundle else None
            )
            journal.close()
            journal = None

            self.set_busy(True)
            self._set_status("正在后台回读 CAXA 待核实证据…")
            run_in_daemon(
                lambda emit_progress: self._run_recovery_worker(
                    selected,
                    settings,
                    items_by_code,
                    workflow_overrides=workflow_overrides,
                    active_digest=active_digest,
                    emit_progress=emit_progress,
                ),
                on_result=self._on_recovery_done,
                on_error=self._on_recovery_error,
                on_progress=self._set_status,
                pass_progress=True,
                parent=self,
                name="caxa-qt-recovery",
            )
        except Exception as exc:
            QMessageBox.critical(
                self, "待核实结果", "%s: %s" % (type(exc).__name__, exc)
            )
        finally:
            if journal is not None:
                journal.close()

    def _run_recovery_worker(
        self,
        selected: list[tuple[dict, dict]],
        settings: dict,
        items_by_code: dict[str, dict],
        *,
        workflow_overrides: dict[tuple[str, str], str],
        active_digest: str | None,
        emit_progress,
    ) -> tuple[list[str], list[str]]:
        journal = None
        verifier = None
        verifier_key = None
        successes: list[str] = []
        failures: list[str] = []

        def ensure_verifier(task: dict) -> RecoveryVerifier:
            nonlocal verifier, verifier_key
            key = self._validate_recovery_account(task, settings)
            if verifier is not None and verifier_key != key:
                verifier.close()
                verifier = None
            if verifier is None:
                emit_progress("正在连接 CAXA 回读待核实证据…")
                verifier = RecoveryVerifier.connect(
                    ui_logic.account_from(settings),
                    journal,
                    log=self.log,
                )
                verifier_key = key
            return verifier

        try:
            journal = journal_module.TaskJournal()
            for task, row in selected:
                label = "%s %s" % (
                    ui_logic.recovery_kind_label(row.get("kind")),
                    ui_logic.recovery_operation_subject(row),
                )
                try:
                    active = ensure_verifier(task)
                    emit_progress("正在回读：%s" % label)
                    kind = str(row.get("kind") or "")
                    summary_row = dict(row)
                    if kind == "upload":
                        code = drawing_bundle.normalize_code(
                            row.get("item_code") or row.get("key")
                        )
                        current_item = (
                            items_by_code.get(code)
                            if active_digest and task.get("digest") == active_digest
                            else None
                        )
                        evidence = active.verify_upload(row, current_item)
                    elif kind == "relation":
                        evidence = active.verify_relation(row)
                    elif kind == "workflow":
                        process_id = str(
                            workflow_overrides.get(
                                (task["task_id"], row["key"]),
                                row.get("remote_id") or "",
                            )
                        ).strip()
                        if not process_id:
                            raise RecoveryEvidenceError(
                                "缺少流程实例 ID；请在 CAXA 中查看后重新打开"
                                "待核实窗口处理"
                            )
                        summary_row["remote_id"] = process_id
                        evidence = active.verify_workflow(row, process_id)
                    else:
                        raise RecoveryEvidenceError("不支持自动核实该操作类型")
                    summary = recovery_evidence_summary(summary_row, evidence)
                    journal.resolve_operation(
                        task["task_id"],
                        row["kind"],
                        row["key"],
                        result="success",
                        note="UI 自动回读核实成功：" + summary,
                        **evidence,
                    )
                    successes.append("%s：%s" % (label, summary))
                    self.log("已记录人工核实成功：%s" % label)
                except (RecoveryEvidenceError, ValueError) as exc:
                    failures.append("%s：%s" % (label, exc))
                except Exception as exc:
                    failures.append(
                        "%s：%s: %s" % (label, type(exc).__name__, exc)
                    )
            return successes, failures
        finally:
            if verifier is not None:
                try:
                    verifier.close()
                except Exception:
                    pass
            if journal is not None:
                journal.close()

    def _on_recovery_done(self, payload: tuple[list[str], list[str]]) -> None:
        if self._closed:
            return
        successes, failures = payload
        self.set_busy(False)
        lines: list[str] = []
        if successes:
            lines.append("已自动回读确认成功 %d 项：" % len(successes))
            lines.extend("· " + value for value in successes[:12])
        if failures:
            lines.append("仍保持待核实 %d 项：" % len(failures))
            lines.extend("· " + value for value in failures[:12])
            if len(failures) > 12:
                lines.append(
                    "· 其余 %d 项请缩小选择范围处理" % (len(failures) - 12)
                )
            QMessageBox.warning(self, "待核实结果", "\n".join(lines))
        elif successes:
            QMessageBox.information(self, "核实成功", "\n".join(lines))
        self._set_status(
            "待核实处理完成：成功 %d 项，未确认 %d 项"
            % (len(successes), len(failures))
        )

    def _on_recovery_error(self, exc: Exception) -> None:
        if self._closed:
            return
        self.set_busy(False)
        self._set_status("待核实回读失败")
        QMessageBox.critical(
            self, "待核实结果", "%s: %s" % (type(exc).__name__, exc)
        )

    @staticmethod
    def _validate_recovery_account(
        task: dict, settings: dict
    ) -> tuple[str, int, str]:
        """Validate task server/port/user against active upload settings."""
        key = (
            str(task.get("server") or ""),
            int(task.get("port") or settings["port"]),
            str(task.get("login_user") or ""),
        )
        if key[0] and key[0] != settings["ip"]:
            raise RecoveryEvidenceError(
                "待核实任务属于服务器 %s，请先切换到该服务器" % key[0]
            )
        if key[1] and key[1] != int(settings["port"]):
            raise RecoveryEvidenceError(
                "待核实任务属于端口 %s，请先切换端口" % key[1]
            )
        if key[2] and key[2] != settings["user"]:
            raise RecoveryEvidenceError(
                "待核实任务属于账号 %s，请先切换到该账号" % key[2]
            )
        return key

    def _active_journal_tasks(self, journal, settings: dict) -> list[dict]:
        if self.bundle is None:
            return []
        return journal.tasks_for_digest(
            digest=content_digest(self.bundle, settings),
            server=settings["ip"],
            port=settings["port"],
            user=settings["user"],
        )

    @staticmethod
    def _record_matches_upload_item(operation: dict, item: dict) -> bool:
        """Reject journal evidence for a different known source PDF."""
        try:
            detail = json.loads(operation.get("detail") or "{}")
        except (TypeError, ValueError):
            return True
        if not isinstance(detail, dict):
            return True
        recorded_hash = str(detail.get("sha256") or "").strip().casefold()
        current_hash = str(item.get("sha256") or "").strip().casefold()
        return not recorded_hash or not current_hash or recorded_hash == current_hash

    def _resolve_uploaded_version_payload(self, item: dict) -> dict:
        """Locate the upload record within its own task or the current batch."""
        def positive_id(value):
            try:
                number = int(value or 0)
            except (TypeError, ValueError):
                return None
            return number if number > 0 else None

        code = drawing_bundle.normalize_code(item.get("code"))
        drawing_id = positive_id(item.get("drawing_id"))
        class_id = positive_id(item.get("class_id"))
        iterator_no = str(item.get("iterator_no") or "").strip()
        origin = dict(item.get("_upload_origin") or {})
        matched_op = None
        journal = None
        try:
            journal = journal_module.TaskJournal()
            if origin.get("task_id"):
                task = journal.get_task(origin["task_id"])
                tasks = [task] if task and all(
                    task.get(key) == origin.get(key)
                    for key in ("digest", "server", "port", "login_user")
                ) else []
            else:
                tasks = self._active_journal_tasks(journal, self._build_settings())
            matches = []
            for task in tasks:
                operation = journal.confirmed_uploads(task["task_id"]).get(code)
                if not operation or not self._record_matches_upload_item(operation, item):
                    continue
                recorded_id = positive_id(operation.get("remote_id"))
                recorded_class = positive_id(operation.get("class_id"))
                recorded_iterator = str(operation.get("iterator_no") or "").strip()
                if (
                    (drawing_id and drawing_id != recorded_id)
                    or (class_id and recorded_class and class_id != recorded_class)
                    or (iterator_no and recorded_iterator and iterator_no.casefold() != recorded_iterator.casefold())
                ):
                    continue
                matches.append((task, operation))
            if len(matches) == 1:
                origin, matched_op = matches[0]
                drawing_id = drawing_id or positive_id(matched_op.get("remote_id"))
                class_id = class_id or positive_id(matched_op.get("class_id"))
                if "iterator_no" not in item:
                    iterator_no = str(matched_op.get("iterator_no") or "").strip()
        except (ui_logic.SettingsError, OSError, sqlite3.Error):
            pass
        finally:
            if journal is not None:
                journal.close()

        part_code, part_id = upload_part_locator(code, item, matched_op)
        return {
            "code": code,
            "part_code": part_code,
            "part_id": part_id,
            "drawing_id": drawing_id,
            "class_id": class_id,
            "iterator_no": iterator_no,
            "server": str(origin.get("server") or ""),
            "port": positive_id(origin.get("port")),
        }

    def view_uploaded_version(self, item: dict | None = None) -> None:
        if not isinstance(item, dict):
            return
        payload = self._resolve_uploaded_version_payload(item)
        if not payload.get("drawing_id"):
            QMessageBox.warning(
                self,
                "查看本次上传",
                "当前批次没有可定位的已确认上传记录。可在图纸查询页按图号查看现网文档。",
            )
            return
        self.viewUploadedVersionRequested.emit(payload)

    def _find_pending_operation_for_target(
        self, target: dict
    ) -> tuple[dict, dict] | None:
        kind = str(target.get("kind") or "").strip()
        item = target.get("item") or {}
        relation = target.get("relation") or {}
        if kind == "upload":
            key = drawing_bundle.normalize_code(target.get("code") or item.get("code"))
            task_id = ""
        elif kind == "relation":
            parent = drawing_bundle.normalize_code(target.get("parent_code") or relation.get("parent_code"))
            child = drawing_bundle.normalize_code(target.get("child_code") or relation.get("child_code"))
            link_type = str(relation.get("link_type") or "")
            if not parent or not child or link_type not in ("own", "borrow"):
                return None
            key = journal_module.relation_key(parent, child)
            task_id = str(relation.get("batch_task_id") or "")
        else:
            return None
        if not key or self.bundle is None:
            return None

        journal = None
        try:
            settings = self._build_settings()
            journal = journal_module.TaskJournal()
            matches = []
            for task in self._active_journal_tasks(journal, settings):
                if task_id and task["task_id"] != task_id:
                    continue
                operation = journal.get_operation(task["task_id"], kind, key)
                if not operation or operation.get("status") not in journal_module.PENDING_STATUSES:
                    continue
                if kind == "relation" and operation.get("link_type") != link_type:
                    continue
                if kind == "upload" and not self._record_matches_upload_item(operation, item):
                    continue
                matches.append((task, operation))
            return matches[0] if len(matches) == 1 else None
        except (ui_logic.SettingsError, OSError, sqlite3.Error):
            return None
        finally:
            if journal is not None:
                journal.close()

    def view_pending_evidence(self, target: dict | None = None) -> PendingEvidenceDialog | None:
        if not isinstance(target, dict):
            return None
        found = self._find_pending_operation_for_target(target)
        if found is None:
            QMessageBox.warning(
                self,
                "查看现网证据",
                "当前批次和账号下没有唯一匹配的待核实日志。可在「核实待定结果」中选择具体历史任务。",
            )
            return None
        task, operation = found
        return self._open_pending_evidence_for_operation(
            task, operation, item_hint=target.get("item")
        )

    def _open_pending_evidence_for_operation(
        self,
        task: dict,
        operation: dict,
        *,
        item_hint: dict | None = None,
        modal: bool = True,
    ) -> PendingEvidenceDialog:
        account_error = ""
        settings: dict | None = None
        try:
            settings = self._build_settings()
            self._validate_recovery_account(task, settings)
        except (ui_logic.SettingsError, RecoveryEvidenceError) as exc:
            account_error = str(exc)

        current_item = dict(item_hint) if isinstance(item_hint, dict) else None

        def _inspect() -> dict:
            assert settings is not None
            self._validate_recovery_account(task, settings)
            journal = journal_module.TaskJournal()
            verifier = None
            try:
                verifier = RecoveryVerifier.connect(
                    ui_logic.account_from(settings),
                    journal,
                    log=self.log,
                )
                return verifier.inspect_operation_evidence(
                    operation,
                    item=current_item,
                    process_instance_id=operation.get("remote_id"),
                )
            finally:
                if verifier is not None:
                    try:
                        verifier.close()
                    except Exception:
                        pass
                journal.close()

        dlg = PendingEvidenceDialog(
            task,
            operation,
            inspect_fn=_inspect if not account_error else None,
            account_error=account_error,
            parent=self,
        )
        if modal:
            dlg.exec()
        return dlg

    def clear_log(self) -> None:
        self.log_edit.clear()

    def apply_theme(self) -> None:
        self.tree.apply_theme()
        if hasattr(self, "side_design_tree"):
            self.side_design_tree.apply_theme()
        self.refresh_tree()
