"""The last two scenes of the disclaimer copy Easter egg."""
from math import sin

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QColor, QFont, QPainter, QPainterPath
from PySide6.QtWidgets import QDialog, QHBoxLayout, QLabel, QPushButton, QVBoxLayout


class InkScreen(QDialog):
    def __init__(self, owner):
        super().__init__(owner, Qt.Dialog | Qt.FramelessWindowHint)
        self.setWindowTitle("不能复制")
        self.setAccessibleName("手写字彩蛋，按 Esc 返回阅读")
        self.setWindowModality(Qt.WindowModal)
        self.setScreen(owner.screen())
        self.setGeometry(owner.screen().geometry())
        self.letters = []

    def reveal(self, letter):
        font = QFont()
        font.setFamilies(["KaiTi", "楷体", "STKaiti", "FangSong", "serif"])
        font.setPixelSize(256)
        path = QPainterPath()
        path.addText(0, 0, font, letter)
        phase = len(self.letters) * 1.43
        for i in range(path.elementCount()):
            point = path.elementAt(i)
            x, y = point.x, point.y
            path.setElementPositionAt(i, x - .11*y + 11*sin(y/42 + phase), y + 9*sin(x/52 - phase))
        self.letters.append(path)
        self.update()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.fillRect(self.rect(), Qt.black)
        painter.setRenderHint(QPainter.Antialiasing)
        cell = min(self.width() * .205, self.height() * .39)
        for i, path in enumerate(self.letters):
            box = path.boundingRect()
            painter.save()
            painter.translate(self.width()/2 + (i - 1.5)*cell, self.height()*.49)
            painter.rotate((-9, 5, -5, 8)[i])
            scale = .86 * cell / max(1, box.width(), box.height())
            painter.scale(scale, scale)
            painter.translate(-box.center())
            painter.fillPath(path, QColor("#ff3946"))
            painter.restore()
        if self.letters:
            painter.setPen(QColor("#a4a3a1"))
            painter.drawText(self.rect().adjusted(0, 0, 0, -26), Qt.AlignBottom | Qt.AlignHCenter, "Esc 返回阅读")


class CopyInvite(QDialog):
    def __init__(self, owner):
        super().__init__(owner)
        self.setWindowTitle("确认码")
        self.setWindowModality(Qt.WindowModal)
        self.open_timer = QTimer(self)
        self.open_timer.setSingleShot(True)
        self.open_timer.setTimerType(Qt.PreciseTimer)
        self.open_timer.setInterval(2000)
        self.open_timer.timeout.connect(self.accept)
        body = QVBoxLayout(self)
        body.setContentsMargins(26, 22, 26, 20)
        body.setSpacing(20)
        message = QLabel("你那么想点复制是吧！来点这里！")
        message.setStyleSheet("font-size: 20px; font-weight: 600;")
        body.addWidget(message)
        body.addWidget(QLabel("2 秒后自动打开河豚潘的 B 站主页，按 Esc 可取消。"))
        actions = QHBoxLayout()
        actions.addStretch()
        leave = QPushButton("返回阅读（Esc）")
        leave.clicked.connect(self.reject)
        leave.setDefault(True)
        actions.addWidget(leave)
        self.visit = QPushButton("立即打开主页")
        self.visit.clicked.connect(self.accept)
        self.visit.setAutoDefault(False)
        self.visit.setCursor(Qt.PointingHandCursor)
        actions.addWidget(self.visit)
        body.addLayout(actions)
        leave.setFocus()

    def paintEvent(self, event):
        super().paintEvent(event)
        if self.isVisible() and not self.open_timer.isActive():
            self.open_timer.start()

    def hideEvent(self, event):
        self.open_timer.stop()
        super().hideEvent(event)
