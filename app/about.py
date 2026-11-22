"""Application identity and runtime details shown in Settings."""
from pathlib import Path

from PySide6.QtCore import QPointF, QRectF, Qt, QSysInfo, Signal, qVersion
from PySide6.QtGui import QColor, QIcon, QLinearGradient, QPainter, QPixmap, QRadialGradient
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget

from app.about_egg import LogoEgg
from core.version import stamp


class AboutPage(QWidget):
    back = Signal()

    def __init__(self, parent=None, *, back_text="返回设置"):
        super().__init__(parent)
        self.setObjectName("aboutPage")
        self.setAccessibleName("关于 VertexViewer")
        self.setStyleSheet("""
            QLabel { background: transparent; color: #e8edff; }
            QLabel#appName { font-size: 38px; font-weight: 650; color: #b9caff; }
            QLabel#version { font-size: 15px; color: #b2bede; }
            QFrame#details { background: rgba(130, 154, 225, 36); border: 1px solid rgba(179, 195, 245, 44); border-radius: 18px; }
            QFrame#details QLabel { border: none; background: transparent; }
            QLabel[role="caption"] { color: #b5c3e5; font-size: 13px; }
            QLabel[role="value"] { color: #f1f5ff; font-size: 16px; font-weight: 600; }
            QPushButton#back { color: #edf2ff; background: rgba(152, 176, 240, 20); border: 1px solid rgba(179, 195, 245, 44);
                              border-radius: 9px; padding: 7px 13px; }
            QPushButton#back:hover, QPushButton#back:focus { background: rgba(152, 176, 240, 58); }
            QPushButton#aboutLogo { padding: 0; background: transparent; border: 1px solid transparent; border-radius: 6px; }
            QPushButton#aboutLogo:focus { border-color: #8099cb; }
        """)
        main = QVBoxLayout(self)
        main.setContentsMargins(28, 20, 28, 24)
        main.setSpacing(0)
        self.back_button = QPushButton("‹  " + back_text)
        self.back_button.setAccessibleName(back_text)
        self.back_button.setObjectName("back")
        self.back_button.setCursor(Qt.PointingHandCursor)
        self.back_button.clicked.connect(self.back.emit)
        main.addWidget(self.back_button, 0, Qt.AlignLeft)
        main.addStretch(3)

        self.logo_image = QPixmap(str(Path(__file__).resolve().parents[1] / "assets/about-vertexviewer.png"))
        self.egg = LogoEgg(self)
        self.logo = QPushButton()
        self.logo.setObjectName("aboutLogo")
        self.logo.setAccessibleName("VertexViewer 软件标志")
        self.logo.setCursor(Qt.PointingHandCursor)
        self.logo.clicked.connect(self.egg.click)
        main.addWidget(self.logo, 0, Qt.AlignHCenter)
        main.addSpacing(16)
        name = QLabel("VertexViewer")
        name.setObjectName("appName")
        main.addWidget(name, 0, Qt.AlignCenter)
        main.addSpacing(6)
        version = QLabel(stamp())
        version.setObjectName("version")
        version.setTextInteractionFlags(Qt.TextSelectableByMouse)
        main.addWidget(version, 0, Qt.AlignCenter)
        main.addStretch(4)

        card = QFrame()
        card.setObjectName("details")
        card.setMaximumWidth(740)
        rows = QVBoxLayout(card)
        rows.setContentsMargins(22, 16, 22, 16)
        rows.setSpacing(8)
        for label, value in (("开发者", "PufferPan"), ("运行环境", QSysInfo.prettyProductName() + " · " + QSysInfo.currentCpuArchitecture()),
                             ("界面框架", f"Qt {qVersion()} · FluentPy")):
            row = QHBoxLayout()
            key = QLabel(label)
            key.setProperty("role", "caption")
            detail = QLabel(value)
            detail.setProperty("role", "value")
            detail.setWordWrap(True)
            detail.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
            row.addWidget(key)
            row.addWidget(detail, 1)
            rows.addLayout(row)
        bottom = QHBoxLayout()
        bottom.addStretch(1)
        bottom.addWidget(card, 12)
        bottom.addStretch(1)
        main.addLayout(bottom)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if not self.logo_image.isNull():
            # The artwork uses a 32-pixel grid. Keep its steps crisp at display scale.
            side = max(32, min(192, self.width() // 4, self.height() // 3) // 32 * 32)
            ratio = self.devicePixelRatioF()
            image = self.logo_image.scaledToWidth(round(side * ratio), Qt.FastTransformation)
            image.setDevicePixelRatio(ratio)
            self.logo.setIcon(QIcon(image))
            self.logo.setIconSize(self.logo_image.size().scaled(side, side, Qt.KeepAspectRatio))
            self.logo.setFixedSize(side + 4, side + 4)

    def hideEvent(self, event):
        self.egg.dismiss()
        super().hideEvent(event)

    def paintEvent(self, event):
        bounds = QRectF(self.rect())
        painter = QPainter(self)
        base = QLinearGradient(bounds.topLeft(), bounds.bottomRight())
        base.setColorAt(0, QColor("#111d50"))
        base.setColorAt(.58, QColor("#0d1941"))
        base.setColorAt(1, QColor("#070c1d"))
        painter.fillRect(bounds, base)
        glow = QRadialGradient(QPointF(self.width() * .73, self.height() * .34),
                               max(self.width(), self.height()) * .70)
        glow.setColorAt(0, QColor(61, 72, 167, 118))
        glow.setColorAt(1, QColor(33, 57, 124, 0))
        painter.fillRect(bounds, glow)

    def keyPressEvent(self, event):
        if event.key() == Qt.Key_Escape:
            if self.egg.windows:
                self.egg.dismiss()
            else:
                self.back.emit()
            event.accept()
            return
        super().keyPressEvent(event)
