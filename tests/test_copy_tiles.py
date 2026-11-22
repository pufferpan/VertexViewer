import unittest
from unittest.mock import patch

from PySide6.QtCore import QEvent, QPoint, QRect, Qt
from PySide6.QtGui import QKeyEvent, QTextCursor
from PySide6.QtTest import QSignalSpy, QTest
from PySide6.QtWidgets import QApplication, QMenu

from app.copy_tiles import CopyTiles
from app.disclaimer import DisclaimerDialog


class CopyTilesTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        previous = self.app.property("copyEggStage")
        self.addCleanup(self.app.setProperty, "copyEggStage", previous)
        self.app.setProperty("copyEggStage", 0)

    def open_dialog(self, gunsmith=False):
        dialog = DisclaimerDialog(gunsmith=gunsmith)
        self.addCleanup(dialog.deleteLater)
        self.addCleanup(dialog.close)
        dialog.show()
        self.app.processEvents()
        cursor = dialog.document.textCursor()
        cursor.movePosition(QTextCursor.End)
        cursor.movePosition(QTextCursor.Left, QTextCursor.KeepAnchor, len(dialog.code))
        dialog.document.setTextCursor(cursor)
        return dialog

    def test_rolling_window_and_cleanup(self):
        dialog = self.open_dialog()
        egg = dialog.copy_tiles
        with patch("app.copy_tiles.monotonic", side_effect=[0, 1, 2, 3, 5.5, 5.9]):
            for _ in range(5):
                egg.record_attempt()
            self.assertFalse(egg.timer.isActive())
            egg.record_attempt()
        self.assertEqual(egg.timer.interval(), 1000)
        self.assertTrue(egg.timer.isActive())
        self.assertEqual([t.text() for t in egg.tiles], ["不"])
        for count in range(1, 5):
            self.assertEqual("".join(t.text() for t in egg.tiles), "不能复制"[:count])
            self.assertTrue(all(t.isWindow() and t.isVisible() for t in egg.tiles))
            egg.record_attempt()
            self.assertFalse(egg.attempts)
            if count < 4:
                egg._advance()
        for tile in egg.tiles:
            self.assertTrue(tile.windowFlags() & Qt.WindowTitleHint)
            self.assertTrue(tile.windowFlags() & Qt.WindowCloseButtonHint)
            self.assertFalse(tile.windowFlags() & Qt.FramelessWindowHint)
        self.assertEqual(egg.tiles[0].grab().toImage().pixelColor(10, 10).name(), "#ec383f")
        egg._advance()
        self.assertFalse(egg.timer.isActive())
        self.assertFalse(egg.tiles)
        for bounds in (QRect(-1920, -400, 1920, 1040), QRect(0, 0, 680, 740)):
            rects = CopyTiles._layout(bounds)
            self.assertTrue(all(r.width() == r.height() and bounds.contains(r) for r in rects))
            self.assertTrue(all(a.top() == b.top() and a.right() < b.left() for a, b in zip(rects, rects[1:])))

    def test_keyboard_and_context_menu_share_counter(self):
        dialog = self.open_dialog(gunsmith=True)
        egg = dialog.copy_tiles
        repeated = QKeyEvent(QEvent.KeyPress, Qt.Key_C, Qt.ControlModifier, "c", True, 1)
        self.app.sendEvent(dialog.document, repeated)
        self.assertFalse(egg.attempts)
        for _ in range(4):
            QTest.keyClick(dialog.document, Qt.Key_C, Qt.ControlModifier)
        self.assertTrue(dialog.copy_hint.isVisible())
        self.assertFalse(egg.timer.isActive())
        dialog._context_menu(dialog.entry, QPoint(8, 8))
        menu = dialog.findChild(QMenu)
        copy = next(a for a in menu.actions() if a.objectName() == "edit-copy")
        self.assertTrue(copy.isEnabled())
        copy.trigger()
        menu.close()
        self.assertTrue(egg.timer.isActive())
        self.assertEqual([t.text() for t in egg.tiles], ["不"])
        dialog.reject()
        self.assertFalse(egg.tiles)
        self.assertFalse(egg.timer.isActive())

    def test_five_keypresses_with_no_selection(self):
        dialog = self.open_dialog()
        cursor = dialog.document.textCursor()
        cursor.movePosition(QTextCursor.Start)
        dialog.document.setTextCursor(cursor)
        bar = dialog.document.verticalScrollBar()
        bar.setValue(bar.maximum())
        self.assertFalse(dialog.document.textCursor().hasSelection())
        for field in (dialog.document, dialog.entry, dialog.cancel_button):
            with self.subTest(field=field):
                self.app.setProperty("copyEggStage", 0)
                field.setFocus()
                for _ in range(4):
                    QTest.keyClick(field, Qt.Key_C, Qt.ControlModifier)
                self.assertFalse(dialog.copy_tiles.tiles)
                QTest.keyClick(field, Qt.Key_C, Qt.ControlModifier)
                self.assertEqual([t.text() for t in dialog.copy_tiles.tiles], ["不"])
                dialog.copy_tiles.reset()
        cursor.movePosition(QTextCursor.Right, QTextCursor.KeepAnchor, 2)
        dialog.document.setTextCursor(cursor)
        self.assertFalse(dialog._is_code_copy(dialog.document))

    def test_four_scenes_and_reading_reminder(self):
        dialog = self.open_dialog()
        egg = dialog.copy_tiles

        def trigger():
            for _ in range(5):
                QTest.keyClick(dialog.document, Qt.Key_C, Qt.ControlModifier)

        with patch("app.copy_tiles.QDesktopServices.openUrl", return_value=True) as browser:
            trigger()
            self.assertEqual(egg.stage, 1)
            egg.reset()
            trigger()
            self.assertEqual(egg.stage, 2)
            self.assertEqual(egg.tiles[0].grab().toImage().pixelColor(10, 10).name(), "#000000")
            egg.reset()
            trigger()
            self.assertEqual(egg.stage, 3)
            self.assertFalse(egg.scene.letters)
            egg._advance()
            self.assertFalse(egg.scene.letters[0].isEmpty())
            QTest.keyClick(egg.scene, Qt.Key_Escape)
            self.assertIsNone(egg.scene)
            self.assertTrue(dialog.isVisible())
            self.assertTrue(dialog.read_reminder.isVisible())

            dialog.read_reminder.hide()
            trigger()
            self.assertEqual(egg.stage, 4)
            self.assertTrue(egg.scene.isVisible())
            QTest.keyClick(egg.scene, Qt.Key_Escape)
            self.assertIsNone(egg.scene)
            browser.assert_not_called()
            self.assertTrue(dialog.read_reminder.isVisible())
            self.app.setProperty("copyEggStage", 3)
            trigger()
            egg.scene.visit.click()
            self.assertIsNone(egg.scene)
            browser.assert_called_once()
            self.assertEqual(browser.call_args.args[0].toString(), "https://space.bilibili.com/430029253")
            trigger()
            self.assertEqual(egg.stage, 1)

    def test_fourth_prompt_appears_before_automatic_visit(self):
        dialog = self.open_dialog()
        egg = dialog.copy_tiles
        self.app.setProperty("copyEggStage", 3)
        with patch("app.copy_tiles.QDesktopServices.openUrl", return_value=True) as browser:
            for _ in range(5):
                QTest.keyClick(dialog.document, Qt.Key_C, Qt.ControlModifier)
            self.assertTrue(egg.scene.isVisible())
            self.app.processEvents()
            self.assertTrue(egg.scene.open_timer.isActive())
            spy = QSignalSpy(egg.reminder)
            QTest.qWait(250)
            browser.assert_not_called()
            self.assertTrue(spy.wait(3500))
            browser.assert_called_once()
            self.assertEqual(browser.call_args.args[0].toString(), "https://space.bilibili.com/430029253")
            self.assertIsNone(egg.scene)
            self.assertTrue(dialog.read_reminder.isVisible())

    def test_closing_a_painted_invite_cancels_pending_visit(self):
        dialog = self.open_dialog()
        with patch("app.copy_tiles.QDesktopServices.openUrl", return_value=True) as browser:
            for cancel in ("escape", "close_owner"):
                self.app.setProperty("copyEggStage", 3)
                for _ in range(5):
                    QTest.keyClick(dialog.document, Qt.Key_C, Qt.ControlModifier)
                invite = dialog.copy_tiles.scene
                self.app.processEvents()
                self.assertTrue(invite.open_timer.isActive())
                if cancel == "escape":
                    QTest.keyClick(invite, Qt.Key_Escape)
                else:
                    dialog.reject()
                self.assertFalse(invite.open_timer.isActive())
            QTest.qWait(2200)
            browser.assert_not_called()
