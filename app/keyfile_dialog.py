"""Select an external AES key file before opening the viewer."""
import os

from fluentpy import widgets as W
from PySide6.QtCore import QEasingCurve, QPropertyAnimation
from PySide6.QtWidgets import QDialog, QFileDialog
from app.fluent_api import dialog_warning

from core import loader


class KeyfileDialog(W.FramelessDialog):
    def __init__(self, parent=None, *, startup=True, previous=""):
        super().__init__("选择 AESKey 文件", "请选择自己的 AESKey JSON 文件。查看器只记住文件位置。", parent)
        self.startup = startup
        self.previous = previous
        self.setWindowTitle("VertexViewer · 选择 AESKey 文件")
        self.message = dialog_warning(self, "需要重新选择文件", "上次选择的文件已移动或无法读取，请重新选择。")
        self.message.setVisible(bool(startup and previous))
        self.setCancelButtonText("退出" if startup else "取消")
        self.setYesButtonText("选择文件…")
        self.browse = self.yes_button
        self.browse.clicked.disconnect(self.accept)
        self.browse.setDefault(True)
        self.browse.clicked.connect(self.choose)
        self.fade = QPropertyAnimation(self, b"windowOpacity", self)
        self.fade.setDuration(180)
        self.fade.setStartValue(0.0)
        self.fade.setEndValue(1.0)
        self.fade.setEasingCurve(QEasingCurve.OutCubic)

    def showEvent(self, event):
        super().showEvent(event)
        self.fade.start()

    def choose(self):
        path, _ = QFileDialog.getOpenFileName(self, "选择 AESKey 文件",
                                              os.path.dirname(self.previous), "AESKey 文件 (*.json)")
        if path:
            self.use_file(path)

    def use_file(self, path):
        try:
            loader.select_keyfile(path, remember=True, activate=self.startup)
        except (ValueError, RecursionError):
            self.message.set_detail("文件格式无效。请选择含有效 MainKey 和密钥条目的 AESKey JSON 文件。")
            self.message.show()
            return
        except OSError:
            self.message.set_detail("无法读取文件或保存路径，请检查文件位置和访问权限。")
            self.message.show()
            return
        self.accept()


def ensure_keyfile():
    previous = loader.saved_keyfile()
    if previous:
        try:
            loader.select_keyfile(previous)
            return True
        except (ValueError, OSError, RecursionError):
            pass
    return KeyfileDialog(previous=previous).exec() == QDialog.Accepted
