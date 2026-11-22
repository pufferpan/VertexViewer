"""Scrolling production and testing credits shown from Settings."""
from __future__ import annotations

import json
from pathlib import Path

from fluentpy import widgets as W
from PySide6.QtCore import QEvent, QEasingCurve, QPropertyAnimation, QRect, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QColor, QDesktopServices, QFont, QImageReader, QLinearGradient, QPainter, QPixmap
from PySide6.QtWidgets import (QApplication, QFrame, QGridLayout, QLabel, QPushButton, QScrollArea,
                               QSizePolicy, QVBoxLayout, QWidget)

from app.transitions import SurfaceWindow
from app.wizard import _asset


def credit_entries():
    try:
        rows = json.loads(Path(_asset("credits.json")).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    if not isinstance(rows, list):
        return []
    valid = [row for row in rows if isinstance(row, dict) and str(row.get("name", "")).strip()]
    return sorted(valid, key=lambda row: str(row.get("sort_key") or row["name"]).casefold())


class CreditsArtwork(QWidget):
    def __init__(self, parent):
        super().__init__(parent)
        self.setAccessibleName("VertexViewer 制作信息与测试团队")
        self.setAccessibleDescription("制作时间 10月1日至11月22日，52天。Logo 制作 Xu_Train，开发 PufferPan。测试团队：诊断报告.txt，战场指挥官，×8。")
        self.intro = self._read("intro.png", QRect(540, 550, 2760, 1060))
        self.team = self._read("team.png", QRect(0, 944, 3840, 472))
        self.banner = self._read("roster.png", QRect(0, 128, 3840, 240))
        self.intro_height = self.team_height = self.banner_height = 0

    @staticmethod
    def _read(name, crop):
        reader = QImageReader(_asset("credits/" + name))
        reader.setClipRect(crop)
        image = reader.read()
        if image.isNull():
            raise OSError(f"无法读取感谢名单素材 {name}（{reader.errorString()}）")
        return QPixmap.fromImage(image)

    def fit(self, width, viewport_height):
        self.intro_height = max(340, viewport_height)
        self.team_height = max(190, round(width * .132))
        self.banner_height = max(80, round(width * .063))
        self.setFixedHeight(self.intro_height + self.team_height + self.banner_height)

    def _compact_intro(self, painter, area):
        width = area.width()
        left = max(20, round(width * .09))
        inner = width - 2 * left
        row_height = min(62, area.height() // 7)
        top = (area.height() - 4 * row_height) // 2
        font = QFont("Segoe UI")
        font.setBold(True)
        font.setPixelSize(min(52, max(32, width // 18)))
        painter.setFont(font)
        painter.setPen(QColor("#ebedef"))
        painter.drawText(QRect(left, top, inner, row_height), Qt.AlignCenter, "VertexViewer")
        top += row_height + 10
        painter.setPen(QColor("#286052"))
        painter.drawLine(left, top, left + inner, top)
        for label, value in (("制作时间（10月1日至11月22日）", "52天"),
                             ("LogoMadeBy", "Xu_Train"), ("Made By", "PufferPan")):
            rect = QRect(left, top, inner, row_height)
            font.setBold(False)
            font.setPixelSize(13 if width < 600 else 16)
            painter.setFont(font)
            painter.setPen(QColor("#a0a7a9"))
            painter.drawText(rect, Qt.AlignLeft | Qt.AlignVCenter, label)
            font.setPixelSize(22 if width < 600 else 27)
            painter.setFont(font)
            painter.setPen(QColor("#e1e5e6"))
            painter.drawText(rect, Qt.AlignRight | Qt.AlignVCenter, value)
            top += row_height

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.SmoothPixmapTransform)
        w, h = self.width(), self.intro_height
        painter.fillRect(self.rect(), QColor("#0e1519"))
        intro = QRect(0, 0, w, h)
        if intro.intersects(event.rect()):
            painter.fillRect(intro, Qt.black)
            if w >= 960:
                width = min(w - 40, max(1030, round(w * .72)))
                size = self.intro.size().scaled(width, round(h * .78), Qt.KeepAspectRatio)
                target = QRect(0, 0, size.width(), size.height())
                target.moveCenter(intro.center())
                painter.drawPixmap(target, self.intro)
            else:
                self._compact_intro(painter, intro)
            fade = QLinearGradient(0, h * .84, 0, h)
            fade.setColorAt(0, Qt.black)
            fade.setColorAt(1, QColor("#0e1519"))
            painter.fillRect(0, round(h * .84), w, h - round(h * .84), fade)
        top = h
        for image, height in ((self.team, self.team_height), (self.banner, self.banner_height)):
            # Keep the emblem and lettering legible on narrow screens. Only the sides crop.
            scale = max(w / image.width(), .32)
            width, drawn = round(image.width() * scale), round(image.height() * scale)
            rect = QRect((w - width) // 2, top + (height - drawn) // 2, width, drawn)
            if rect.intersects(event.rect()):
                painter.drawPixmap(rect, image)
            top += height


class CreditsWindow(SurfaceWindow):
    finished = Signal()

    def __init__(self):
        super().__init__()
        self.setWindowTitle("VertexViewer · 感谢名单")
        self._closing = self._opened = False
        self._holding_bar = False
        self._page_size = None
        self.panel = QWidget(self)
        self.panel.setObjectName("creditsPanel")
        self.scroll = QScrollArea(self.panel)
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.NoFrame)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.scroll.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOn)
        self.scroll.setVerticalScrollBar(W.FluentScrollBar(Qt.Vertical, self.scroll))
        self.list_body = QWidget()
        self.list_body.setObjectName("creditsList")
        self.scroll.setStyleSheet("QScrollArea, QWidget#creditsList { background: #0e1519; border: none; }")
        self.scroll.setWidget(self.list_body)
        layout = QVBoxLayout(self.list_body)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        self.art = CreditsArtwork(self.list_body)
        layout.addWidget(self.art)
        self.members = QWidget()
        self.grid = QGridLayout(self.members)
        self.grid.setAlignment(Qt.AlignTop)
        self.grid.setHorizontalSpacing(14)
        self.entries = credit_entries()
        self.rows = []
        for row in self.entries:
            name = self._label(str(row["name"]), "memberName")
            message = str(row.get("description", ""))
            if message.startswith(("https://", "http://")):
                detail = QPushButton(message, self.members)
                detail.setObjectName("memberLink")
                detail.setFlat(True)
                detail.setCursor(Qt.PointingHandCursor)
                detail.clicked.connect(lambda checked=False, url=message: QDesktopServices.openUrl(QUrl(url)))
                detail.setToolTip(message)
            else:
                detail = self._label(message, "memberMessage")
            self.rows.append((name, detail))
        layout.addWidget(self.members)
        self.back_button = QPushButton("返回", self.list_body)
        self.back_button.setStyleSheet("""
            QPushButton { color: #bcf8df; background: #102321; border: 1px solid #308764; border-radius: 3px; font-size: 15px; }
            QPushButton:hover, QPushButton:focus { background: #164034; border-color: #6de1ab; }
            QPushButton:pressed { background: #0b2b22; }
        """)
        self.back_button.setAccessibleName("返回")
        self.back_button.setFixedSize(124, 42)
        self.back_button.setCursor(Qt.PointingHandCursor)
        self.back_button.clicked.connect(self.close)
        layout.addWidget(self.back_button, 0, Qt.AlignHCenter)
        layout.addSpacing(42)

        self._bar = self.scroll.verticalScrollBar()
        self.roll = QPropertyAnimation(self._bar, b"value", self)
        self.roll.setEasingCurve(QEasingCurve.Linear)
        self.resume_timer = QTimer(self)
        self.resume_timer.setSingleShot(True)
        self.resume_timer.timeout.connect(self._start_roll)
        self._bar.actionTriggered.connect(self._pause_roll)
        self._bar.rangeChanged.connect(self._range_changed)
        for widget in (self.scroll, self.scroll.viewport(), self._bar):
            widget.installEventFilter(self)

    def _label(self, text, name):
        label = QLabel(text, self.members)
        label.setObjectName(name)
        label.setTextFormat(Qt.PlainText)
        label.setTextInteractionFlags(Qt.TextSelectableByMouse)
        label.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Preferred)
        label.setWordWrap(True)
        return label

    def _fit_page(self, width, height):
        self.art.fit(width, height)
        self.members.setMinimumHeight(round(height * .71))
        two_columns = width >= 1120
        inset = max(18, round(width * (.12 if two_columns else .055)))
        self.grid.setContentsMargins(inset, max(32, round(height * .14)), inset, max(42, round(height * .07)))
        self.grid.setVerticalSpacing(max(15, round(width * .014)))
        font = min(27, max(15, round(width * .010)))
        self.members.setStyleSheet(
            f"QLabel#memberName {{ color: #a1aaad; font-size: {max(13, font - 2)}px; }}"
            f"QLabel#memberMessage {{ color: #e7edee; font-size: {font}px; }}"
            f"QPushButton#memberLink {{ text-align: left; border: 0; padding: 0; color: #8be7c2; font-size: {font}px; }}"
            "QPushButton#memberLink:hover, QPushButton#memberLink:focus { color: white; text-decoration: underline; }")
        self.grid.setColumnMinimumWidth(0, round(width * .087) if two_columns else 0)
        self.grid.setColumnMinimumWidth(1, round(width * .182) if two_columns else 0)
        self.grid.setColumnMinimumWidth(3, round(width * .070) if two_columns else 0)
        self.grid.setColumnStretch(1, int(not two_columns))
        self.grid.setColumnStretch(4, int(two_columns))
        self.grid.setColumnMinimumWidth(2, round(width * .012) if two_columns else 0)
        per_column = (len(self.rows) + 1) // 2 if two_columns else len(self.rows)
        for i, (name, detail) in enumerate(self.rows):
            row = i % per_column
            col = 3 * (i // per_column)
            self.grid.addWidget(name, row, col, Qt.AlignRight | Qt.AlignTop)
            align = Qt.AlignTop if isinstance(detail, QLabel) else Qt.AlignLeft | Qt.AlignTop
            self.grid.addWidget(detail, row, col + 1, align)

    def _layout_surface(self):
        if not hasattr(self, "art"):
            return
        rect = self.surfaceRect
        self.panel.setGeometry(rect)
        # Clip the full-size page during the opening animation without reflowing its text.
        self.scroll.setGeometry(-rect.x(), -rect.y(), self.width(), self.height())
        size = (self.scroll.viewport().width(), self.scroll.viewport().height())
        if size != self._page_size and min(size) > 0:
            self._page_size = size
            self._fit_page(*size)

    def start(self, screen=None):
        screen = screen or QApplication.primaryScreen()
        area = screen.availableGeometry() if screen else QRect(0, 0, 1500, 940)
        self.setGeometry(area)
        width, height = min(760, area.width()), min(470, area.height())
        self.surfaceRect = QRect((area.width() - width) // 2, (area.height() - height) // 2, width, height)
        self.show()
        self.raise_()
        self.activateWindow()
        self.scroll.setFocus()
        self.scroll.verticalScrollBar().setValue(0)
        self.animate_surface(self.rect(), 540, self._finish_open)

    def _finish_open(self):
        self._opened = True
        self._start_roll()

    def _start_roll(self):
        if not self._opened or self._closing or self._holding_bar or self.resume_timer.isActive():
            return
        bar = self.scroll.verticalScrollBar()
        distance = bar.maximum() - bar.value()
        self.roll.stop()
        if distance > 0:
            self.roll.setStartValue(bar.value())
            self.roll.setEndValue(bar.maximum())
            self.roll.setDuration(max(1000, round(1000 * distance / max(36, self.scroll.viewport().height() * .095))))
            self.roll.start()

    def _range_changed(self, *_):
        # Qt finishes updating the scroll position after emitting rangeChanged.
        if self._opened and not self._closing and not self._holding_bar and not self.resume_timer.isActive():
            self.resume_timer.start(0)

    def _pause_roll(self, *_):
        self.roll.stop()
        if not self._holding_bar and not self._closing:
            self.resume_timer.start(1500)

    def eventFilter(self, source, event):
        kind = event.type()
        if source is self._bar:
            # FluentScrollBar handles dragging itself without emitting sliderPressed.
            if kind in (QEvent.MouseButtonPress, QEvent.MouseButtonDblClick) and event.button() == Qt.LeftButton:
                self._holding_bar = True
                self.resume_timer.stop()
                self.roll.stop()
            elif self._holding_bar and (kind == QEvent.UngrabMouse or
                    (kind == QEvent.MouseButtonRelease and event.button() == Qt.LeftButton)):
                self._holding_bar = False
                self._pause_roll()
        if kind == QEvent.Wheel or (kind == QEvent.KeyPress and event.key() in
                (Qt.Key_PageUp, Qt.Key_PageDown, Qt.Key_Up, Qt.Key_Down, Qt.Key_Home, Qt.Key_End)):
            self._pause_roll()
        return super().eventFilter(source, event)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if self._opened and not self._closing:
            self.surfaceRect = self.rect()
            self._range_changed()

    def closeEvent(self, event):
        if self._closing:
            event.accept()
            return
        event.ignore()
        self._closing = True
        self.resume_timer.stop()
        self.roll.stop()
        width, height = min(560, self.width()), min(346, self.height())
        target = QRect((self.width() - width) // 2, (self.height() - height) // 2, width, height)
        self.animate_surface(target, 300, self._done)

    def _done(self):
        self.hide()
        self.close()
        self.finished.emit()

    def keyPressEvent(self, event):
        if event.key() in (Qt.Key_Escape, Qt.Key_Enter, Qt.Key_Return):
            self.close()
        else:
            super().keyPressEvent(event)


def show_credits(owner):
    window = getattr(owner, "_credits", None)
    if window is not None:
        window.raise_()
        window.activateWindow()
        return
    window = owner._credits = CreditsWindow()

    def done():
        owner._credits = None
        window.deleteLater()

    window.finished.connect(done)
    owner.destroyed.connect(window.close)
    window.start(owner.screen())
