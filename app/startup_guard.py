"""Check game processes before constructing the viewer or scanning assets."""
from enum import Enum, auto

from fluentpy import widgets as W
from PySide6.QtWidgets import QDialog
from app.disclaimer import confirm
from app.fluent_api import dialog_warning

_GAME_EXECUTABLES = frozenset(('deltaforceclient.exe', 'deltaforceclient-win64-shipping.exe'))


class Check(Enum):
    CLEAR = auto()
    RUNNING = auto()
    UNAVAILABLE = auto()


def check_processes(executables=None):
    targets = _GAME_EXECUTABLES if executables is None else executables
    try:
        import psutil
    except ImportError:
        return Check.UNAVAILABLE
    try:
        for process in psutil.process_iter(('name',)):
            name = process.info.get('name') or ''
            if name.casefold() in targets:
                return Check.RUNNING
    except (OSError, psutil.Error):
        return Check.UNAVAILABLE
    return Check.CLEAR


def allow_startup(executables=None):
    while True:
        result = check_processes() if executables is None else check_processes(executables)
        if result == Check.CLEAR:
            return confirm()
        warning = W.FramelessDialog('启动前检查')
        warning.setWindowTitle('启动前检查')
        message = '检测到目标游戏正在运行' if result == Check.RUNNING else '暂时无法确认目标游戏是否正在运行'
        dialog_warning(warning, message, '为降低账号风险，请先退出游戏，再重新检测。')
        warning.setYesButtonText('重新检测')
        warning.setCancelButtonText('退出工具')
        warning.cancel_button.setDefault(True)
        override = W.TextButton('我认为是误判', warning)
        override_result = QDialog.Accepted + 1
        override.clicked.connect(lambda: warning.done(override_result))
        warning.add_content_widget(override)
        choice = warning.exec()
        if choice == QDialog.Accepted:
            continue
        if choice == override_result:
            return confirm()
        return False
