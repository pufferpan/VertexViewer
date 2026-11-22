"""Hold and drag a selected model as a native file drop."""
from __future__ import annotations

from dataclasses import dataclass
from hashlib import sha256
import os
from pathlib import Path
import re
import struct
from weakref import WeakKeyDictionary

from PySide6.QtCore import QEvent, QMimeData, QObject, QThread, QTimer, QUrl, Qt, Signal
from PySide6.QtGui import QDrag
from PySide6.QtWidgets import QApplication
from shiboken6 import isValid

from app.processing import notice_for, watch
from exporters import export_static_glb


def prepare_drop_file(bundle, vpath, folder, *, include_skin=True, skeleton_only=False):
    basename = Path(vpath.replace("\\", "/")).stem
    name = re.sub(r"[^\w-]+", "_", basename).strip("_")[:100] or "Model"
    if skeleton_only:
        name += "_Skeleton"
    key = sha256(f"{vpath}|skin={include_skin}|bones={skeleton_only}".encode("utf-8")).hexdigest()[:16]
    path = Path(folder) / key / (name + ".glb")
    if getattr(bundle, "original_glb", "") and include_skin and not skeleton_only:
        from core.game_library import save_glb
        return save_glb(bundle, path)
    return export_static_glb(bundle, path, png_compression=1, include_skin=include_skin,
                             skeleton_only=skeleton_only)["path"]


def file_mime(path):
    mime = QMimeData()
    mime.setUrls([QUrl.fromLocalFile(str(Path(path).resolve()))])
    if os.name == 'nt':
        # Qt exposes local URLs as CF_HDROP. Ask Explorer to copy the GLB,
        # including when the destination folder is on the same drive.
        mime.setData('application/x-qt-windows-mime;value="Preferred DropEffect"', struct.pack('<I', 1))
    return mime


class _PrepareFile(QThread):
    ready = Signal(str, str)

    def __init__(self, selection, folder, parent):
        super().__init__(parent)
        self.selection = selection
        self.folder = folder

    def run(self):
        try:
            bundle, vpath, include_skin, skeleton_only = self.selection
            result = prepare_drop_file(bundle, vpath, self.folder, include_skin=include_skin,
                                       skeleton_only=skeleton_only)
        except Exception as exc:
            self.ready.emit("", str(exc))
        else:
            self.ready.emit(result, "")


@dataclass
class _Press:
    widget: object
    selection: tuple
    position: object
    held: bool = False
    moved: bool = False


def _same(a, b):
    return a is not None and b is not None and a[0] is b[0] and a[1:] == b[1:]


