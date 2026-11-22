"""Model browser for Unreal archives and loose model folders."""
from pathlib import Path

from fluentpy import widgets as W
from PySide6.QtCore import Qt, QThread, QTimer, Signal, QSortFilterProxyModel
from PySide6.QtGui import QStandardItem, QStandardItemModel
from PySide6.QtWidgets import (QFileDialog, QHBoxLayout, QLabel, QListView, QMainWindow, QSplitter,
                               QStackedWidget, QVBoxLayout, QWidget)

from app.model_drag import ModelDrag
from app.about import AboutPage
from app.credits import show_credits
from app.processing import ProcessingNotice
from app.profile_wizard import switch_game
from app.viewer import create_viewport
from core import game_library as library
from core.version import stamp


class LibraryJob(QThread):
    succeeded = Signal(object)
    failed = Signal(str)

    def __init__(self, fn, parent):
        super().__init__(parent)
        self.fn = fn

    def run(self):
        try:
            value = self.fn(self.isInterruptionRequested)
        except Exception as exc:
            self.failed.emit(str(exc))
        else:
            self.succeeded.emit(value)


class LibraryWindow(QMainWindow):
    def __init__(self, profile):
        super().__init__()
        self.profile = profile
        self.setWindowTitle(f"{profile.name} · VertexViewer {stamp()}")
        self.resize(1180, 720)
        self.setMinimumSize(690, 430)
        self.assets = {}
        self.current = ""
        self.bundle = None
        self.job = None
        self.closing = False
        self.processing = ProcessingNotice(self)
        self.drag = ModelDrag(self, folder=library.cache_dir(profile) / "drag-exports", bones=False)
        central = QWidget()
        sections = QStackedWidget()
        self.setCentralWidget(sections)
        sections.addWidget(central)
        self.about_page = AboutPage(back_text="返回模型库")
        sections.addWidget(self.about_page)
        self.about_page.back.connect(lambda: sections.setCurrentWidget(central))
        content = QVBoxLayout(central)
        content.setContentsMargins(20, 16, 20, 12)
        content.setSpacing(12)
        header = QHBoxLayout()
        title = QLabel(profile.name)
        title.setStyleSheet("font-size:22px; font-weight:600")
        header.addWidget(title, 1)
        self.switch_button = W.Button("游戏档案")
        self.switch_button.clicked.connect(lambda: switch_game(self))
        self.refresh_button = W.Button("重新扫描")
        self.refresh_button.clicked.connect(lambda: self.scan(True))
        self.export_button = W.AccentButton("导出 GLB")
        self.export_button.clicked.connect(self.export)
        self.settings_button = W.Button("设置")
        self.settings_menu = W.ActionMenu(self.settings_button)
        self.settings_menu.add_action("关于", callback=lambda: sections.setCurrentWidget(self.about_page))
        self.settings_menu.add_action("感谢名单", callback=lambda: show_credits(self))
        self.settings_button.clicked.connect(lambda: self.settings_menu.popup(self.settings_button))
        for button in (self.switch_button, self.refresh_button, self.settings_button, self.export_button):
            header.addWidget(button)
        content.addLayout(header)
        splitter = QSplitter(Qt.Horizontal)
        sidebar = QWidget()
        tools = QVBoxLayout(sidebar)
        tools.setContentsMargins(0, 0, 8, 0)
        self.search = W.LineEdit()
        self.search.setPlaceholderText("搜索模型名称或路径")
        tools.addWidget(self.search)
        self.counter = QLabel("模型库")
        tools.addWidget(self.counter)
        self.list = QListView()
        self.list.setUniformItemSizes(True)
        self.list.setHorizontalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        self.source = QStandardItemModel(self)
        self.proxy = QSortFilterProxyModel(self)
        self.proxy.setSourceModel(self.source)
        self.proxy.setFilterCaseSensitivity(Qt.CaseInsensitive)
        self.proxy.setFilterRole(Qt.UserRole)
        self.list.setModel(self.proxy)
        self.search.textChanged.connect(self.filter)
        self.list.selectionModel().currentChanged.connect(self.select)
        self.drag.bind(self.list.viewport(), self.drag_item)
        tools.addWidget(self.list, 1)
        splitter.addWidget(sidebar)
        self.preview = QStackedWidget()
        empty = QLabel("选择左侧的模型以预览")
        empty.setAlignment(Qt.AlignCenter)
        self.preview.addWidget(empty)
        self.view = create_viewport(self)
        self.drag.bind(self.view.inner, lambda event: (self.bundle, self.current) if self.bundle else None)
        self.preview.addWidget(self.view)
        splitter.addWidget(self.preview)
        splitter.setStretchFactor(1, 1)
        splitter.setSizes([350, 790])
        content.addWidget(splitter, 1)
        self.message = QLabel()
        self.message.setWordWrap(True)
        self.message.setTextFormat(Qt.PlainText)
        self.message.setTextInteractionFlags(Qt.TextSelectableByMouse)
        content.addWidget(self.message)
        self.export_button.setEnabled(False)
        QTimer.singleShot(0, self.scan)

    def filter(self, text):
        self.proxy.setFilterFixedString(text)
        self.counter.setText(f"模型  {self.proxy.rowCount():,} / {len(self.assets):,}")

    def status(self, message):
        self.message.setText(message)

    def toast(self, title, detail, **kwargs):
        self.status(f"{title} · {detail}")

    def drag_item(self, event):
        index = self.list.indexAt(event.position().toPoint())
        if self.bundle and index.isValid() and self.path_for(index) == self.current:
            return self.bundle, self.current
        return None

    def run_job(self, message, fn, done):
        if self.job is not None or self.closing:
            return
        self.list.setEnabled(False)
        self.refresh_button.setEnabled(False)
        self.export_button.setEnabled(False)
        self.search.setEnabled(False)
        self.status(message)
        token = self.processing.begin(message)
        job = self.job = LibraryJob(fn, self)
        result = {"message": ""}
        def ok(value):
            if not self.closing:
                try:
                    done(value)
                except Exception as exc:
                    fail(str(exc))
        def fail(detail):
            if not self.closing:
                self.status(detail)
                result["message"] = "处理失败，请查看窗口下方的说明"
        def finished():
            self.processing.end(token, message=result["message"])
            self.job = None
            job.deleteLater()
            if not self.closing:
                self.list.setEnabled(True)
                self.refresh_button.setEnabled(True)
                self.search.setEnabled(True)
                self.export_button.setEnabled(self.bundle is not None)
        job.succeeded.connect(ok)
        job.failed.connect(fail)
        job.finished.connect(finished)
        job.start()

    def scan(self, refresh=False):
        def ready(rows):
            self.assets = rows
            self.source.clear()
            for path in sorted(rows, key=lambda k: (Path(k).stem.casefold(), k)):
                item = QStandardItem(Path(path).stem)
                item.setEditable(False)
                item.setData(path, Qt.UserRole)
                item.setToolTip(path)
                self.source.appendRow(item)
            self.filter(self.search.text())
            self.bundle = None
            self.current = ""
            self.view.set_mesh(None)
            self.preview.setCurrentIndex(0)
            self.status("选择模型即可预览" if rows else "目录中未找到 GLB、glTF、OBJ 或 UEModel 文件。")
        self.run_job("正在扫描模型库…", lambda cancel: library.scan(self.profile, cancel, refresh=refresh), ready)

    def path_for(self, index):
        return index.data(Qt.UserRole)

    def select(self, current, previous):
        if not current.isValid() or self.job is not None:
            return
        path = self.path_for(current)
        self.bundle = None
        self.current = ""
        self.view.set_mesh(None)
        self.preview.setCurrentIndex(0)
        def ready(bundle):
            self.preview.setCurrentIndex(1)
            self.view.set_mesh(bundle.mesh, bundle.materials, bundle.textures)
            self.bundle = bundle
            self.current = path
            self.status(f"{self.assets[path]}  ·  {self.view.triangle_count:,} 个三角形  ·  {path}")
        self.run_job("正在读取模型…", lambda cancel: library.model(self.profile, path, cancel), ready)

    def export(self):
        if not self.bundle:
            return
        path, _ = QFileDialog.getSaveFileName(self, "导出模型", self.bundle.display_name + ".glb", "glTF 二进制 (*.glb)")
        if path:
            bundle = self.bundle
            self.run_job("正在导出 GLB…", lambda _: library.save_glb(bundle, path),
                         lambda result: self.status("已导出到 " + result))

    def closeEvent(self, event):
        self.closing = True
        if self.job:
            self.job.requestInterruption()
            self.job.wait()
        self.drag.shutdown()
        super().closeEvent(event)
