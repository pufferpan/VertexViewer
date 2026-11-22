import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

if sys.platform == 'win32':
    from PySide6.QtCore import QCoreApplication, QEvent
    from PySide6.QtWidgets import QApplication, QWidget
    from app import report_capture as capture


@unittest.skipUnless(sys.platform == 'win32', 'Windows capture signals')
class ReportCaptureTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def patched(self, obj, attr, **kwargs):
        return self.enterContext(patch.object(obj, attr, **kwargs))

    def setUp(self):
        self.host = QWidget()
        self.addCleanup(self.host.close)
        self.hwnd = int(self.host.winId())
        self.folder = Path(self.enterContext(tempfile.TemporaryDirectory())) / 'Screenshots'
        self.patched(capture.shell, 'SHGetKnownFolderPath', return_value=str(self.folder))
        self.windows = {self.hwnd, 20}
        self.patched(capture, '_visible_windows', side_effect=self.windows.copy)
        self.fg = self.patched(capture.win32gui, 'GetForegroundWindow', return_value=self.hwnd)
        self.patched(capture, '_window_role',
                     side_effect=lambda h, _: {20: 'capture', 21: 'capture', 22: 'launcher'}.get(h, 'other'))
        self.patched(capture, '_shortcut_down', return_value=False)
        self.clock = self.patched(capture, 'monotonic', return_value=100)
        self.pids = {100}
        self.patched(capture.win32process, 'EnumProcesses', side_effect=self.pids.copy)
        self.sequence = self.patched(capture.win32clipboard, 'GetClipboardSequenceNumber', return_value=7)
        self.image = self.patched(capture.win32clipboard, 'IsClipboardFormatAvailable', return_value=False)
        self.monitor = capture.ReportCaptureMonitor(self.host)
        self.addCleanup(QCoreApplication.sendPostedEvents, None, QEvent.DeferredDelete)
        self.addCleanup(self.monitor.close)
        self.assertFalse(self.monitor.poll())

    def test_new_selection_overlay_without_keyboard_or_focus_change(self):
        self.windows.add(21)
        self.assertTrue(self.monitor.poll())
        self.assertFalse(self.monitor.poll())

    def test_tool_opened_via_tray(self):
        self.fg.return_value = 22
        self.assertFalse(self.monitor.poll())
        self.fg.return_value = 20
        self.assertTrue(self.monitor.poll())

    def test_launch_without_a_visible_window_during_focus_handoff(self):
        self.fg.return_value = 42
        self.clock.return_value = 100.5
        self.pids.add(101)
        self.patched(capture, '_capture_process', side_effect=lambda pid: pid == 101)
        self.assertTrue(self.monitor.poll())
        self.clock.return_value = 101
        self.assertFalse(self.monitor.poll())

    def test_new_image_only_while_reading_report(self):
        self.sequence.return_value = 8
        self.assertFalse(self.monitor.poll())  # Text copy.
        self.image.return_value = True
        self.sequence.return_value = 9
        self.assertTrue(self.monitor.poll())
        self.assertFalse(self.monitor.poll())
        self.fg.return_value = 42  # Another application's document.
        self.clock.return_value = 110
        self.sequence.return_value = 10
        self.windows.add(21)
        self.assertFalse(self.monitor.poll())
        self.fg.return_value = self.hwnd
        self.assertFalse(self.monitor.poll())

    def test_first_file_in_previously_missing_screenshots_folder(self):
        self.folder.mkdir()
        (self.folder / 'capture.png').touch()
        self.monitor._update_files()
        self.assertTrue(self.monitor.poll())
        self.assertFalse(self.monitor.poll())
        (self.folder / 'notes.txt').touch()
        self.monitor._update_files()
        self.assertFalse(self.monitor.poll())
