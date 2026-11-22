import unittest
from unittest.mock import patch

from PySide6.QtCore import QRect, Qt, QUrl
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QPushButton

from app.about import AboutPage


class AboutEggTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.page = AboutPage()
        self.page.resize(820, 520)
        self.page.show()
        self.app.processEvents()
        self.addCleanup(self.page.deleteLater)
        self.addCleanup(self.page.close)

    def click_logo(self, count):
        for _ in range(count):
            QTest.mouseClick(self.page.logo, Qt.LeftButton)

    def test_click_streak_follow_and_reopen(self):
        egg = self.page.egg
        self.click_logo(3)
        QTest.qWait(760)
        self.click_logo(4)
        self.assertFalse(egg.windows)
        self.click_logo(1)
        windows = tuple(egg.windows)
        self.assertEqual(len({w.width() for w in windows}), 4)
        self.assertTrue(all(w.isWindow() and w.isVisible() for w in windows))
        self.click_logo(5)
        self.assertEqual(tuple(egg.windows), windows)
        button = windows[-1].findChild(QPushButton)
        self.assertEqual(button.text(), "关注河豚潘喵~")
        with patch("app.about_egg.QDesktopServices.openUrl", return_value=True) as open_url:
            QTest.mouseClick(button, Qt.LeftButton)
            egg.follow()
            open_url.assert_called_once_with(QUrl("https://space.bilibili.com/430029253"))
        self.assertFalse(egg.windows)
        self.assertFalse(egg.timer.isActive())
        self.click_logo(5)
        self.assertEqual(len(egg.windows), 4)
        self.page.hide()
        self.assertFalse(egg.windows)

    def test_hits_screen_edges_and_pauses_for_click(self):
        self.click_logo(5)
        window = self.page.egg.windows[0]
        bounds = QRect(-1600, -900, 1600, 900)
        for direction in (1, -1):
            window.vx = window.vy = direction * 100
            if direction > 0:
                window.place(-window.width() - 1, -window.height() - 1)
            else:
                window.place(bounds.x() + 1, bounds.y() + 1)
            with patch.object(window, "underMouse", return_value=False):
                window.advance(bounds, .05)
            self.assertTrue(bounds.contains(window.geometry()))
            self.assertEqual((window.vx, window.vy), (-direction * 100,) * 2)
            resting = window.pos()
            with patch.object(window, "underMouse", return_value=True):
                window.advance(bounds, .05)
            self.assertEqual(window.pos(), resting)
