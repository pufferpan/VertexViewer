import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import numpy as np
from PySide6.QtCore import QRect
from PySide6.QtGui import QColor, QImage, QPainter
from PySide6.QtWidgets import QApplication, QWidget

from app.fallback_view import FallbackViewer
from app.preview_background import BackgroundPicker, PreviewBackground, read_background_image
from core import loader
from render.selftest import build_scene_mesh
from render.viewer import OffscreenViewer, SceneState, mesh_bounds


class PreviewBackgroundTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name) / "测试背景.png"
        image = QImage(120, 60, QImage.Format_RGBA8888)
        image.fill(QColor("yellow"))
        painter = QPainter(image)
        painter.fillRect(30, 0, 30, 60, QColor("red"))
        painter.fillRect(60, 0, 30, 60, QColor("blue"))
        painter.end()
        for y in range(30, 60):
            for x in range(30, 60):
                image.setPixelColor(x, y, QColor(255, 255, 255, 0))
        self.assertTrue(image.save(str(self.path)))
        self.image = read_background_image(str(self.path))

    def test_settings_sync_cancel_and_missing_image(self):
        config = self.path.with_name("config.json")
        config.write_text('{"existing_setting": true}', encoding="utf-8")
        host = QWidget()
        host.toast, host.status = Mock(), Mock()
        with patch.object(loader, "_CONFIG", str(config)):
            bg = PreviewBackground(host)
            first, second = BackgroundPicker(bg, host), BackgroundPicker(bg, host)
            first.combo.setCurrentIndex(first.combo.findData("green"))
            self.assertEqual(second.combo.currentData(), "green")
            with patch("app.preview_background.QColorDialog.getColor", return_value=QColor()):
                first.combo.setCurrentIndex(first.combo.findData("color"))
            self.assertEqual(first.combo.currentData(), "green")
            with patch("app.preview_background.QColorDialog.getColor", return_value=QColor("#214365")):
                first.combo.setCurrentIndex(first.combo.findData("color"))
            with patch("app.preview_background.QFileDialog.getOpenFileName", return_value=(str(self.path), "")):
                second.combo.setCurrentIndex(second.combo.findData("image"))
            self.assertEqual((first.combo.currentData(), bg.image.size()), ("image", self.image.size()))
            restored = PreviewBackground(host)
            restored.restore()
            self.assertEqual((restored.kind, restored.color.name()), ("image", "#214365"))
            self.path.write_bytes(b"broken")
            with self.assertRaises(ValueError):
                bg.apply("image", path=str(self.path))
            self.assertIsNotNone(bg.image)
            self.path.unlink()
            restored.restore()
            self.assertEqual(restored.kind, "color")
            host.toast.assert_called_once()
            self.assertTrue(json.loads(config.read_text("utf-8"))["existing_setting"])

    def test_image_crop_matches_software_and_gpu_and_green_is_exact(self):
        state = SceneState(background="image", background_image=self.image, background_color=(16, 32, 48),
                           exposure_ev=2)
        try:
            gpu = OffscreenViewer(state, 120, 60)
        except RuntimeError as error:
            if "could not be created" in str(error) or "make the offscreen GL context current" in str(error):
                self.skipTest(str(error))
            raise
        self.addCleanup(gpu.release)
        software = FallbackViewer()
        software.set_background("image", color=state.background_color, image=self.image)
        for w, h in ((60, 60), (120, 30), (30, 60)):
            frame = gpu.render(w, h)
            target = QImage(w, h, QImage.Format_RGBA8888)
            painter = QPainter(target)
            software._paint_background(painter, QRect(0, 0, w, h))
            painter.end()
            for x, y, expected in ((w//3, h//4, (255, 0, 0)), (2*w//3, h//4, (0, 0, 255)),
                                   (w//3, 3*h//4, (16, 32, 48))):
                self.assertEqual(tuple(frame[y, x, :3]), expected)
                self.assertEqual(target.pixelColor(x, y).getRgb()[:3], expected)
            if w == 120:
                self.assertEqual(tuple(frame[3, 3, :3]), (255, 255, 0))
        state.background = "green"
        self.assertTrue((gpu.render(96, 64) == (0, 255, 0, 255)).all())
        state.mesh, state.materials, state.textures = build_scene_mesh()
        state.camera.frame(*mesh_bounds(state.mesh, 0))
        with_model = gpu.render(240, 160)
        is_green = np.all(with_model == (0, 255, 0, 255), axis=2)
        self.assertTrue(is_green[0].all())
        self.assertGreater(np.count_nonzero(~is_green), 500)
        state.background = "color"
        custom = gpu.render(240, 160)
        self.assertEqual(tuple(custom[0, 0, :3]), (16, 32, 48))
        self.assertTrue(np.any(np.all(with_model == custom, axis=2) & ~is_green))
