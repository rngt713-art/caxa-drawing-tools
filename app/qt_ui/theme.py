"""Light / Dark industrial QSS theme and HiDPI checkmark assets for Qt6."""

from __future__ import annotations

import sys
import tempfile
import ctypes
from pathlib import Path

from PySide6.QtCore import QEvent, QObject, QPointF, QRectF, Qt, QTimer
from PySide6.QtGui import (
    QColor,
    QFont,
    QIcon,
    QPainter,
    QPainterPath,
    QPalette,
    QPen,
    QPixmap,
)
from PySide6.QtWidgets import QApplication, QWidget

from qt_ui import DARK_PALETTE, LIGHT_PALETTE, resource_path, set_active_palette

THEME_MODES = (
    ("light", "浅色"),
    ("dark", "暗色"),
    ("system", "跟随系统"),
)
_THEME_MODE_KEYS = {key for key, _label in THEME_MODES}


def normalize_theme_mode(mode: str | None) -> str:
    value = str(mode or "").strip().lower()
    return value if value in _THEME_MODE_KEYS else "light"


def theme_mode_label(mode: str | None) -> str:
    norm = normalize_theme_mode(mode)
    for key, label in THEME_MODES:
        if key == norm:
            return label
    return "浅色"


def _detect_windows_dark_mode() -> bool | None:
    if sys.platform != "win32":
        return None
    try:
        import winreg

        with winreg.OpenKey(
            winreg.HKEY_CURRENT_USER,
            r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize",
        ) as key:
            value, _ = winreg.QueryValueEx(key, "AppsUseLightTheme")
            return int(value) == 0
    except Exception:
        return None


def resolve_theme_mode(
    mode: str | None, app: QApplication | None = None
) -> str:
    """Resolve user preference ('light' / 'dark' / 'system') to 'light' or 'dark'."""
    norm = normalize_theme_mode(mode)
    if norm in ("light", "dark"):
        return norm
    win_dark = _detect_windows_dark_mode()
    if win_dark is not None:
        return "dark" if win_dark else "light"
    target_app = app or QApplication.instance()
    if target_app is not None:
        try:
            hints = target_app.styleHints()
            if hints.colorScheme() == Qt.ColorScheme.Dark:
                return "dark"
        except Exception:
            pass
    return "light"


