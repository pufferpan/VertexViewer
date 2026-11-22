"""Screenshot Easter egg scoped to the open Settings diagnostic report."""
import sys
from time import monotonic

from PySide6.QtCore import QEvent, Qt, QTimer
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import QDialog, QLabel, QMessageBox, QVBoxLayout

from app.wizard import _asset


class DiagnosticReportBox(QMessageBox):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setOption(QMessageBox.Option.DontUseNativeDialog, True)
        self._picture = None
        self._capture = None
        self._dismissed = float('-inf')
        self._watch = QTimer(self)
        self._watch.setInterval(90)
        self._watch.timeout.connect(self._poll)

    def showEvent(self, event):
        super().showEvent(event)
        if sys.platform == 'win32' and self._capture is None:
            from app.report_capture import ReportCaptureMonitor
            self._capture = ReportCaptureMonitor(self)
            self._watch.start()

    def hideEvent(self, event):
        self._watch.stop()
        if self._capture is not None:
            self._capture.close()
            self._capture = None
        if self._picture is not None:
            self._picture.close()
        super().hideEvent(event)

    def event(self, event):
        if (event.type() == QEvent.KeyPress and event.key() == Qt.Key_Print
                and not event.isAutoRepeat() and self.isActiveWindow()):
            self._show_picture()
        return super().event(event)

    def _poll(self):
        if self._capture is not None and self._capture.poll():
            self._show_picture()

    def _show_picture(self):
        if self._picture is not None or not self.isVisible() or monotonic() - self._dismissed < .8:
            return
        pixmap = QPixmap(_asset('diagnostic-screenshot.png'))
        if pixmap.isNull():
            return
        dialog = QDialog(self)
        dialog.setWindowFlag(Qt.WindowStaysOnTopHint)
        dialog.setWindowTitle("诊断报告")
        dialog.setAttribute(Qt.WA_DeleteOnClose)
        dialog.setAttribute(Qt.WA_ShowWithoutActivating)
        area = self.screen().availableGeometry()
        side = min(520, int(area.width() * .85), int(area.height() * .8))
        label = QLabel(dialog)
        label.setAccessibleName("提问的时候没有日志也没有截图，我唯一能做的就是帮你算一卦")
        label.setPixmap(pixmap.scaled(side, side, Qt.KeepAspectRatio, Qt.SmoothTransformation))
        layout = QVBoxLayout(dialog)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(label)
        dialog.setFixedSize(label.sizeHint())
        self._picture = dialog
        dialog.finished.connect(self._picture_closed)
        dialog.show()

    def _picture_closed(self, _result):
        self._picture = None
        self._dismissed = monotonic()
