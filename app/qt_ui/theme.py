"""Industrial light QSS theme and HiDPI checkmark assets for Qt6."""

from __future__ import annotations

import tempfile
from pathlib import Path

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QFont, QIcon, QPainter, QPainterPath, QPen, QPixmap
from PySide6.QtWidgets import QApplication

from qt_ui import resource_path


def _ensure_checkbox_assets() -> dict[str, str]:
    """Render crisp 2x checkmark PNGs for QSS indicators without needing QtSvg."""
    asset_dir = Path(tempfile.gettempdir()) / "caxa_qt_assets"
    asset_dir.mkdir(parents=True, exist_ok=True)
    specs = {
        "checked": ("#00668a", "#00668a", True),
        "checked_hover": ("#005775", "#005775", True),
        "checked_disabled": ("#9ab8c7", "#9ab8c7", True),
        "unchecked": ("#ffffff", "#8fa3b8", False),
        "unchecked_hover": ("#f2f8fc", "#00668a", False),
        "unchecked_disabled": ("#edf0f4", "#bcc8d4", False),
    }
    paths: dict[str, str] = {}
    size = 32
    for name, (fill_hex, border_hex, draw_tick) in specs.items():
        out_path = asset_dir / ("%s.png" % name)
        if not out_path.is_file() or out_path.stat().st_size <= 0:
            pix = QPixmap(size, size)
            pix.fill(Qt.GlobalColor.transparent)
            painter = QPainter(pix)
            painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
            pen = QPen(QColor(border_hex), 2.5)
            painter.setPen(pen)
            painter.setBrush(QColor(fill_hex))
            painter.drawRoundedRect(QRectF(2.0, 2.0, size - 4.0, size - 4.0), 6.0, 6.0)
            if draw_tick:
                tick_pen = QPen(
                    QColor("#ffffff"),
                    3.6,
                    Qt.PenStyle.SolidLine,
                    Qt.PenCapStyle.RoundCap,
                    Qt.PenJoinStyle.RoundJoin,
                )
                painter.setPen(tick_pen)
                tick = QPainterPath()
                tick.moveTo(QPointF(size * 0.24, size * 0.52))
                tick.lineTo(QPointF(size * 0.42, size * 0.71))
                tick.lineTo(QPointF(size * 0.77, size * 0.30))
                painter.drawPath(tick)
            painter.end()
            pix.save(str(out_path), "PNG")
        paths[name] = out_path.resolve().as_posix()
    return paths