def _ensure_checkbox_assets(theme_name: str = "light") -> dict[str, str]:
    """Render crisp 2x checkmark PNGs per theme without needing QtSvg."""
    resolved = "dark" if theme_name == "dark" else "light"
    asset_dir = Path(tempfile.gettempdir()) / "caxa_qt_assets" / resolved
    asset_dir.mkdir(parents=True, exist_ok=True)
    if resolved == "dark":
        specs = {
            "checked": ("#2892b8", "#2892b8", "#ffffff", True),
            "checked_hover": ("#35a3cb", "#35a3cb", "#ffffff", True),
            "checked_disabled": ("#24495c", "#24495c", "#94a3b8", True),
            "unchecked": ("#18202a", "#4b5e75", "#ffffff", False),
            "unchecked_hover": ("#202c3a", "#38bdf8", "#ffffff", False),
            "unchecked_disabled": ("#141a22", "#2d3948", "#ffffff", False),
        }
    else:
        specs = {
            "checked": ("#00668a", "#00668a", "#ffffff", True),
            "checked_hover": ("#005775", "#005775", "#ffffff", True),
            "checked_disabled": ("#9ab8c7", "#9ab8c7", "#ffffff", True),
            "unchecked": ("#ffffff", "#8fa3b8", "#ffffff", False),
            "unchecked_hover": ("#f2f8fc", "#00668a", "#ffffff", False),
            "unchecked_disabled": ("#edf0f4", "#bcc8d4", "#ffffff", False),
        }
    paths: dict[str, str] = {}
    size = 32
    for name, (fill_hex, border_hex, tick_hex, draw_tick) in specs.items():
        out_path = asset_dir / ("%s_%s.png" % (resolved, name))
        if not out_path.is_file() or out_path.stat().st_size <= 0:
            pix = QPixmap(size, size)
            pix.fill(Qt.GlobalColor.transparent)
            painter = QPainter(pix)
            painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
            pen = QPen(QColor(border_hex), 2.5)
            painter.setPen(pen)
            painter.setBrush(QColor(fill_hex))
            painter.drawRoundedRect(
                QRectF(2.0, 2.0, size - 4.0, size - 4.0), 6.0, 6.0
            )
            if draw_tick:
                tick_pen = QPen(
                    QColor(tick_hex),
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


def _build_qpalette(p: dict[str, str]) -> QPalette:
    pal = QPalette()
    pal.setColor(QPalette.ColorRole.Window, QColor(p["workspace_bg"]))
    pal.setColor(QPalette.ColorRole.WindowText, QColor(p["text_primary"]))
    pal.setColor(QPalette.ColorRole.Base, QColor(p["panel_bg"]))
    pal.setColor(QPalette.ColorRole.AlternateBase, QColor(p["panel_alt_bg"]))
    pal.setColor(QPalette.ColorRole.ToolTipBase, QColor(p["tooltip_bg"]))
    pal.setColor(QPalette.ColorRole.ToolTipText, QColor(p["tooltip_fg"]))
    pal.setColor(QPalette.ColorRole.Text, QColor(p["text_primary"]))
    pal.setColor(QPalette.ColorRole.Button, QColor(p["toolbar_bg"]))
    pal.setColor(QPalette.ColorRole.ButtonText, QColor(p["text_primary"]))
    pal.setColor(QPalette.ColorRole.BrightText, QColor(p["primary_fg"]))
    pal.setColor(QPalette.ColorRole.Highlight, QColor(p["selection_bg"]))
    pal.setColor(QPalette.ColorRole.HighlightedText, QColor(p["selection_fg"]))
    pal.setColor(
        QPalette.ColorGroup.Disabled,
        QPalette.ColorRole.Text,
        QColor(p["text_disabled"]),
    )
    pal.setColor(
        QPalette.ColorGroup.Disabled,
        QPalette.ColorRole.ButtonText,
        QColor(p["text_disabled"]),
    )
    pal.setColor(
        QPalette.ColorGroup.Disabled,
        QPalette.ColorRole.WindowText,
        QColor(p["text_disabled"]),
    )
    return pal


def build_stylesheet(
    check_assets: dict[str, str],
    palette: dict[str, str] | None = None,
) -> str:
    """Build QSS matching the selected CAXA industrial palette."""
    p = palette or LIGHT_PALETTE
    return f"""
QMainWindow, QDialog {{
    background-color: {p['workspace_bg']};
    color: {p['text_primary']};
    font-family: "Segoe UI", "Microsoft YaHei UI", sans-serif;
    font-size: 9.5pt;
}}

QWidget#Workspace {{
    background-color: {p['workspace_bg']};
}}

QFrame#CardPanel, QWidget#CardPanel {{
    background-color: {p['panel_bg']};
    border: 1px solid {p['border']};
    border-radius: 6px;
}}

QLabel {{
    color: {p['text_primary']};
    background: transparent;
}}

QLabel#TitleLabel {{
    color: {p['text_heading']};
    font-size: 14pt;
    font-weight: 700;
}}

QLabel#SectionLabel {{
    color: {p['text_heading']};
    font-size: 10pt;
    font-weight: 700;
}}

QLabel#MutedLabel {{
    color: {p['text_muted']};
}}

QLabel#BadgeInfo {{
    background-color: {p['badge_info_bg']};
    color: {p['badge_info_fg']};
    border-radius: 4px;
    padding: 3px 8px;
    font-weight: 700;
}}

QLabel#BadgeFixture {{
    background-color: {p['badge_fixture_bg']};
    color: {p['badge_fixture_fg']};
    border-radius: 4px;
    padding: 3px 8px;
    font-weight: 700;
}}

QLabel#BadgeWarn {{
    background-color: {p['badge_warn_bg']};
    color: {p['badge_warn_fg']};
    border-radius: 4px;
    padding: 3px 8px;
    font-weight: 700;
}}

QTabWidget#MainTabs::pane {{
    border: 0px;
    background-color: {p['workspace_bg']};
}}

QTabWidget#MainTabs > QTabBar::tab {{
    background-color: {p['tab_bg']};
    color: {p['tab_fg']};
    border: 1px solid {p['input_border']};
    border-bottom: none;
    border-top-left-radius: 6px;
    border-top-right-radius: 6px;
    padding: 7px 20px;
    margin-right: 4px;
    margin-top: 6px;
    font-size: 10pt;
}}

QTabWidget#MainTabs > QTabBar::tab:hover {{
    background-color: {p['tab_hover_bg']};
    color: {p['text_heading']};
}}

QTabWidget#MainTabs > QTabBar::tab:selected {{
    background-color: {p['panel_bg']};
    color: {p['primary']};
    font-weight: 700;
    margin-top: 3px;
}}

QTabWidget#SubTabs::pane {{
    border: 1px solid {p['border']};
    border-radius: 4px;
    background-color: {p['panel_bg']};
}}

QTabWidget#SubTabs > QTabBar::tab {{
    background-color: {p['subtab_bg']};
    color: {p['tab_fg']};
    border: 1px solid {p['border']};
    border-bottom: none;
    border-top-left-radius: 4px;
    border-top-right-radius: 4px;
    padding: 5px 14px;
    margin-right: 3px;
}}

QTabWidget#SubTabs > QTabBar::tab:selected {{
    background-color: {p['panel_bg']};
    color: {p['primary']};
    font-weight: 700;
}}

QPushButton {{
    background-color: {p['toolbar_bg']};
    color: {p['text_primary']};
    border: 1px solid {p['input_border']};
    border-radius: 4px;
    padding: 5px 12px;
}}

QPushButton:hover {{
    background-color: {p['toolbar_hover']};
    border-color: {p['toolbar_hover_border']};
}}

QPushButton:pressed {{
    background-color: {p['toolbar_pressed']};
}}

QPushButton:disabled {{
    background-color: {p['toolbar_disabled_bg']};
    color: {p['text_disabled']};
    border-color: {p['toolbar_disabled_border']};
}}

QPushButton#PrimaryButton {{
    background-color: {p['primary']};
    color: {p['primary_fg']};
    border: 1px solid {p['primary']};
    font-weight: 600;
    padding: 6px 16px;
}}

QPushButton#PrimaryButton:hover {{
    background-color: {p['primary_hover']};
    border-color: {p['primary_hover']};
}}

QPushButton#PrimaryButton:pressed {{
    background-color: {p['primary_pressed']};
}}

QPushButton#PrimaryButton:disabled {{
    background-color: {p['primary_disabled_bg']};
    color: {p['primary_disabled_fg']};
    border-color: {p['input_border']};
}}

QPushButton[mini="true"] {{
    padding: 3px 9px;
}}

QPushButton[active="true"] {{
    background-color: {p['active_bg']};
    color: {p['active_fg']};
    border: 1px solid {p['active_border']};
    font-weight: 700;
}}

QLineEdit, QComboBox, QPlainTextEdit, QTextEdit {{
    background-color: {p['panel_bg']};
    color: {p['text_primary']};
    border: 1px solid {p['input_border']};
    border-radius: 4px;
    padding: 4px 7px;
    selection-background-color: {p['selection_bg']};
    selection-color: {p['selection_fg']};
}}

QLineEdit:focus, QComboBox:focus, QPlainTextEdit:focus, QTextEdit:focus {{
    border: 1px solid {p['primary']};
}}

QLineEdit:disabled, QComboBox:disabled, QPlainTextEdit:disabled, QTextEdit:disabled {{
    background-color: {p['input_disabled_bg']};
    color: {p['input_disabled_fg']};
}}

QComboBox::drop-down {{
    border: none;
    width: 22px;
}}

QComboBox QAbstractItemView {{
    background-color: {p['panel_bg']};
    color: {p['text_primary']};
    border: 1px solid {p['input_border']};
    selection-background-color: {p['selection_bg']};
    selection-color: {p['selection_fg']};
}}

QCheckBox, QRadioButton {{
    color: {p['text_primary']};
    spacing: 6px;
    background: transparent;
}}

QCheckBox:disabled, QRadioButton:disabled {{
    color: {p['text_disabled']};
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
    background-color: {p['panel_bg']};
    alternate-background-color: {p['panel_alt_bg']};
    color: {p['text_primary']};
    border: 1px solid {p['border']};
    border-radius: 4px;
    gridline-color: {p['gridline']};
    selection-background-color: {p['selection_bg']};
    selection-color: {p['selection_fg']};
    outline: none;
}}

QTreeView::item, QTableWidget::item, QTreeWidget::item {{
    padding: 4px 6px;
}}

QTreeView::item:selected, QTableWidget::item:selected, QTreeWidget::item:selected {{
    background-color: {p['selection_bg']};
    color: {p['selection_fg']};
}}

QHeaderView::section {{
    background-color: {p['header_bg']};
    color: {p['text_primary']};
    border: none;
    border-right: 1px solid {p['input_border']};
    border-bottom: 1px solid {p['input_border']};
    padding: 5px 8px;
    font-weight: 600;
}}

QSplitter::handle {{
    background-color: {p['border']};
}}

QSplitter::handle:horizontal {{
    width: 5px;
}}

QSplitter::handle:vertical {{
    height: 5px;
}}

QProgressBar {{
    border: 1px solid {p['input_border']};
    border-radius: 4px;
    background-color: {p['header_bg']};
    text-align: center;
    color: {p['text_primary']};
    max-height: 14px;
}}

QProgressBar::chunk {{
    background-color: {p['primary']};
    border-radius: 3px;
}}

QMenu {{
    background-color: {p['panel_bg']};
    border: 1px solid {p['input_border']};
    padding: 4px;
}}

QMenu::item {{
    padding: 5px 22px 5px 14px;
    color: {p['text_primary']};
    border-radius: 3px;
}}

QMenu::item:selected {{
    background-color: {p['selection_bg']};
    color: {p['selection_fg']};
}}

QMenu::item:disabled {{
    color: {p['menu_disabled']};
}}

QMenu::separator {{
    height: 1px;
    background-color: {p['border']};
    margin: 4px 6px;
}}

QToolTip {{
    background-color: {p['tooltip_bg']};
    color: {p['tooltip_fg']};
    border: 1px solid {p['tooltip_border']};
    padding: 4px 6px;
}}

QScrollBar:vertical {{
    background-color: {p['scrollbar_track']};
    width: 10px;
    margin: 0;
}}

QScrollBar::handle:vertical {{
    background-color: {p['scrollbar_handle']};
    border-radius: 4px;
    min-height: 24px;
}}

QScrollBar::handle:vertical:hover {{
    background-color: {p['scrollbar_handle_hover']};
}}

QScrollBar:horizontal {{
    background-color: {p['scrollbar_track']};
    height: 10px;
    margin: 0;
}}

QScrollBar::handle:horizontal {{
    background-color: {p['scrollbar_handle']};
    border-radius: 4px;
    min-width: 24px;
}}

QScrollBar::handle:horizontal:hover {{
    background-color: {p['scrollbar_handle_hover']};
}}

QScrollBar::add-line, QScrollBar::sub-line,
QScrollBar::add-page, QScrollBar::sub-page {{
    background: transparent;
    border: none;
    height: 0px;
    width: 0px;
}}
"""


def _colorref(color: str) -> int:
    """Convert #RRGGBB to Windows COLORREF (0x00BBGGRR)."""
    value = QColor(color)
    return int(value.red()) | (int(value.green()) << 8) | (int(value.blue()) << 16)


def apply_window_titlebar_theme(window, dark: bool) -> bool:
    """Apply dark native title-bar colors on Windows 10/11."""
    if sys.platform != "win32" or window is None:
        return False
    try:
        hwnd = int(window.winId())
        if hwnd <= 0:
            return False
        dwmapi = ctypes.windll.dwmapi
        dark_value = ctypes.c_int(1 if dark else 0)
        applied = False
        for attr in (20, 19):  # DWMWA_USE_IMMERSIVE_DARK_MODE (Win11/Win10)
            res = dwmapi.DwmSetWindowAttribute(
                ctypes.c_void_p(hwnd),
                ctypes.c_uint(attr),
                ctypes.byref(dark_value),
                ctypes.sizeof(dark_value),
            )
            if res == 0:
                applied = True

        # Windows 11 honors explicit caption colors even when the client
        # application theme or DWM immersive setting leaves a light frame.
        # Older Windows versions reject these attributes, which is harmless.
        default_color = 0xFFFFFFFF
        colors = (
            (35, _colorref(DARK_PALETTE["workspace_bg"]) if dark else default_color),  # caption
            (36, _colorref(DARK_PALETTE["text_primary"]) if dark else default_color),   # text
            (34, _colorref(DARK_PALETTE["border"]) if dark else default_color),         # border
        )
        for attr, color in colors:
            value = ctypes.c_int(color)
            res = dwmapi.DwmSetWindowAttribute(
                ctypes.c_void_p(hwnd),
                ctypes.c_uint(attr),
                ctypes.byref(value),
                ctypes.sizeof(value),
            )
            if res == 0:
                applied = True

        # Force a non-client frame repaint after changing caption attributes.
        try:
            SWP_NOSIZE = 0x0001
            SWP_NOMOVE = 0x0002
            SWP_NOZORDER = 0x0004
            SWP_FRAMECHANGED = 0x0020
            ctypes.windll.user32.SetWindowPos(
                ctypes.c_void_p(hwnd),
                None,
                0,
                0,
                0,
                0,
                SWP_NOSIZE | SWP_NOMOVE | SWP_NOZORDER | SWP_FRAMECHANGED,
            )
        except Exception:
            pass
        return applied
    except Exception:
        return False


class _NativeTitleBarFilter(QObject):
    """Apply the active theme to native title bars of future top-level windows."""

    def __init__(self, app: QApplication):
        super().__init__(app)
        self._dark = False

    def set_dark(self, dark: bool) -> None:
        self._dark = bool(dark)
        app = QApplication.instance()
        if app is None:
            return
        for widget in app.topLevelWidgets():
            if widget.isWindow():
                apply_window_titlebar_theme(widget, self._dark)

    def eventFilter(self, watched, event):  # noqa: N802
        if (
            event.type() == QEvent.Type.Show
            and isinstance(watched, QWidget)
            and watched.isWindow()
        ):
            apply_window_titlebar_theme(watched, self._dark)
            QTimer.singleShot(
                0,
                lambda window=watched, dark=self._dark: apply_window_titlebar_theme(
                    window, dark
                ),
            )
        return False


_native_titlebar_filter: _NativeTitleBarFilter | None = None


def apply_native_titlebar_theme(app: QApplication, dark: bool) -> None:
    """Keep the DWM title-bar mode synchronized with the Qt theme."""
    global _native_titlebar_filter
    if sys.platform != "win32":
        return
    if _native_titlebar_filter is None:
        _native_titlebar_filter = _NativeTitleBarFilter(app)
        app.installEventFilter(_native_titlebar_filter)
    _native_titlebar_filter.set_dark(dark)


def apply_qt_theme(
    app: QApplication,
    mode: str | None = "light",
    *,
    window=None,
) -> str:
    """Apply Fusion baseline + CAXA QSS stylesheet and return resolved theme ('light'|'dark')."""
    app.setStyle("Fusion")
    font = QFont("Segoe UI", 9)
    app.setFont(font)
    resolved = resolve_theme_mode(mode, app)
    palette = set_active_palette(resolved)
    app.setPalette(_build_qpalette(palette))
    assets = _ensure_checkbox_assets(resolved)
    app.setStyleSheet(build_stylesheet(assets, palette))
    apply_native_titlebar_theme(app, resolved == "dark")
    if window is not None:
        apply_window_titlebar_theme(window, resolved == "dark")
    return resolved


def load_app_icon() -> QIcon:
    """Load bundled application icon if available."""
    for rel in ("assets\\app-icon.ico", "assets\\app-icon.png"):
        path = resource_path(rel)
        if Path(path).is_file():
            icon = QIcon(path)
            if not icon.isNull():
                return icon
    return QIcon()
