"""PySide6 / Qt6 main entry point for CAXA Drawing Tools."""

from __future__ import annotations

import os
import sys

APP_DIR = os.path.dirname(os.path.abspath(__file__))
if APP_DIR not in sys.path:
    sys.path.insert(0, APP_DIR)

from PySide6.QtCore import Qt, QTimer  # noqa: E402
from PySide6.QtWidgets import (  # noqa: E402
    QApplication,
    QMainWindow,
    QMessageBox,
    QTabWidget,
)

import update_checker  # noqa: E402
from qt_ui.query_page import QtQueryPage  # noqa: E402
from qt_ui.theme import apply_qt_theme, load_app_icon  # noqa: E402
from qt_ui.upload_page import QtUploadPage  # noqa: E402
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
