"""PySide6 / Qt6 main entry point for CAXA Drawing Tools."""

from __future__ import annotations

from datetime import datetime
import os
import sys

APP_DIR = os.path.dirname(os.path.abspath(__file__))
if APP_DIR not in sys.path:
    sys.path.insert(0, APP_DIR)

from PySide6.QtCore import Qt, QTimer  # noqa: E402
from PySide6.QtWidgets import (  # noqa: E402
    QApplication,
    QFileDialog,
    QHBoxLayout,
    QMainWindow,
    QMessageBox,
    QPushButton,
    QTabWidget,
    QWidget,
)

import diagnostics  # noqa: E402
import update_checker  # noqa: E402
from qt_ui.query_page import QtQueryPage  # noqa: E402
from qt_ui.theme import apply_qt_theme, load_app_icon  # noqa: E402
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
        self.tabs.currentChanged.connect(self._on_tab_changed)

        corner = QWidget(self.tabs)
        corner_layout = QHBoxLayout(corner)
        corner_layout.setContentsMargins(0, 2, 8, 2)
        corner_layout.setSpacing(6)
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

    def closeEvent(self, event) -> None:  # noqa: N802
        if self.upload_page.is_busy():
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
    apply_qt_theme(app)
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