class ModelDrag(QObject):
    def __init__(self, window, keep_skin=lambda: True, *, folder=None, bones=True):
        super().__init__(window)
        self._window = window
        self._keep_skin = keep_skin
        self._sources = WeakKeyDictionary()
        self._press = None
        self._worker = None
        self._ready = None
        self._dragging = False
        self._closing = False
        home = Path(os.environ.get("LOCALAPPDATA", str(Path.home())))
        self._folder = folder or home / "VertexViewer" / "drag-exports"
        self._bones = bones
        self._hold = QTimer(self)
        self._hold.setSingleShot(True)
        self._hold.setInterval(380)
        self._hold.timeout.connect(self._start_hold)

    def bind(self, widget, selection):
        self._sources[widget] = selection
        widget.installEventFilter(self)
        hint = "长按拖出模型 GLB"
        if self._bones:
            hint += "；按住 Shift 长按拖出单独的骨骼 GLB"
        widget.setToolTip("\n".join(filter(None, (widget.toolTip(), hint))))

    def eventFilter(self, watched, event):  # noqa: N802
        kind = event.type()
        if self._closing or self._dragging or kind not in (
                QEvent.Type.MouseButtonPress, QEvent.Type.MouseMove, QEvent.Type.MouseButtonRelease):
            return False
        if kind == QEvent.Type.MouseButtonPress:
            self._cancel_press()
            if event.button() == Qt.MouseButton.LeftButton and event.modifiers() in (Qt.NoModifier, Qt.ShiftModifier):
                selection = self._sources[watched](event)
                if selection and (self._bones or event.modifiers() != Qt.ShiftModifier) and getattr(selection[0], "mesh", None) and selection[0].mesh.lods:
                    selection = (*selection, self._keep_skin(), event.modifiers() == Qt.ShiftModifier)
                    self._press = _Press(watched, selection, event.globalPosition().toPoint())
                    if self._ready and _same(self._ready[0], selection) and Path(self._ready[1]).is_file():
                        self._press.held = True
                    else:
                        self._hold.start()
            return False
        press = self._press
        if press is None or press.widget is not watched:
            return False
        if kind == QEvent.Type.MouseButtonRelease:
            if event.button() == Qt.MouseButton.LeftButton:
                self._cancel_press()
            return False
        if not event.buttons() & Qt.MouseButton.LeftButton:
            self._cancel_press()
            return False
        if (event.globalPosition().toPoint() - press.position).manhattanLength() >= QApplication.startDragDistance():
            if not press.held:
                self._cancel_press()
                return False
            press.moved = True
            if self._ready and _same(self._ready[0], press.selection):
                QTimer.singleShot(0, self._start_drag)
        return press.held

    def _cancel_press(self):
        self._hold.stop()
        self._press = None

    def _start_hold(self):
        press = self._press
        if press is None or not isValid(press.widget) or not QApplication.mouseButtons() & Qt.MouseButton.LeftButton:
            self._cancel_press()
            return
        press.held = True
        self._prepare()

    def _prepare(self):
        if self._press is None or self._worker is not None:
            return
        selection = self._press.selection
        if self._ready and _same(self._ready[0], selection) and Path(self._ready[1]).is_file():
            self._window.status("拖到文件夹导出 GLB，或拖入编辑器")
            return
        label = "正在导出，请耐心等待。期间可以松开鼠标；提示消失后，再拖动模型即可放入其他软件或文件夹。"
        self._window.status("正在导出，可松开鼠标等待")
        worker = self._worker = _PrepareFile(selection, self._folder, self)
        worker.ready.connect(self._prepared)
        worker.finished.connect(self._finished)
        worker.notice = watch(self._window, worker, label, message="")
        worker.start()

    def _prepared(self, path, error):
        worker = self.sender()
        if self._closing or self._worker is not worker:
            return
        notice = notice_for(self._window)
        if notice is not None:
            notice.end(worker.notice, message="")
        if error:
            if self._press and _same(self._press.selection, worker.selection):
                self._cancel_press()
            self._window.status("无法拖出模型 · " + error)
            self._window.toast("无法拖出模型", error, ok=False)
        else:
            self._ready = (worker.selection, path)
            if (self._press and self._press.moved and _same(self._press.selection, worker.selection)
                    and self._start_drag()):
                return
            self._window.status("已导出，可以直接拖到其他软件或文件夹")

    def _finished(self):
        worker = self.sender()
        self._worker = None
        worker.deleteLater()
        if self._press and self._press.held and not _same(self._press.selection, worker.selection):
            self._prepare()

    def _start_drag(self):
        press = self._press
        if self._dragging or not press or not press.moved or not press.held or not self._ready:
            return False
        if not isValid(press.widget) or not QApplication.mouseButtons() & Qt.MouseButton.LeftButton:
            self._cancel_press()
            return False
        if not _same(press.selection, self._ready[0]) or not Path(self._ready[1]).is_file():
            return False
        drag = QDrag(press.widget)
        drag.setMimeData(file_mime(self._ready[1]))
        notice = notice_for(self._window)
        if notice is not None:
            notice.clear_reminder()
        self._cancel_press()
        self._dragging = True
        try:
            result = drag.exec(Qt.DropAction.CopyAction, Qt.DropAction.CopyAction)
        finally:
            self._dragging = False
            drag.deleteLater()
        message = "模型已交给目标窗口" if result == Qt.DropAction.CopyAction else "已取消拖放"
        self._window.status(message)
        if notice is not None:
            notice.remind(message)
        return True

    def shutdown(self):
        self._closing = True
        self._cancel_press()
        if self._worker is not None:
            self._worker.wait()
