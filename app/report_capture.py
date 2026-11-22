"""Windows screenshot signals for the visible diagnostic report."""
from pathlib import Path
import os
from time import monotonic

import psutil
import pywintypes
import win32api
import win32clipboard
import win32con
import win32gui
import win32process
from PySide6.QtCore import QFileSystemWatcher
from win32com.shell import shell, shellcon


_CAPTURE_APPS = {
    'screenclippinghost.exe', 'snippingtool.exe', 'screensketch.exe',
    'snipaste.exe', 'pixpin.exe', 'sharex.exe', 'greenshot.exe', 'flameshot.exe',
    'lightshot.exe', 'faststone capture.exe', 'fscapture.exe',
    'qqscreenshot.exe', 'wechatscreenshot.exe', 'weixinscreenshot.exe',
}
_MESSENGERS = {'qq.exe', 'qqnt.exe', 'tim.exe', 'wechat.exe', 'weixin.exe',
               'wechatappex.exe', 'weixinappex.exe', 'wxwork.exe', 'dingtalk.exe',
               'feishu.exe', 'lark.exe'}
_SHELL_CLASSES = {'shell_traywnd', 'shell_secondarytraywnd', 'notifyiconoverflowwindow', '#32768',
                  'toplevelwindowfortarget', 'xamlexplorerhostislandwindow'}
_LAUNCHERS = {'startmenuexperiencehost.exe', 'searchhost.exe', 'searchapp.exe'}
_CAPTURE_CLASSES = ('screenclipping', 'snippercapture', 'screenshot', 'screencapture',
                    'regioncapture', 'screen_snap', 'snippingoverlay')
_CAPTURE_TITLES = {'截图', '屏幕截图', '截屏', '区域截图', '屏幕捕捉', '屏幕捕获',
                   'screenshot', 'screen snip', 'screen capture', 'region capture'}
_IMAGE_FILES = {'.png', '.jpg', '.jpeg', '.bmp', '.webp', '.jxr', '.avif'}


def _window_role(hwnd, report):
    """Classify windows by their capture UI, including overlays that never take focus."""
    if not hwnd:
        return 'launcher'
    try:
        _, pid = win32process.GetWindowThreadProcessId(hwnd)
        if pid == os.getpid():
            return 'viewer'
        cls = win32gui.GetClassName(hwnd).casefold()
        if cls in _SHELL_CLASSES:
            return 'launcher'
        exe = psutil.Process(pid).name().casefold()
        if exe in _LAUNCHERS:
            return 'launcher'
        if exe in _CAPTURE_APPS or any(token in cls for token in _CAPTURE_CLASSES):
            return 'capture'
        style = win32gui.GetWindowLong(hwnd, win32con.GWL_STYLE)
        if style & win32con.WS_CAPTION == win32con.WS_CAPTION:
            return 'other'
        if win32gui.GetWindowText(hwnd).strip().casefold() in _CAPTURE_TITLES:
            return 'capture'
        # Anonymous area selectors cover the report's monitor. A regular maximized
        # chat window or a small always-on-top notification isn't a selector.
        if not win32gui.GetWindowLong(hwnd, win32con.GWL_EXSTYLE) & win32con.WS_EX_TOPMOST:
            return 'other'
        left, top, right, bottom = win32gui.GetWindowRect(hwnd)
        monitor = win32api.MonitorFromWindow(report, win32con.MONITOR_DEFAULTTONEAREST)
        ml, mt, mr, mb = win32api.GetMonitorInfo(monitor)['Work']
        if left <= ml + 3 and top <= mt + 3 and right >= mr - 3 and bottom >= mb - 3:
            if exe in _MESSENGERS or win32gui.GetCursorInfo()[1] == win32gui.LoadCursor(0, win32con.IDC_CROSS):
                return 'capture'
    except (psutil.Error, OSError, pywintypes.error):
        pass  # Transient windows can disappear during enumeration.
    return 'other'


def _visible_windows():
    handles = set()

    def collect(hwnd, _):
        if win32gui.IsWindowVisible(hwnd) and not win32gui.IsIconic(hwnd):
            handles.add(hwnd)
        return True

    win32gui.EnumWindows(collect, None)
    return handles


