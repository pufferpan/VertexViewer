"""Four timed character windows for repeated confirmation-code copy attempts."""
from collections import deque
from time import monotonic

from PySide6.QtCore import QEasingCurve, QObject, QPropertyAnimation, QRect, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QDesktopServices, QFont
from PySide6.QtWidgets import QApplication, QDialog, QLabel

from app.copy_scenes import CopyInvite, InkScreen


class CopyTiles(QObject):
    WORDS = "不能复制"
    reminder = Signal()

    def __init__(self, dialog):
        super().__init__(dialog)
        self.dialog = dialog
        self.attempts = deque(maxlen=5)
        self.tiles = []
        self.stage = 0
        self.scene = None
        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.setTimerType(Qt.PreciseTimer)
        self.timer.timeout.connect(self._advance)

    def record_attempt(self):
        if self.stage:
            return
        now = monotonic()
        self.attempts.append(now)
        if len(self.attempts) == self.attempts.maxlen and now - self.attempts[0] <= 5:
            self.attempts.clear()
            app = QApplication.instance()
            self.stage = int(app.property("copyEggStage") or 0) % 4 + 1
            app.setProperty("copyEggStage", self.stage)
            if self.stage == 3:
                self.scene = InkScreen(self.dialog)
                self.scene.rejected.connect(self.cancel)
                self.scene.showFullScreen()
                self.timer.start(600)
            elif self.stage == 4:
                self.scene = CopyInvite(self.dialog)
                self.scene.finished.connect(self._invite_finished)
                self.scene.open()
            else:
                self._advance()

    @staticmethod
    def _layout(bounds):
        gap = round(bounds.width() * .016)
        margin = round(bounds.width() * .009)
        side = max(1, min((bounds.width() - 2 * margin - 3 * gap) // 4, round(bounds.height() * .58)))
        left = bounds.x() + (bounds.width() - 4 * side - 3 * gap) // 2
        top = bounds.y() + round(bounds.height() * .48 - side / 2)
        return [QRect(left + i * (side + gap), top, side, side) for i in range(4)]

    def _advance(self):
        if self.stage == 3 and self.dialog.isVisible():
            count = len(self.scene.letters)
            if count < len(self.WORDS):
                self.scene.reveal(self.WORDS[count])
                self.timer.start(1900 if count == len(self.WORDS) - 1 else 1000)
                return
            self.reset()
            return
        if not self.dialog.isVisible() or len(self.tiles) == len(self.WORDS):
            self.reset()
            return
        letter = self.WORDS[len(self.tiles)]
        flags = (Qt.Tool | Qt.CustomizeWindowHint | Qt.WindowTitleHint | Qt.WindowSystemMenuHint |
                 Qt.WindowCloseButtonHint | Qt.MSWindowsFixedSizeDialogHint | Qt.WindowDoesNotAcceptFocus)
        tile = QLabel(letter, self.dialog, flags)
        tile.setWindowTitle(letter)
        tile.setAlignment(Qt.AlignCenter)
        tile.setAttribute(Qt.WA_ShowWithoutActivating)
        if self.stage == 2:
            tile.setStyleSheet("background: black; color: #ff3946; border: 1px solid #a3212c;")
        else:
            tile.setStyleSheet("background: #ec383f; color: white; border: 1px solid #ff696d;")
        tile.setScreen(self.dialog.screen())
        tile.winId()  # Create the native frame so its title bar is part of the square.
        self.tiles.append(tile)
        # Re-evaluate the whole row if the dialog moved to another display mid-sequence.
        bounds = self.dialog.screen().availableGeometry()
        for window, rect in zip(self.tiles, self._layout(bounds)):
            font = QFont("Microsoft YaHei UI")
            font.setBold(True)
            client = rect.marginsRemoved(window.windowHandle().frameMargins())
            font.setPixelSize(max(1, round(client.height() * .56)))
            window.setFont(font)
            window.setGeometry(client)

        fade = QPropertyAnimation(tile, b"windowOpacity", tile)
        fade.setDuration(180)
        fade.setStartValue(.15)
        fade.setEndValue(1.)
        fade.setEasingCurve(QEasingCurve.OutCubic)
        tile.setWindowOpacity(.15)
        tile.show()
        tile.raise_()
        fade.start()
        self.timer.start(2200 if len(self.tiles) == len(self.WORDS) else 1000)

    def _invite_finished(self, result):
        self.cancel()
        if result == QDialog.Accepted:
            QDesktopServices.openUrl(QUrl("https://space.bilibili.com/430029253"))

    def cancel(self):
        self.reset()
        self.reminder.emit()

    def reset(self):
        self.timer.stop()
        self.stage = 0
        if self.scene is not None:
            self.scene.blockSignals(True)
            self.scene.hide()
            self.scene.deleteLater()
            self.scene = None
        self.attempts.clear()
        for tile in self.tiles:
            tile.hide()
            tile.deleteLater()
        self.tiles.clear()
