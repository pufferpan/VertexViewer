"""Modal acknowledgement shared by startup and gunsmith entry."""
import secrets

from fluentpy import widgets as W
from PySide6.QtCore import QEvent, QEasingCurve, QPoint, QPropertyAnimation, QTimer, Qt
from PySide6.QtGui import QKeySequence, QTextCursor
from PySide6.QtWidgets import QDialog, QLabel, QPlainTextEdit
from app.copy_tiles import CopyTiles
from app.fluent_api import dialog_warning


class DisclaimerDialog(W.FramelessDialog):
    def __init__(self, *, gunsmith=False, parent=None):
        title = '改枪免责声明' if gunsmith else '启动免责声明'
        super().__init__(title, '请阅读声明，滚动到底后输入本次确认码。', parent)
        self.setWindowTitle(title)
        self.setWindowModality(Qt.ApplicationModal)
        self.code = ''.join(secrets.choice('23456789ABCDEFGHJKLMNPQRSTUVWXYZ') for _ in range(6))
        self.read_to_end = False
        self.warning = dialog_warning(self, '账号风险', '游戏与工具同时运行可能导致账号受限或封禁。')
        editor = W.CodeEdit(self, language='plain')
        editor.setReadOnly(True)
        editor.setFixedHeight(188)
        self.document = editor.text_edit
        self.document.setLineWrapMode(QPlainTextEdit.WidgetWidth)
        self.document.setTabChangesFocus(True)
        self.document.setAccessibleName('免责声明正文')
        context = ('改枪页用于在查看器内预览配件、涂装和检视动作。请在进入前确认目标游戏已退出。'
                   if gunsmith else '本工具用于在本地查看模型、材质和动作。请在开始使用前确认目标游戏已退出。')
        cancel_text = '返回上一页' if gunsmith else '退出工具'
        editor.set_code(
            f'使用范围\n本应用仅供学习研究使用，请勿用于非法用途，本工具永久免费。\n{context}\n\n'
            '游戏运行与账号风险\n目标游戏与本工具同时运行，可能被游戏安全系统判为异常，导致账号受到限制或封禁。'
            '即使打开工具时游戏已经退出，使用工具期间再次启动游戏也有同样的风险。准备进入游戏前，请先关闭本工具。\n\n'
            '启动检测的局限\n进程检测只反映检查时的状态，可能误判或漏检。请自行确认游戏和相关进程的运行情况。\n\n'
            '导出与使用\n导出前请确认目标文件夹和文件名，并在你有权使用的范围内使用模型和贴图。\n\n'
            '侵权与法律责任\n如果你使用本工具侵犯他人的著作权等合法权益，或从事其他违法活动，你应依法承担相应责任。'
            '对于仅因你上述行为造成的损失，开发者在法律允许的范围内不承担责任。\n\n'
            f'是否继续\n同意表示你已阅读并理解以上风险。你也可以取消并{cancel_text}。\n\n本次确认码　{self.code}')
        self.add_content_widget(editor)
        self.entry = W.LineEdit('滚动到文末后输入确认码', self, show_clear_button=False)
        self.entry.setAccessibleName('确认码')
        self.entry.setMaxLength(6)
        self.entry.setEnabled(False)
        self.add_content_widget(self.entry)
        self.copy_hint = QLabel("复制不了", self)
        self.copy_tiles = CopyTiles(self)
        self.read_reminder = QLabel("求求你了，阅读完吧！特别重要qwq", self)
        self.read_reminder.setWordWrap(True)
        self.add_content_widget(self.read_reminder)
        self.read_reminder.hide()
        self.copy_tiles.reminder.connect(self.read_reminder.show)
        self.copy_hint.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.copy_hint.setStyleSheet("background: #22344e; color: white; padding: 7px 17px;"
                                     "border: 1px solid #526988; border-radius: 9px; font-size: 14px;")
        self.copy_hint.adjustSize()
        self.copy_hint.hide()
        self.hint_motion = QPropertyAnimation(self.copy_hint, b"pos", self)
        self.hint_motion.setDuration(160)
        self.hint_motion.setEasingCurve(QEasingCurve.OutCubic)
        self.hint_timer = QTimer(self)
        self.hint_timer.setSingleShot(True)
        self.hint_timer.timeout.connect(self.copy_hint.hide)
        for field in (self.document, self.entry):
            field.installEventFilter(self)
            field.setContextMenuPolicy(Qt.CustomContextMenu)
            field.customContextMenuRequested.connect(lambda pos, source=field: self._context_menu(source, pos))
        self.setCancelButtonText(cancel_text)
        self.setYesButtonText('同意并进入改枪' if gunsmith else '同意并启动')
        self.proceed = self.yes_button
        self.proceed.setEnabled(False)
        self.proceed.setAutoDefault(False)
        self.cancel_button.setDefault(True)
        self.entry.textChanged.connect(self._update)
        self.entry.returnPressed.connect(self.accept)
        bar = self.document.verticalScrollBar()
        bar.valueChanged.connect(self._scrolled)
        self.document.setFocus()
        self.fade = QPropertyAnimation(self, b'windowOpacity', self)
        self.fade.setDuration(160)
        self.fade.setStartValue(0.)
        self.fade.setEndValue(1.)
        self.fade.setEasingCurve(QEasingCurve.OutCubic)

    def showEvent(self, event):
        super().showEvent(event)
        self.fade.start()

    def hideEvent(self, event):
        self.copy_tiles.reset()
        super().hideEvent(event)

    def _scrolled(self, value):
        bar = self.document.verticalScrollBar()
        if bar.maximum() > 0 and value == bar.maximum():
            self.read_to_end = True
            self.entry.setEnabled(True)
            self.entry.setPlaceholderText('输入文末的 6 位确认码')
            self._update()

    def _is_code_copy(self, source, pos=None):
        if source is self.entry:
            return not self.entry.hasSelectedText() or self.entry.text().upper() == self.code
        cursor = self.document.textCursor()
        code_line = self.document.document().lastBlock()
        if cursor.hasSelection():
            return cursor.selectionEnd() > code_line.position()
        if pos is not None:
            return self.document.cursorForPosition(pos).block() == code_line
        return self.document.viewport().rect().intersects(self.document.cursorRect(QTextCursor(code_line)))

    def _copy_blocked(self):
        anchor = self.document.mapTo(self, QPoint(0, 6))
        end = QPoint((self.width() - self.copy_hint.width()) // 2, anchor.y())
        if not self.copy_hint.isVisible():
            self.hint_motion.setStartValue(end - QPoint(0, 8))
            self.hint_motion.setEndValue(end)
            self.copy_hint.move(end - QPoint(0, 8))
            self.copy_hint.show()
            self.copy_hint.raise_()
            self.hint_motion.start()
        self.hint_timer.start(1500)
        self.copy_tiles.record_attempt()

    def eventFilter(self, source, event):
        if (event.type() in (QEvent.KeyPress, QEvent.ShortcutOverride) and
                source in (getattr(self, "document", None), getattr(self, "entry", None)) and
                event.matches(QKeySequence.StandardKey.Copy) and self._is_code_copy(source)):
            event.accept()
            if event.type() == QEvent.KeyPress and not event.isAutoRepeat():
                self._copy_blocked()
            return True
        return super().eventFilter(source, event)

    def keyPressEvent(self, event):
        if event.key() == Qt.Key_Escape and self.copy_tiles.stage:
            self.copy_tiles.cancel()
            event.accept()
            return
        if (event.matches(QKeySequence.StandardKey.Copy) and
                self.focusWidget() not in (self.document, self.entry) and self._is_code_copy(self.document)):
            event.accept()
            if not event.isAutoRepeat():
                self._copy_blocked()
            return
        super().keyPressEvent(event)

    def _context_menu(self, source, pos):
        menu = source.createStandardContextMenu()
        if self._is_code_copy(source, pos):
            for action in menu.actions():
                if action.objectName() == "edit-copy":
                    action.triggered.disconnect()
                    action.setEnabled(True)
                    action.triggered.connect(self._copy_blocked)
                    break
        anchor = self.document.viewport() if source is self.document else source
        menu.setParent(self, menu.windowFlags())
        menu.aboutToHide.connect(menu.deleteLater)
        menu.popup(anchor.mapToGlobal(pos))

    def _update(self):
        valid = self.read_to_end and self.entry.text().strip().upper() == self.code
        self.proceed.setEnabled(valid)
        self.proceed.setDefault(valid)

    def accept(self):
        if self.read_to_end and self.entry.text().strip().upper() == self.code:
            super().accept()


def confirm(*, gunsmith=False, parent=None):
    return DisclaimerDialog(gunsmith=gunsmith, parent=parent).exec() == QDialog.Accepted
