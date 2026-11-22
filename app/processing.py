"""A shared non-activating progress window for work inside VertexViewer."""
from contextlib import contextmanager
from functools import wraps

from PySide6.QtCore import (QAbstractAnimation, QEasingCurve, QEvent, QEventLoop,
                            QObject, QPoint, Qt, QTimer, QVariantAnimation)
from PySide6.QtWidgets import QLabel, QProgressBar, QVBoxLayout, QWidget
from shiboken6 import isValid


class ProcessingNotice(QObject):
    def __init__(self, owner):
        super().__init__(owner)
        self.owner = owner
        self.jobs = {}
        self._result = ""
        self._fraction = 0.0
        self.popup = QWidget(owner, Qt.Tool | Qt.FramelessWindowHint
                             | Qt.WindowDoesNotAcceptFocus | Qt.WindowTransparentForInput)
        self.popup.setObjectName("processingNotice")
        self.popup.setAttribute(Qt.WA_ShowWithoutActivating)
        self.popup.setAccessibleName("正在处理")
        self.popup.setFixedWidth(320)
        layout = QVBoxLayout(self.popup)
        layout.setContentsMargins(16, 12, 16, 12)
        layout.setSpacing(8)
        self.label = QLabel(self.popup)
        self.label.setTextFormat(Qt.PlainText)
        self.label.setWordWrap(True)
        self.progress = QProgressBar(self.popup)
        self.progress.setTextVisible(False)
        self.progress.setFixedHeight(5)
        layout.addWidget(self.label)
        layout.addWidget(self.progress)
        self._motion = QVariantAnimation(self)
        self._motion.setEasingCurve(QEasingCurve.OutCubic)
        self._motion.valueChanged.connect(self._apply_motion)
        self._motion.finished.connect(self._settled)
        self._expiry = QTimer(self)
        self._expiry.setSingleShot(True)
        self._expiry.setInterval(2300)
        self._expiry.timeout.connect(self._clear_result)
        owner.installEventFilter(self)

    def eventFilter(self, watched, event):
        if not isValid(self.owner) or not isValid(self.popup):
            return False
        if event.type() in (QEvent.Close, QEvent.Hide):
            self.dismiss()
        elif event.type() in (QEvent.Show, QEvent.Move, QEvent.Resize, QEvent.WindowStateChange):
            self._refresh()
        return False

    def begin(self, text):
        token = object()
        self._expiry.stop()
        self._result = ""
        self.jobs[token] = (text, 0, 0)
        self._refresh()
        return token

    def update(self, token, text, done=0, total=0):
        if token not in self.jobs:
            return
        self.jobs[token] = (text, done, total)
        self._refresh()

    def end(self, token, *, message="处理已结束"):
        if token not in self.jobs:
            return
        del self.jobs[token]
        self.remind(message)

    def remind(self, message):
        if not self.jobs:
            self._result = message
            self._expiry.stop()
            if message:
                self._expiry.start()
        self._refresh()

    def _clear_result(self):
        self._result = ""
        self._refresh()

    def dismiss(self):
        self._motion.stop()
        self._apply_motion(0.0)
        self.popup.hide()

    def clear_reminder(self):
        self._expiry.stop()
        self._result = ""
        if not self.jobs:
            self.dismiss()

    def wait_for_entrance(self):
        # Synchronous exports can block painting. Finish the short entrance
        # once before starting the work, without delivering more clicks.
        if self._motion.state() != QAbstractAnimation.Running:
            return
        loop = QEventLoop(self)
        limit = QTimer(loop)
        limit.setSingleShot(True)
        limit.timeout.connect(loop.quit)
        self._motion.finished.connect(loop.quit)
        try:
            limit.start(self._motion.duration() + 40)
            loop.exec(QEventLoop.ExcludeUserInputEvents)
        finally:
            limit.stop()
            self._motion.finished.disconnect(loop.quit)

    def _refresh(self):
        if not self.owner.isVisible() or self.owner.isMinimized():
            self.dismiss()
            return
        if not self.jobs and not self._result:
            if self.popup.isVisible():
                self._animate_to(0.0)
            return
        if self.jobs:
            text, done, total = next(reversed(self.jobs.values()))
            self.label.setText(text)
            self.progress.setRange(0, max(0, total))
            self.progress.setValue(done)
        else:
            self.label.setText(self._result)
        self.progress.setVisible(bool(self.jobs))
        self.popup.adjustSize()
        self._apply_motion(self._fraction)
        if not self.popup.isVisible():
            self.popup.show()
        self._animate_to(1.0)

    def _animate_to(self, target):
        if self._motion.state() == QAbstractAnimation.Running and self._motion.endValue() == target:
            return
        self._motion.stop()
        if self._fraction == target:
            self._settled()
            return
        self._motion.setDuration(220 if target else 160)
        self._motion.setStartValue(self._fraction)
        self._motion.setEndValue(target)
        self._motion.start()

    def _apply_motion(self, fraction):
        self._fraction = fraction
        self.popup.setWindowOpacity(fraction)
        area = self.owner.frameGeometry()
        anchor = QPoint(area.right() - self.popup.width() - 28, area.top() + 54)
        self.popup.move(anchor + QPoint(round(22 * (1.0 - fraction)), 0))

    def _settled(self):
        if self._fraction == 0.0 and not self.jobs and not self._result:
            self.popup.hide()


def notice_for(widget):
    host = getattr(widget, "host_window", None) or widget.window()
    return getattr(host, "processing", None)


def watch(widget, worker, text, *, reports_text=False, message="处理已结束"):
    notice = notice_for(widget)
    if notice is not None:
        token = notice.begin(text)
        worker.finished.connect(lambda: notice.end(token, message=message))
        if reports_text:
            worker.progress.connect(lambda message: notice.update(token, message)
                                    if token in notice.jobs else None)
        return token
    return None


@contextmanager
def busy(widget, text):
    notice = notice_for(widget)
    if notice is None:
        yield
        return
    first = not notice.jobs
    token = notice.begin(text)
    try:
        if first:
            notice.wait_for_entrance()
        notice.popup.repaint()
        yield
    except BaseException:
        notice.end(token, message="处理失败，请查看任务提示")
        raise
    else:
        notice.end(token)


def with_notice(text):
    def decorate(method):
        @wraps(method)
        def run(widget, *args, **kwargs):
            with busy(widget, text):
                return method(widget, *args, **kwargs)
        return run
    return decorate
