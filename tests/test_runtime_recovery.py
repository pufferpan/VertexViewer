import os
import sys
import tempfile
import unittest
from importlib.machinery import EXTENSION_SUFFIXES
from pathlib import Path
from unittest.mock import patch

from app import __main__ as launcher


class RuntimeRecoveryTest(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.bundle = Path(scratch.name)
        self.missing = ModuleNotFoundError(name="numpy._core._multiarray_umath")
        self.failure = ImportError("NumPy failed to initialize")
        self.failure.__cause__ = self.missing

    def test_only_retry_when_the_native_extension_is_absent(self):
        self.assertTrue(launcher._numpy_file_missing(self.failure, self.bundle))
        self.assertFalse(launcher._numpy_file_missing(ModuleNotFoundError(name="other"), self.bundle))
        folder = self.bundle / "numpy" / "_core"
        folder.mkdir(parents=True)
        (folder / ("_multiarray_umath" + EXTENSION_SUFFIXES[0])).touch()
        self.assertFalse(launcher._numpy_file_missing(self.failure, self.bundle))

    @unittest.skipUnless(sys.platform == "win32", "Windows one-file recovery")
    def test_relaunch_extracts_once_and_keeps_profile_arguments(self):
        args = [sys.executable, "--game-profile", "builtin"]
        with (patch.object(sys, "frozen", True, create=True),
              patch.object(sys, "_MEIPASS", str(self.bundle), create=True),
              patch.object(launcher, "_open_log", return_value=None),
              patch.object(launcher, "_run", side_effect=self.failure),
              patch.dict(os.environ, VERTEXVIEWER_RUNTIME_RETRY=""),
              patch("subprocess.Popen") as spawn):
            self.assertEqual(launcher.main(args), 0)
            env = spawn.call_args.kwargs["env"]
            self.assertEqual(spawn.call_args.args[0], args)
            self.assertEqual(env["PYINSTALLER_RESET_ENVIRONMENT"], "1")
            self.assertEqual(env["VERTEXVIEWER_RUNTIME_RETRY"], "1")
            os.environ.update(VERTEXVIEWER_RUNTIME_RETRY="1")
            with (patch("PySide6.QtWidgets.QApplication"),
                  patch("PySide6.QtWidgets.QMessageBox.critical") as notice):
                self.assertEqual(launcher.main(args), 1)
            notice.assert_called_once()
            spawn.assert_called_once()
