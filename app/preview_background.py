"""Shared background controls for all model and animation previews."""
from __future__ import annotations

import os

from PySide6.QtCore import QObject, QSize, Qt, Signal
from PySide6.QtGui import QColorSpace, QImage, QImageReader

from app.fluent_api import QColor, QColorDialog, ComboBox, QFileDialog, PushButton, QVBoxLayout, QWidget
from app.processing import busy
from core import loader
from core.preview_background import BACKGROUND_LABELS, DEFAULT_COLOR


def read_background_image(path: str) -> QImage:
    reader = QImageReader(path)
    reader.setAutoTransform(True)
    size = reader.size()
    limit = QSize(4096, 4096)
    if size.isValid() and max(size.width(), size.height()) > limit.width():
        reader.setScaledSize(size.scaled(limit, Qt.KeepAspectRatio))
    image = reader.read()
    if image.isNull():
        raise ValueError(f"{os.path.basename(path)} · {reader.errorString()}")
    if max(image.width(), image.height()) > limit.width():
        image = image.scaled(limit, Qt.KeepAspectRatio, Qt.SmoothTransformation)
    srgb = QColorSpace(QColorSpace.NamedColorSpace.SRgb)
    if image.colorSpace().isValid() and image.colorSpace() != srgb:
        image = image.convertedToColorSpace(srgb)
    return image.convertToFormat(QImage.Format_RGBA8888_Premultiplied)


class PreviewBackground(QObject):
    changed = Signal()

    def __init__(self, window):
        super().__init__(window)
        self.window = window
        self.kind = "studio"
        self.color = QColor(*DEFAULT_COLOR)
        self.path = ""
        self.image = None

    def restore(self):
        saved = loader._read_config().get("preview_background")
        if not isinstance(saved, dict):
            return
        kind = saved.get("kind")
        color = saved.get("color")
        if isinstance(color, str) and QColor.isValidColorName(color):
            self.color = QColor(color).toRgb()
        self.path = saved.get("path") if isinstance(saved.get("path"), str) else ""
        self.kind = kind if isinstance(kind, str) and kind in BACKGROUND_LABELS else "studio"
        self.image = None
        if self.kind == "image":
            try:
                self.image = read_background_image(self.path)
            except ValueError as exc:
                self.kind = "color"
                self.window.toast("上次的背景图片无法读取，已使用纯色", str(exc), ok=False)
        self.changed.emit()

    def apply(self, kind, *, color=None, path=None):
        if kind not in BACKGROUND_LABELS:
            raise ValueError(f"未知的背景类型 {kind}")
        selected_path = os.path.abspath(path) if path else self.path
        image = None
        if kind == "image":
            if not selected_path:
                raise ValueError("请先选择一张背景图片")
            with busy(self.window, "正在读取背景图片…"):
                image = read_background_image(selected_path)
        self.kind = kind
        self.image = image
        self.path = selected_path
        if color is not None:
            self.color = QColor(color)
        self.changed.emit()
        config = loader._read_config()
        config["preview_background"] = dict(kind=kind, color=self.color.name(), path=self.path)
        try:
            loader._write_config(config, strict=True)
        except OSError as exc:
            self.window.toast("背景已应用，保存设置失败", str(exc), ok=False)
        self.window.status(f"预览背景 · {BACKGROUND_LABELS[kind]}")

    def choose(self, kind, parent):
        try:
            if kind == "color":
                color = QColorDialog.getColor(self.color, parent, "选择预览背景颜色")
                if color.isValid():
                    self.apply(kind, color=color)
            elif kind == "image":
                path, _ = QFileDialog.getOpenFileName(
                    parent, "选择预览背景图片", self.path,
                    "图片 (*.png *.jpg *.jpeg *.webp *.bmp);;所有文件 (*)")
                if path:
                    self.apply(kind, path=path)
            else:
                self.apply(kind)
        except ValueError as exc:
            self.window.toast("背景不可用", str(exc), ok=False)


class BackgroundPicker(QWidget):
    def __init__(self, background, parent=None):
        super().__init__(parent)
        self.background = background
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        self.combo = ComboBox(self)
        self.combo.setAccessibleName("预览背景")
        for key, label in BACKGROUND_LABELS.items():
            self.combo.addItem(label, userData=key)
        layout.addWidget(self.combo)
        self.edit = PushButton(self)
        layout.addWidget(self.edit)
        self.combo.currentIndexChanged.connect(self._select)
        self.edit.clicked.connect(lambda: self.background.choose(self.background.kind, self))
        background.changed.connect(self.refresh)
        self.refresh()

    def _select(self, index):
        if index >= 0:
            self.background.choose(self.combo.itemData(index), self)
            self.refresh()  # restore the previous selection after a cancelled picker

    def refresh(self):
        background = self.background
        blocked = self.combo.blockSignals(True)
        try:
            self.combo.setCurrentIndex(self.combo.findData(background.kind))
        finally:
            self.combo.blockSignals(blocked)
        self.edit.setVisible(background.kind in ("color", "image"))
        if background.kind == "color":
            self.edit.setText(f"更换颜色 · {background.color.name().upper()}")
            self.edit.setToolTip("")
        elif background.kind == "image":
            self.edit.setText("更换背景图片…")
            self.edit.setToolTip(background.path)