def _shortcut_down():
    def down(key):
        return bool(win32api.GetAsyncKeyState(key) & 0x8000)
    return down(win32con.VK_SNAPSHOT) or (
        down(ord('S')) and down(win32con.VK_SHIFT) and
        (down(win32con.VK_LWIN) or down(win32con.VK_RWIN)))


def _capture_process(pid):
    try:
        return psutil.Process(pid).name().casefold() in _CAPTURE_APPS
    except psutil.Error:
        return False


class ReportCaptureMonitor:
    def __init__(self, dialog):
        self.hwnd = int(dialog.winId())
        self._foreground = None
        self._role = 'other'
        self._context = True
        self._last_report = float('-inf')
        self._windows = _visible_windows()
        self._pids = set(win32process.EnumProcesses())
        self._next_scan = monotonic() + .4
        self._shortcut = False
        self._sequence = win32clipboard.GetClipboardSequenceNumber()
        self._image_formats = (win32con.CF_DIB, win32con.CF_DIBV5, win32con.CF_BITMAP,
                               win32clipboard.RegisterClipboardFormat('PNG'),
                               win32clipboard.RegisterClipboardFormat('image/png'))
        self._new_file = False
        self._files = QFileSystemWatcher(dialog)
        try:
            self._folder = Path(shell.SHGetKnownFolderPath(shellcon.FOLDERID_Screenshots,
                                                          0x4000, None))  # KF_FLAG_DONT_VERIFY
        except (OSError, pywintypes.error):
            self._folder = None
        self._names = set()
        if self._folder is not None:
            self._update_files()
            self._new_file = False
            self._files.directoryChanged.connect(self._update_files)

    def close(self):
        self._files.blockSignals(True)
        watched = self._files.directories()
        if watched:
            self._files.removePaths(watched)
        self._files.deleteLater()

    def _update_files(self):
        # Windows creates Screenshots on the first save. Watch its parent until then.
        try:
            exists = self._folder.is_dir()
            watch = str(self._folder if exists else self._folder.parent)
            previous = self._files.directories()
            if watch not in previous and self._files.addPath(watch) and previous:
                self._files.removePaths(previous)
            names = {p.name for p in self._folder.iterdir()
                     if p.suffix.casefold() in _IMAGE_FILES} if exists else set()
        except OSError:
            return
        self._new_file |= bool(names - self._names)
        self._names = names

    def poll(self):
        now = monotonic()
        foreground = win32gui.GetForegroundWindow()
        changed = foreground != self._foreground
        if changed:
            self._foreground = foreground
            self._role = 'report' if foreground == self.hwnd else _window_role(foreground, self.hwnd)
        if self._role == 'report':
            self._context = True
            self._last_report = now
        elif self._role not in ('capture', 'launcher'):
            self._context = False

        visible = _visible_windows()
        new_windows = visible - self._windows
        self._windows = visible
        # A launcher or a previously focused application can briefly get focus
        # before the capture UI appears. Only explicit tool signals get this grace.
        tool_context = self._context or now - self._last_report < 5
        tool_started = False
        if now >= self._next_scan:
            pids = set(win32process.EnumProcesses())
            tool_started = tool_context and any(_capture_process(pid) for pid in pids - self._pids)
            self._pids = pids
            self._next_scan = now + .4
        shortcut = self._role == 'report' and _shortcut_down()
        shortcut_started = shortcut and not self._shortcut
        self._shortcut = shortcut
        sequence = win32clipboard.GetClipboardSequenceNumber()
        new_image = False
        if sequence != self._sequence:
            self._sequence = sequence
            new_image = self._context and any(win32clipboard.IsClipboardFormatAvailable(fmt)
                                              for fmt in self._image_formats)
        new_file, self._new_file = self._new_file, False
        if tool_context and (tool_started or (changed and self._role == 'capture') or
                             any(_window_role(hwnd, self.hwnd) == 'capture' for hwnd in new_windows)):
            return True
        return self._context and (shortcut_started or new_image or new_file)