def build_stylesheet(check_assets: dict[str, str]) -> str:
    """Build QSS matching the CAXA light industrial palette."""
    return f"""
QMainWindow, QDialog {{
    background-color: #edf2f8;
    color: #182d44;
    font-family: "Segoe UI", "Microsoft YaHei UI", sans-serif;
    font-size: 9.5pt;
}}

QWidget#Workspace {{
    background-color: #edf2f8;
}}

QFrame#CardPanel, QWidget#CardPanel {{
    background-color: #ffffff;
    border: 1px solid #d6e0eb;
    border-radius: 6px;
}}

QLabel {{
    color: #182d44;
    background: transparent;
}}

QLabel#TitleLabel {{
    color: #142c49;
    font-size: 14pt;
    font-weight: 700;
}}

QLabel#SectionLabel {{
    color: #142c49;
    font-size: 10pt;
    font-weight: 700;
}}

QLabel#MutedLabel {{
    color: #495e74;
}}

QLabel#BadgeInfo {{
    background-color: #e6f2f8;
    color: #00668a;
    border-radius: 4px;
    padding: 3px 8px;
    font-weight: 700;
}}

QLabel#BadgeFixture {{
    background-color: #e6f4ea;
    color: #1d6f42;
    border-radius: 4px;
    padding: 3px 8px;
    font-weight: 700;
}}

QLabel#BadgeWarn {{
    background-color: #fef3c7;
    color: #92400e;
    border-radius: 4px;
    padding: 3px 8px;
    font-weight: 700;
}}

QTabWidget#MainTabs::pane {{
    border: 0px;
    background-color: #edf2f8;
}}

QTabWidget#MainTabs > QTabBar::tab {{
    background-color: #dde6f0;
    color: #35506b;
    border: 1px solid #c5d2df;
    border-bottom: none;
    border-top-left-radius: 6px;
    border-top-right-radius: 6px;
    padding: 7px 20px;
    margin-right: 4px;
    margin-top: 6px;
    font-size: 10pt;
}}

QTabWidget#MainTabs > QTabBar::tab:hover {{
    background-color: #e8f0f8;
    color: #142c49;
}}

QTabWidget#MainTabs > QTabBar::tab:selected {{
    background-color: #ffffff;
    color: #00668a;
    font-weight: 700;
    margin-top: 3px;
}}

QTabWidget#SubTabs::pane {{
    border: 1px solid #d6e0eb;
    border-radius: 4px;
    background-color: #ffffff;
}}

QTabWidget#SubTabs > QTabBar::tab {{
    background-color: #eef3f8;
    color: #35506b;
    border: 1px solid #d6e0eb;
    border-bottom: none;
    border-top-left-radius: 4px;
    border-top-right-radius: 4px;
    padding: 5px 14px;
    margin-right: 3px;
}}

QTabWidget#SubTabs > QTabBar::tab:selected {{
    background-color: #ffffff;
    color: #00668a;
    font-weight: 700;
}}

QPushButton {{
    background-color: #f2f6fa;
    color: #182d44;
    border: 1px solid #c5d2df;
    border-radius: 4px;
    padding: 5px 12px;
}}

QPushButton:hover {{
    background-color: #e3eef6;
    border-color: #9bb8d0;
}}

QPushButton:pressed {{
    background-color: #d7e6f1;
}}

QPushButton:disabled {{
    background-color: #edf0f4;
    color: #7c8e9f;
    border-color: #d7dee6;
}}

QPushButton#PrimaryButton {{
    background-color: #00668a;
    color: #ffffff;
    border: 1px solid #00668a;
    font-weight: 600;
    padding: 6px 16px;
}}

QPushButton#PrimaryButton:hover {{
    background-color: #005775;
    border-color: #005775;
}}

QPushButton#PrimaryButton:pressed {{
    background-color: #004a64;
}}

QPushButton#PrimaryButton:disabled {{
    background-color: #d8e3ed;
    color: #52677d;
    border-color: #c5d2df;
}}

QPushButton[mini="true"] {{
    padding: 3px 9px;
}}

QPushButton[active="true"] {{
    background-color: #d8edf7;
    color: #005775;
    border: 1px solid #7fb8d4;
    font-weight: 700;
}}

QLineEdit, QComboBox, QPlainTextEdit, QTextEdit {{
    background-color: #ffffff;
    color: #182d44;
    border: 1px solid #c5d2df;
    border-radius: 4px;
    padding: 4px 7px;
    selection-background-color: #cce7f5;
    selection-color: #122d46;
}}

QLineEdit:focus, QComboBox:focus {{
    border: 1px solid #00668a;
}}

QLineEdit:disabled, QComboBox:disabled {{
    background-color: #f4f6f9;
    color: #6b7d8f;
}}

QComboBox::drop-down {{
    border: none;
    width: 22px;
}}

QCheckBox, QRadioButton {{
    color: #182d44;
    spacing: 6px;
    background: transparent;
}}

QCheckBox:disabled, QRadioButton:disabled {{
    color: #7c8e9f;
}}

QCheckBox::indicator, QTreeView::indicator, QTableView::indicator {{
    width: 16px;
    height: 16px;
}}

QCheckBox::indicator:unchecked,
QTreeView::indicator:unchecked,
QTableView::indicator:unchecked {{
    image: url({check_assets['unchecked']});
}}

QCheckBox::indicator:unchecked:hover,
QTreeView::indicator:unchecked:hover,
QTableView::indicator:unchecked:hover {{
    image: url({check_assets['unchecked_hover']});
}}

QCheckBox::indicator:unchecked:disabled,
QTreeView::indicator:unchecked:disabled,
QTableView::indicator:unchecked:disabled {{
    image: url({check_assets['unchecked_disabled']});
}}

QCheckBox::indicator:checked,
QTreeView::indicator:checked,
QTableView::indicator:checked {{
    image: url({check_assets['checked']});
}}

QCheckBox::indicator:checked:hover,
QTreeView::indicator:checked:hover,
QTableView::indicator:checked:hover {{
    image: url({check_assets['checked_hover']});
}}

QCheckBox::indicator:checked:disabled,
QTreeView::indicator:checked:disabled,
QTableView::indicator:checked:disabled {{
    image: url({check_assets['checked_disabled']});
}}

QTreeView, QTableWidget, QTreeWidget {{
    background-color: #ffffff;
    alternate-background-color: #f7fafd;
    color: #182d44;
    border: 1px solid #d6e0eb;
    border-radius: 4px;
    gridline-color: #eef3f8;
    selection-background-color: #cce7f5;
    selection-color: #122d46;
    outline: none;
}}

QTreeView::item, QTableWidget::item, QTreeWidget::item {{
    padding: 4px 6px;
}}

QTreeView::item:selected, QTableWidget::item:selected, QTreeWidget::item:selected {{
    background-color: #cce7f5;
    color: #122d46;
}}

QHeaderView::section {{
    background-color: #e6edf5;
    color: #182d44;
    border: none;
    border-right: 1px solid #c5d2df;
    border-bottom: 1px solid #c5d2df;
    padding: 5px 8px;
    font-weight: 600;
}}

QSplitter::handle {{
    background-color: #d6e0eb;
}}

QSplitter::handle:horizontal {{
    width: 5px;
}}

QSplitter::handle:vertical {{
    height: 5px;
}}

QProgressBar {{
    border: 1px solid #c5d2df;
    border-radius: 4px;
    background-color: #e6edf5;
    text-align: center;
    color: #182d44;
    max-height: 14px;
}}

QProgressBar::chunk {{
    background-color: #00668a;
    border-radius: 3px;
}}

QMenu {{
    background-color: #ffffff;
    border: 1px solid #c5d2df;
    padding: 4px;
}}

QMenu::item {{
    padding: 5px 22px 5px 14px;
    color: #182d44;
    border-radius: 3px;
}}

QMenu::item:selected {{
    background-color: #cce7f5;
    color: #122d46;
}}

QMenu::item:disabled {{
    color: #8ea0b2;
}}
"""


def apply_qt_theme(app: QApplication) -> None:
    """Apply Fusion baseline + light CAXA industrial QSS stylesheet."""
    app.setStyle("Fusion")
    font = QFont("Segoe UI", 9)
    app.setFont(font)
    assets = _ensure_checkbox_assets()
    app.setStyleSheet(build_stylesheet(assets))


def load_app_icon() -> QIcon:
    """Load bundled application icon if available."""
    for rel in ("assets\\app-icon.ico", "assets\\app-icon.png"):
        path = resource_path(rel)
        if Path(path).is_file():
            icon = QIcon(path)
            if not icon.isNull():
                return icon
    return QIcon()
