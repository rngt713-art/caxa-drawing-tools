"""PySide6 / Qt6 main entry point for CAXA Drawing Tools."""

from __future__ import annotations

from datetime import datetime
import os
import sys

APP_DIR = os.path.dirname(os.path.abspath(__file__))
if APP_DIR not in sys.path:
    sys.path.insert(0, APP_DIR)
PROJECT_DIR = os.path.dirname(APP_DIR)
if (
    not getattr(sys, "frozen", False)
    and PROJECT_DIR not in sys.path
):
    sys.path.insert(1, PROJECT_DIR)

from PySide6.QtCore import Qt, QTimer  # noqa: E402
from PySide6.QtGui import QAction, QActionGroup  # noqa: E402
from PySide6.QtWidgets import (  # noqa: E402
    QApplication,
    QFileDialog,
    QHBoxLayout,
    QMainWindow,
    QMenu,
    QMessageBox,
    QPushButton,
    QTabWidget,
    QWidget,
)

import config  # noqa: E402
import diagnostics  # noqa: E402
import update_checker  # noqa: E402
from qt_ui.query_page import QtQueryPage  # noqa: E402
from qt_ui.theme import (  # noqa: E402
    THEME_MODES,
    apply_window_titlebar_theme,
    apply_qt_theme,
    load_app_icon,
    normalize_theme_mode,
    theme_mode_label,
)
from qt_ui.upload_page import QtUploadPage  # noqa: E402
from qt_ui.workers import run_in_daemon  # noqa: E402
from version import __version__  # noqa: E402


