"""Bouncing PufferPan windows for the About logo."""
import random
from pathlib import Path

from PySide6.QtCore import QElapsedTimer, QObject, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QDesktopServices, QPixmap, QShortcut
from PySide6.QtWidgets import QFrame, QLabel, QPushButton, QVBoxLayout


def _bounce(position, speed, seconds, low, high):
    if high <= low:
        return low, speed
    position = max(low, min(position, high)) + speed * seconds
    if position <= low:
        return min(high, 2 * low - position), abs(speed)
    if position >= high:
        return max(low, 2 * high - position), -abs(speed)
    return position, speed


class BouncingLogo(QFrame):
    closed = Signal(object)

    def __init__(self, page, width, pixmap, follow, dismiss):
        super().__init__(page, Qt.Tool | Qt.FramelessWindowHint | Qt.NoDropShadowWindowHint)
        self.setObjectName("bouncingLogo")
        self.setWindowTitle("PufferPan")
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setAttribute(Qt.WA_ShowWithoutActivating)
        self.setAttribute(Qt.WA_DeleteOnClose)
        self.setStyleSheet("""
            QFrame#eggCard { background: #132147; border: 1px solid #6287bf; border-radius: 13px; }
            QLabel { background: transparent; border: none; }
            QPushButton { color: #102347; background: #8ce9ff; border: 1px solid #a5eeff;
                          border-radius: 9px; padding: 4px 10px; font-size: 13px; font-weight: 600; }
            QPushButton:hover, QPushButton:focus { background: #b4f3ff; }
            QPushButton:pressed { background: #65d6ef; }
        """)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        card = QFrame()
        card.setObjectName("eggCard")
        outer.addWidget(card)
        layout = QVBoxLayout(card)
        layout.setContentsMargins(12, 10, 12, 9)
        layout.setSpacing(6)
        logo = QLabel()
        scale = page.devicePixelRatioF()
        image = pixmap.scaledToWidth(round((width - 28) * scale), Qt.SmoothTransformation)
        image.setDevicePixelRatio(scale)
        logo.setPixmap(image)
        layout.addWidget(logo, 0, Qt.AlignCenter)
        button = QPushButton("关注河豚潘喵~")
        button.setCursor(Qt.PointingHandCursor)
        button.clicked.connect(follow)
        layout.addWidget(button, 0, Qt.AlignCenter)
        QShortcut(Qt.Key_Escape, self, activated=dismiss)
        self.setFixedSize(width, self.sizeHint().height())
        self.vx = random.uniform(100, 175) * random.choice((-1, 1))
        self.vy = random.uniform(75, 135) * random.choice((-1, 1))
        self.x_pos = self.y_pos = 0.0

    def place(self, x, y):
        self.x_pos, self.y_pos = x, y
        self.move(round(x), round(y))

    def advance(self, bounds, seconds):
        # Let the pointer catch the button even on a small, fast window.
        if self.underMouse():
            seconds = 0
        x, self.vx = _bounce(self.x_pos, self.vx, seconds, bounds.x(), bounds.x() + bounds.width() - self.width())
        y, self.vy = _bounce(self.y_pos, self.vy, seconds, bounds.y(), bounds.y() + bounds.height() - self.height())
        self.place(x, y)

    def closeEvent(self, event):
        super().closeEvent(event)
        self.closed.emit(self)


class LogoEgg(QObject):
    def __init__(self, page):
        super().__init__(page)
        self.page = page
        self.windows = []
        self.clicks = 0
        self.last_click = QElapsedTimer()
        self.frame = QElapsedTimer()
        self.timer = QTimer(self)
        self.timer.setTimerType(Qt.PreciseTimer)
        self.timer.setInterval(16)
        self.timer.timeout.connect(self._advance)

    def click(self):
        if self.windows:
            return
        if not self.last_click.isValid() or self.last_click.elapsed() > 700:
            self.clicks = 0
        self.last_click.start()
        self.clicks += 1
        if self.clicks < 5:
            return
        self.clicks = 0
        bounds = self.page.screen().availableGeometry()
        wordmark = QPixmap(str(Path(__file__).resolve().parents[1] / "assets/about-pufferpan.png"))
        for quadrant, width in enumerate(random.sample(range(176, 289, 8), 4)):
            window = BouncingLogo(self.page, min(width, bounds.width()), wordmark, self.follow, self.dismiss)
            window.closed.connect(self._closed)
            self.windows.append(window)
            # Start one logo in each quarter so all four buttons are visible.
            fx = ((quadrant % 2) + random.uniform(.15, .85)) / 2
            fy = ((quadrant // 2) + random.uniform(.15, .85)) / 2
            window.place(bounds.x() + max(0, bounds.width() - window.width()) * fx,
                         bounds.y() + max(0, bounds.height() - window.height()) * fy)
            window.show()
        self.frame.start()
        self.timer.start()

    def _advance(self):
        seconds = min(self.frame.restart(), 64) / 1000
        bounds = self.page.screen().availableGeometry()
        for window in self.windows:
            window.advance(bounds, seconds)

    def _closed(self, window):
        self.windows.remove(window)
        if not self.windows:
            self.timer.stop()

    def dismiss(self):
        self.clicks = 0
        self.last_click.invalidate()
        for window in self.windows.copy():
            window.close()

    def follow(self):
        if self.windows:
            self.dismiss()
            QDesktopServices.openUrl(QUrl("https://space.bilibili.com/430029253"))
