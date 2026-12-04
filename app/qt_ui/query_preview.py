"""Interactive Qt6 QGraphicsView PDF preview widget for the read-only query page."""

from __future__ import annotations

import os
from typing import Any

from PySide6.QtCore import QRectF, Qt, Signal
from PySide6.QtGui import (
    QColor,
    QImage,
    QKeyEvent,
    QKeySequence,
    QPainter,
    QPixmap,
    QResizeEvent,
    QShortcut,
    QTransform,
    QWheelEvent,
)
from PySide6.QtWidgets import (
    QFrame,
    QGraphicsPixmapItem,
    QGraphicsScene,
    QGraphicsView,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from qt_ui import PALETTE


def _clamp(value: float, low: float, high: float) -> float:
    return max(low, min(high, value))


class _PreviewGraphicsView(QGraphicsView):
    """QGraphicsView with Ctrl+Wheel cursor zoom, Shift+Wheel H-scroll, and PgUp/PgDn."""

    ctrlZoomRequested = Signal(float, object)
    pageStepRequested = Signal(int)
    viewportResized = Signal()

    def __init__(self, scene: QGraphicsScene, parent: QWidget | None = None):
        super().__init__(scene, parent)
        self.setRenderHints(
            QPainter.RenderHint.Antialiasing
            | QPainter.RenderHint.SmoothPixmapTransform
        )
        self.setDragMode(QGraphicsView.DragMode.ScrollHandDrag)
        self.setTransformationAnchor(QGraphicsView.ViewportAnchor.NoAnchor)
        self.setResizeAnchor(QGraphicsView.ViewportAnchor.AnchorViewCenter)
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.setFrameShape(QFrame.Shape.StyledPanel)
        self.apply_theme()
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)

    def apply_theme(self) -> None:
        bg = PALETTE["preview_canvas_bg"]
        border = PALETTE["border"]
        self.setBackgroundBrush(QColor(bg))
        self.setStyleSheet(
            "QGraphicsView {"
            f"  background-color: {bg};"
            f"  border: 1px solid {border};"
            "  border-radius: 4px;"
            "}"
        )

    def wheelEvent(self, event: QWheelEvent) -> None:  # noqa: N802
        mods = event.modifiers()
        angle = event.angleDelta()
        pixel = event.pixelDelta()
        dy = angle.y() if angle.y() != 0 else pixel.y()
        dx = angle.x() if angle.x() != 0 else pixel.x()

        if mods & Qt.KeyboardModifier.ControlModifier:
            if dy != 0:
                steps = dy / 120.0
                factor = 1.15 ** steps
                self.ctrlZoomRequested.emit(factor, event.position())
            event.accept()
            return

        if mods & Qt.KeyboardModifier.ShiftModifier:
            delta = dx if dx != 0 else dy
            if delta != 0:
                hbar = self.horizontalScrollBar()
                step = max(24, hbar.singleStep() * 3)
                hbar.setValue(hbar.value() - int(round((delta / 120.0) * step)))
            event.accept()
            return

        if dy != 0:
            vbar = self.verticalScrollBar()
            step = max(24, vbar.singleStep() * 3)
            vbar.setValue(vbar.value() - int(round((dy / 120.0) * step)))
            event.accept()
            return

        super().wheelEvent(event)

    def keyPressEvent(self, event: QKeyEvent) -> None:  # noqa: N802
        if event.key() == Qt.Key.Key_PageUp:
            self.pageStepRequested.emit(-1)
            event.accept()
            return
        if event.key() == Qt.Key.Key_PageDown:
            self.pageStepRequested.emit(1)
            event.accept()
            return
        super().keyPressEvent(event)

    def resizeEvent(self, event: QResizeEvent) -> None:  # noqa: N802
        super().resizeEvent(event)
        self.viewportResized.emit()