class MainWindow(QMainWindow):
    """Top-level Qt6 window hosting Upload and Read-Only Query tabs."""

    def __init__(self):
        super().__init__()
        self.setWindowTitle("CAXA 图纸工具 v%s" % __version__)
        self.resize(1280, 820)
        self.setMinimumSize(980, 620)
        icon = load_app_icon()
        if not icon.isNull():
            self.setWindowIcon(icon)

        self.tabs = QTabWidget(self)
        self.tabs.setObjectName("MainTabs")
        self.setCentralWidget(self.tabs)

        self.upload_page = QtUploadPage(self)
        self.query_page = QtQueryPage(self, upload_page=self.upload_page)
        self.tabs.addTab(self.upload_page, "上传")
        self.tabs.addTab(self.query_page, "图纸查询")
        self.change_page = None
        try:
            from private_extensions.design_change import (
                create_change_page as _create_change_page,
            )
        except ModuleNotFoundError as exc:
            if not str(exc.name or "").startswith("private_extensions"):
                raise
        else:
            self.change_page = _create_change_page(
                self, upload_page=self.upload_page
            )
            self.tabs.addTab(self.change_page, "设计变更")
            self.upload_page.side_design_tree.set_change_materials_enabled(True)
            self.upload_page.side_design_tree.changeMaterialsRequested.connect(
                self.change_page.add_materials
            )
        self.tabs.currentChanged.connect(self._on_tab_changed)
        self.upload_page.locateCodeRequested.connect(self._locate_code_in_query)
        self.upload_page.viewUploadedVersionRequested.connect(
            self._open_uploaded_version_in_query
        )
        self.upload_page.caxaWriteCompleted.connect(
            self.query_page.sync_after_caxa_write
        )
        self.upload_page.caxaWriteCompleted.connect(
            self.upload_page.side_design_tree.sync_after_caxa_write,
            Qt.ConnectionType.UniqueConnection,
        )
        self.query_page.upgradeDrawingRequested.connect(
            self._handle_upgrade_drawing_request
        )

        corner = QWidget(self.tabs)
        corner_layout = QHBoxLayout(corner)
        corner_layout.setContentsMargins(0, 2, 8, 2)
        corner_layout.setSpacing(6)

        self._theme_mode = normalize_theme_mode(config.load().get("ui_theme"))
        self.theme_button = QPushButton(corner)
        self.theme_button.setProperty("mini", "true")
        self.theme_button.setToolTip("切换界面主题（浅色 / 暗色 / 跟随系统）")
        self._theme_menu = QMenu(self.theme_button)
        self._theme_action_group = QActionGroup(self._theme_menu)
        self._theme_action_group.setExclusive(True)
        self._theme_actions: dict[str, QAction] = {}
        for mode_key, mode_label in THEME_MODES:
            action = self._theme_menu.addAction(mode_label)
            action.setCheckable(True)
            action.triggered.connect(
                lambda _checked=False, m=mode_key: self.set_theme_mode(m)
            )
            self._theme_action_group.addAction(action)
            self._theme_actions[mode_key] = action
        self.theme_button.setMenu(self._theme_menu)
        self._update_theme_button_ui()
        corner_layout.addWidget(self.theme_button)

        self.diagnostics_button = QPushButton("导出诊断包…", corner)
        self.diagnostics_button.setProperty("mini", "true")
        self.diagnostics_button.setToolTip(
            "打包脱敏配置、日志、upload journal SQLite 与设计树缓存用于排障"
        )
        self.diagnostics_button.clicked.connect(
            lambda _checked=False: self.export_diagnostics()
        )
        corner_layout.addWidget(self.diagnostics_button)
        self.tabs.setCornerWidget(corner, Qt.Corner.TopRightCorner)
        self._diag_exporting = False
        self._closed = False
        self._resolved_theme = "light"
        self._query_prewarm_scheduled = False

        app = QApplication.instance()
        if app is not None:
            self._resolved_theme = apply_qt_theme(
                app, self._theme_mode, window=self
            )

    def _update_theme_button_ui(self) -> None:
        self.theme_button.setText("主题：%s" % theme_mode_label(self._theme_mode))
        for key, action in self._theme_actions.items():
            action.setChecked(key == self._theme_mode)

    def set_theme_mode(self, mode: str, *, persist: bool = True) -> str:
        norm = normalize_theme_mode(mode)
        self._theme_mode = norm
        self._update_theme_button_ui()
        if persist:
            try:
                latest = config.load()
                latest["ui_theme"] = norm
                config.save(latest)
            except Exception:
                pass
        app = QApplication.instance()
        resolved = "light"
        if app is not None:
            resolved = apply_qt_theme(app, norm, window=self)
        self._resolved_theme = resolved
        self.upload_page.apply_theme()
        self.query_page.apply_theme()
        if self.change_page is not None:
            self.change_page.apply_theme()
        return resolved

    def export_diagnostics(self, output_path: str | None = None) -> None:
        if self._diag_exporting:
            return
        if not output_path:
            desktop = os.path.join(os.path.expanduser("~"), "Desktop")
            base_dir = desktop if os.path.isdir(desktop) else os.path.expanduser("~")
            default_name = os.path.join(
                base_dir,
                "CAXA-诊断包-%s.zip" % datetime.now().strftime("%Y%m%d_%H%M%S"),
            )
            chosen, _ = QFileDialog.getSaveFileName(
                self,
                "导出脱敏诊断包",
                default_name,
                "ZIP 压缩包 (*.zip)",
            )
            if not chosen:
                return
            output_path = chosen
        log_edit = getattr(self.upload_page, "log_edit", None)
        ui_upload_log = log_edit.toPlainText() if log_edit is not None else ""
        status_lbl = getattr(self.query_page, "status_label", None)
        query_status = status_lbl.text() if status_lbl is not None else ""
        self._diag_exporting = True
        self.diagnostics_button.setEnabled(False)
        self.diagnostics_button.setText("正在导出…")

        def _worker():
            return diagnostics.export_diagnostic_bundle(
                output_path,
                ui_upload_log=ui_upload_log,
                query_status=query_status,
            )

        def _done(summary: dict):
            if self._closed:
                return
            self._diag_exporting = False
            self.diagnostics_button.setEnabled(True)
            self.diagnostics_button.setText("导出诊断包…")
            zip_path = str(summary.get("zip_path") or output_path)
            included = summary.get("included") or []
            skipped = summary.get("skipped") or []
            msg = QMessageBox(self)
            msg.setWindowTitle("诊断包导出完成")
            msg.setIcon(QMessageBox.Icon.Information)
            msg.setText(
                "已导出脱敏诊断包（已过滤全部密码及凭据）：\n%s" % zip_path
            )
            msg.setInformativeText(
                "包含 %d 项文件，总计 %.1f KB%s"
                % (
                    len(included),
                    float(summary.get("total_bytes") or 0) / 1024.0,
                    ("；跳过 %d 项" % len(skipped)) if skipped else "",
                )
            )
            open_btn = msg.addButton(
                "打开所在目录", QMessageBox.ButtonRole.ActionRole
            )
            msg.addButton("确定", QMessageBox.ButtonRole.AcceptRole)
            msg.exec()
            if msg.clickedButton() is open_btn:
                try:
                    os.startfile(os.path.dirname(zip_path))
                except Exception:
                    pass

        def _error(exc: Exception):
            if self._closed:
                return
            self._diag_exporting = False
            self.diagnostics_button.setEnabled(True)
            self.diagnostics_button.setText("导出诊断包…")
            QMessageBox.critical(self, "导出诊断包失败", str(exc))

        run_in_daemon(
            _worker,
            on_result=_done,
            on_error=_error,
            parent=self,
            name="caxa-qt-diagnostics",
        )

    def _on_tab_changed(self, index: int) -> None:
        if self.tabs.widget(index) is self.query_page:
            self.query_page.on_tab_selected()
        elif (
            self.change_page is not None
            and self.tabs.widget(index) is self.change_page
        ):
            self.change_page.on_tab_selected()

    def showEvent(self, event) -> None:  # noqa: N802
        super().showEvent(event)
        apply_window_titlebar_theme(self, self._resolved_theme == "dark")
        QTimer.singleShot(
            0,
            lambda: apply_window_titlebar_theme(
                self, self._resolved_theme == "dark"
            ),
        )
        if not self._query_prewarm_scheduled:
            self._query_prewarm_scheduled = True
            # The query tab owns a separate helper session. Warm it after the
            # first window paint so the user's first query does not pay the
            # roughly 2-second CAXA login cost.
            QTimer.singleShot(100, self.query_page.on_tab_selected)

    def _locate_code_in_query(self, code: str) -> None:
        self.tabs.setCurrentWidget(self.query_page)
        self.query_page.locate_and_view_code(code)

    def _open_uploaded_version_in_query(self, payload: dict) -> None:
        self.tabs.setCurrentWidget(self.query_page)
        self.query_page.open_uploaded_version(payload)

    def _handle_upgrade_drawing_request(self, req) -> None:
        query_settings_fn = getattr(
            self.query_page, "current_query_settings", None
        )
        query_settings = (
            query_settings_fn() if callable(query_settings_fn) else None
        )
        self.upload_page.handle_upgrade_drawing_request(
            req,
            parent_widget=self.query_page,
            service_provider=self.query_page._service_instance,
            query_settings=query_settings,
        )

    def closeEvent(self, event) -> None:  # noqa: N802
        change_busy = bool(
            self.change_page is not None and self.change_page.is_busy()
        )
        if self.upload_page.is_busy() or change_busy:
            answer = QMessageBox.question(
                self,
                "确认退出",
                "当前仍有上传或预检任务在执行中，确定要退出吗？",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
            if answer != QMessageBox.StandardButton.Yes:
                event.ignore()
                return
        self._closed = True
        try:
            self.query_page.shutdown()
        except Exception:
            pass
        if self.change_page is not None:
            try:
                self.change_page.shutdown()
            except Exception:
                pass
        try:
            self.upload_page.shutdown()
        except Exception:
            pass
        event.accept()


def main(argv: list[str] | None = None) -> int:
    full_argv = list(sys.argv if argv is None else [sys.argv[0], *argv])
    if "--apply-update" in full_argv:
        return int(update_checker.run_update_mode(full_argv))

    if QApplication.instance() is None:
        QApplication.setHighDpiScaleFactorRoundingPolicy(
            Qt.HighDpiScaleFactorRoundingPolicy.PassThrough
        )
        app = QApplication(full_argv)
    else:
        app = QApplication.instance()
    theme_mode = normalize_theme_mode(config.load().get("ui_theme"))
    apply_qt_theme(app, theme_mode)
    icon = load_app_icon()
    if not icon.isNull():
        app.setWindowIcon(icon)

    window = MainWindow()
    window.show()
    paths = [path for path in full_argv[1:] if os.path.isfile(path)]
    if paths:
        QTimer.singleShot(100, lambda: window.upload_page.add_pdfs(paths))
    return int(app.exec())


if __name__ == "__main__":
    raise SystemExit(main())