class QtPdfPreviewWidget(QWidget):
    """Interactive PDF page preview with toolbar, rotation, zoom, and page-turn signals."""

    pageRequested = Signal(int)

    MIN_SCALE = 0.15
    MAX_SCALE = 3.5
    FIT_MAX_SCALE = 2.0

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self._preview_path = ""
        self._pdf_path = ""
        self._document_obj: dict[str, Any] | None = None
        self._label_suffix = ""
        self._page_index = 0
        self._page_count = 1
        self._rotation = 0
        self._zoom_mode = "fit"
        self._scale = 1.0
        self._source_pixmap = QPixmap()
        self._rotated_pixmap = QPixmap()

        self._build_ui()
        self._setup_shortcuts()

    def _build_ui(self) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(6)

        toolbar = QHBoxLayout()
        toolbar.setContentsMargins(0, 0, 0, 0)
        toolbar.setSpacing(4)

        # Page controls
        self.prev_page_button = self._mini_button("◀", width=30)
        self.prev_page_button.setToolTip("上一页 (PgUp)")
        self.prev_page_button.clicked.connect(
            lambda _checked=False: self.go_to_page(self._page_index - 1)
        )
        toolbar.addWidget(self.prev_page_button)

        self.page_label = QLabel("1 / 1 页", self)
        self.page_label.setObjectName("SectionLabel")
        self.page_label.setContentsMargins(3, 0, 3, 0)
        toolbar.addWidget(self.page_label)

        self.next_page_button = self._mini_button("▶", width=30)
        self.next_page_button.setToolTip("下一页 (PgDn)")
        self.next_page_button.clicked.connect(
            lambda _checked=False: self.go_to_page(self._page_index + 1)
        )
        toolbar.addWidget(self.next_page_button)

        toolbar.addSpacing(6)

        # Rotation controls
        self.rotate_left_button = self._mini_button("↺ 左转90°")
        self.rotate_left_button.clicked.connect(
            lambda _checked=False: self.rotate_by(-90)
        )
        toolbar.addWidget(self.rotate_left_button)

        self.rotate_right_button = self._mini_button("↻ 右转90°")
        self.rotate_right_button.clicked.connect(
            lambda _checked=False: self.rotate_by(90)
        )
        toolbar.addWidget(self.rotate_right_button)

        toolbar.addSpacing(6)

        # Zoom controls
        self.fit_button = self._mini_button("适应窗口")
        self.fit_button.clicked.connect(
            lambda _checked=False: self.fit_to_window()
        )
        toolbar.addWidget(self.fit_button)

        self.zoom_out_button = self._mini_button("−", width=30)
        self.zoom_out_button.clicked.connect(
            lambda _checked=False: self.zoom_by(1.0 / 1.25)
        )
        toolbar.addWidget(self.zoom_out_button)

        self.zoom_100_button = self._mini_button("100%")
        self.zoom_100_button.clicked.connect(
            lambda _checked=False: self.set_manual_scale(1.0)
        )
        toolbar.addWidget(self.zoom_100_button)

        self.zoom_in_button = self._mini_button("+", width=30)
        self.zoom_in_button.clicked.connect(
            lambda _checked=False: self.zoom_by(1.25)
        )
        toolbar.addWidget(self.zoom_in_button)

        self.zoom_label = QLabel("适应窗口", self)
        self.zoom_label.setObjectName("SectionLabel")
        self.zoom_label.setContentsMargins(4, 0, 2, 0)
        toolbar.addWidget(self.zoom_label)

        self.rotation_label = QLabel("", self)
        self.rotation_label.setObjectName("MutedLabel")
        self.rotation_label.setContentsMargins(4, 0, 0, 0)
        toolbar.addWidget(self.rotation_label)

        toolbar.addStretch(1)

        self.hint_label = QLabel(
            "PgUp/PgDn 翻页 · Ctrl+滚轮缩放 · 左键拖拽", self
        )
        self.hint_label.setObjectName("MutedLabel")
        toolbar.addWidget(self.hint_label)

        layout.addLayout(toolbar)

        self.scene = QGraphicsScene(self)
        self.pixmap_item = QGraphicsPixmapItem()
        self.pixmap_item.setTransformationMode(
            Qt.TransformationMode.SmoothTransformation
        )
        self.scene.addItem(self.pixmap_item)

        self.view = _PreviewGraphicsView(self.scene, self)
        self.view.ctrlZoomRequested.connect(self._on_ctrl_zoom)
        self.view.pageStepRequested.connect(self._on_page_step)
        self.view.viewportResized.connect(self._on_viewport_resized)
        layout.addWidget(self.view, 1)

        self._update_controls()

    def _mini_button(self, text: str, *, width: int | None = None) -> QPushButton:
        btn = QPushButton(text, self)
        btn.setProperty("mini", "true")
        if width is not None:
            btn.setFixedWidth(width)
        return btn

    def _setup_shortcuts(self) -> None:
        pg_up = QShortcut(QKeySequence(Qt.Key.Key_PageUp), self)
        pg_up.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
        pg_up.activated.connect(lambda: self.go_to_page(self._page_index - 1))

        pg_dn = QShortcut(QKeySequence(Qt.Key.Key_PageDown), self)
        pg_dn.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
        pg_dn.activated.connect(lambda: self.go_to_page(self._page_index + 1))

    @property
    def preview_path(self) -> str:
        return self._preview_path

    @property
    def pdf_path(self) -> str:
        return self._pdf_path

    @property
    def document_obj(self) -> dict[str, Any] | None:
        return self._document_obj

    @property
    def label_suffix(self) -> str:
        return self._label_suffix

    @property
    def page_index(self) -> int:
        return self._page_index

    @property
    def page_count(self) -> int:
        return self._page_count

    @property
    def rotation(self) -> int:
        return self._rotation

    @property
    def zoom_mode(self) -> str:
        return self._zoom_mode

    @property
    def scale(self) -> float:
        return self._scale

    def _is_same_pdf(
        self, document: dict[str, Any] | None, pdf_path: str
    ) -> bool:
        if pdf_path and self._pdf_path:
            try:
                if os.path.abspath(pdf_path) == os.path.abspath(self._pdf_path):
                    return True
            except OSError:
                if pdf_path == self._pdf_path:
                    return True
        if document is not None and self._document_obj is not None:
            if document is self._document_obj:
                return True
            k1 = (
                int(document.get("class_id") or 0),
                int(document.get("object_id") or 0),
            )
            k2 = (
                int(self._document_obj.get("class_id") or 0),
                int(self._document_obj.get("object_id") or 0),
            )
            if k1[1] > 0 and k1 == k2:
                return True
        return False

    def _load_pixmap_from_path(self, image_path: str) -> QPixmap:
        pix = QPixmap(image_path)
        if not pix.isNull():
            return pix
        try:
            from PIL import Image

            with Image.open(image_path) as img:
                rgb = img.convert("RGBA")
                data = rgb.tobytes("raw", "RGBA")
                qimg = QImage(
                    data,
                    rgb.width,
                    rgb.height,
                    rgb.width * 4,
                    QImage.Format.Format_RGBA8888,
                ).copy()
                return QPixmap.fromImage(qimg)
        except Exception:
            return QPixmap()

    def set_preview(
        self,
        preview_path: str,
        *,
        document: dict[str, Any] | None = None,
        label_suffix: str = "",
        pdf_path: str = "",
        page_index: int = 0,
        page_count: int = 1,
        preserve_view: bool | None = None,
    ) -> bool:
        """Load a rendered page image into the preview scene."""
        if preserve_view is None:
            preserve = not self._source_pixmap.isNull() and self._is_same_pdf(
                document, str(pdf_path or "")
            )
        else:
            preserve = bool(preserve_view)

        pixmap = self._load_pixmap_from_path(str(preview_path or ""))
        if pixmap.isNull():
            return False

        if not preserve:
            self._rotation = 0
            self._zoom_mode = "fit"
            self._scale = 1.0

        self._preview_path = str(preview_path or "")
        self._pdf_path = str(pdf_path or "")
        self._document_obj = document
        self._label_suffix = str(label_suffix or "")
        self._page_count = max(1, int(page_count))
        self._page_index = max(0, min(int(page_index), self._page_count - 1))
        self._source_pixmap = pixmap

        self._rebuild_rotated_pixmap()
        self._apply_transform()
        self._update_controls()
        return True

    def clear_preview(self) -> None:
        self._preview_path = ""
        self._pdf_path = ""
        self._document_obj = None
        self._label_suffix = ""
        self._page_index = 0
        self._page_count = 1
        self._rotation = 0
        self._zoom_mode = "fit"
        self._scale = 1.0
        self._source_pixmap = QPixmap()
        self._rotated_pixmap = QPixmap()
        self.pixmap_item.setPixmap(QPixmap())
        self.scene.setSceneRect(QRectF())
        self.view.resetTransform()
        self._update_controls()

    def go_to_page(self, target_index: int) -> None:
        if self._source_pixmap.isNull() and self._document_obj is None:
            return
        if target_index < 0 or target_index >= self._page_count:
            return
        if target_index == self._page_index and not self._source_pixmap.isNull():
            return
        self.pageRequested.emit(int(target_index))

    def _on_page_step(self, step: int) -> None:
        self.go_to_page(self._page_index + int(step))

    def rotate_by(self, delta_degrees: int) -> None:
        if self._source_pixmap.isNull():
            return
        self._rotation = (self._rotation + int(delta_degrees)) % 360
        self._rebuild_rotated_pixmap()
        self._apply_transform()
        self._update_controls()

    def rotate_left(self) -> None:
        self.rotate_by(-90)

    def rotate_right(self) -> None:
        self.rotate_by(90)

    def fit_to_window(self) -> None:
        self._zoom_mode = "fit"
        if not self._rotated_pixmap.isNull():
            self._apply_transform()
        self._update_controls()

    def set_manual_scale(self, scale: float) -> None:
        self._zoom_mode = "manual"
        self._scale = _clamp(float(scale), self.MIN_SCALE, self.MAX_SCALE)
        if not self._rotated_pixmap.isNull():
            self._apply_transform()
        self._update_controls()

    def zoom_by(self, factor: float) -> None:
        base = self._scale or 1.0
        self.set_manual_scale(base * float(factor))

    def _on_ctrl_zoom(self, factor: float, viewport_pos) -> None:
        if self._rotated_pixmap.isNull():
            return
        old_scene_pos = self.view.mapToScene(viewport_pos.toPoint())
        self._zoom_mode = "manual"
        self._scale = _clamp(
            (self._scale or 1.0) * float(factor),
            self.MIN_SCALE,
            self.MAX_SCALE,
        )
        self._apply_transform()
        new_view_pos = self.view.mapFromScene(old_scene_pos)
        delta = new_view_pos - viewport_pos.toPoint()
        hbar = self.view.horizontalScrollBar()
        vbar = self.view.verticalScrollBar()
        hbar.setValue(hbar.value() + delta.x())
        vbar.setValue(vbar.value() + delta.y())
        self._update_controls()

    def _on_viewport_resized(self) -> None:
        if self._zoom_mode == "fit" and not self._rotated_pixmap.isNull():
            self._apply_transform()
            self._update_controls()

    def _rebuild_rotated_pixmap(self) -> None:
        if self._source_pixmap.isNull():
            self._rotated_pixmap = QPixmap()
            self.pixmap_item.setPixmap(QPixmap())
            self.scene.setSceneRect(QRectF())
            return
        rot = self._rotation % 360
        if rot == 0:
            self._rotated_pixmap = self._source_pixmap
        else:
            self._rotated_pixmap = self._source_pixmap.transformed(
                QTransform().rotate(rot),
                Qt.TransformationMode.SmoothTransformation,
            )
        self.pixmap_item.setPixmap(self._rotated_pixmap)
        self.pixmap_item.setTransformationMode(
            Qt.TransformationMode.SmoothTransformation
        )
        self.scene.setSceneRect(QRectF(self._rotated_pixmap.rect()))

    def _compute_fit_scale(self) -> float:
        if self._rotated_pixmap.isNull():
            return 1.0
        src_w = self._rotated_pixmap.width()
        src_h = self._rotated_pixmap.height()
        if src_w <= 0 or src_h <= 0:
            return 1.0
        vp = self.view.viewport()
        vp_w = vp.width()
        vp_h = vp.height()
        if vp_w < 60:
            vp_w = max(560, self.width() - 28)
        if vp_h < 60:
            vp_h = max(280, self.height() - 56)
        avail_w = max(200, vp_w - 20)
        avail_h = max(160, vp_h - 20)
        scale = min(avail_w / float(src_w), avail_h / float(src_h), self.FIT_MAX_SCALE)
        return max(self.MIN_SCALE, scale)

    def _apply_transform(self) -> None:
        if self._rotated_pixmap.isNull():
            self.view.resetTransform()
            return
        if self._zoom_mode == "fit":
            self._scale = self._compute_fit_scale()
        scale = self._scale
        self.view.setTransform(QTransform.fromScale(scale, scale))
        self.view.setDragMode(QGraphicsView.DragMode.ScrollHandDrag)

    def _update_controls(self) -> None:
        has_image = not self._source_pixmap.isNull()
        self.prev_page_button.setEnabled(has_image and self._page_index > 0)
        self.next_page_button.setEnabled(
            has_image and self._page_index < self._page_count - 1
        )
        self.page_label.setText("%d / %d 页" % (self._page_index + 1, self._page_count))

        for btn in (
            self.rotate_left_button,
            self.rotate_right_button,
            self.fit_button,
            self.zoom_out_button,
            self.zoom_100_button,
            self.zoom_in_button,
        ):
            btn.setEnabled(has_image)

        pct = int(round((self._scale or 1.0) * 100))
        if self._zoom_mode == "fit":
            self.zoom_label.setText("适应 (%d%%)" % pct)
        else:
            self.zoom_label.setText("%d%%" % pct)

        rot = self._rotation % 360
        self.rotation_label.setText(("旋转 %d°" % rot) if rot else "")

    def apply_theme(self) -> None:
        self.view.apply_theme()
