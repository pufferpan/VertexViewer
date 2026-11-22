"""Navigation pages.

    LibraryPage   模型库  -- browser | viewport | inspector + bottom status strip
    MaterialsPage 材质与贴图 -- material slots and texture preview
    ExportPage    导出    -- OBJ export options, runs `exporters.obj`
    SettingsPage  设置    -- theme, cache lifecycle, backends, about

All widgets come from `app.fluent_api` so the same code runs on the vendored
FluentPy (XDDXMT) / the pure-Qt self drawn fallback.
"""
from __future__ import annotations

import os
import sys
import time
from typing import Dict, List, Optional

import numpy as np
from fluentpy import widgets as W
from PySide6.QtWidgets import QStackedWidget
from app.about import AboutPage

from app.fluent_api import (BodyLabel, CaptionLabel, CardWidget, ComboBox,
                            PrimaryPushButton, ProgressBar, PushButton,
                            QHBoxLayout, QHeaderView, QImage,
                            QLabel, QListWidget, QListWidgetItem, QPixmap,
                            QPlainTextEdit, QSizePolicy, QSplitter,
                            QTableWidget, QTableWidgetItem, QVBoxLayout,
                            QWidget, ScrollArea, StrongBodyLabel, SwitchButton,
                            Theme, TitleLabel, Qt, isDarkTheme, qicon, setTheme,
                            QApplication, QMessageBox)
from app.inspector import Inspector, STYLE_NAMES
from app.preview_background import BackgroundPicker
from app.processing import busy

_app_dir = os.path.dirname(sys.executable) if getattr(sys, "frozen", False) else os.path.dirname(os.path.dirname(__file__))
CAPTURE_DIR = os.path.abspath(os.path.join(_app_dir, "captures"))


def _gen_tex_candidates(vpath: str, limit: int = 32):
    """GenTexDirHD twin pak entries for a model, as (name, vpath) pairs.

    The texture assets are stored in their own pak (…/Content/GenTexDirHD/Game/
    Models/<folder>/…) rather than next to the mesh, so a model that the loader
    has not decoded yet still gets a meaningful list here.
    """
    from core import loader
    folder = loader.tex_dir_for(vpath) if vpath else None
    if not folder:
        return []
    found = []
    for path in loader._under(folder + "/"):
        name, ext = os.path.splitext(os.path.basename(path))
        if ext.casefold() == ".uasset" and name.startswith("T_"):
            found.append((name, path))
            if len(found) >= limit:
                break
    return sorted(found)


def human_bytes(count: float) -> str:
    units = ("B", "KB", "MB", "GB", "TB")
    value = float(max(0.0, count))
    for unit in units:
        if value < 1024.0 or unit == units[-1]:
            return f"{value:.1f} {unit}" if unit != "B" else f"{int(value)} B"
        value /= 1024.0
    return f"{value:.1f} TB"


def _elide(text: str, limit: int = 90) -> str:
    if len(text) <= limit:
        return text
    keep = limit - 3
    head = keep // 2
    return f"{text[:head]}…{text[-(keep - head):]}"


def texture_pixmap(tex, size: int = 96) -> Optional[QPixmap]:
    """Texture.rgba (H,W,4) uint8 -> scaled QPixmap."""
    rgba = getattr(tex, "rgba", None)
    if rgba is None:
        return None
    try:
        arr = np.ascontiguousarray(rgba)
    except Exception:                                       # noqa: BLE001
        return None
    if arr.ndim == 2:
        arr = np.dstack([arr, arr, arr, np.full(arr.shape, 255, arr.dtype)])
    if arr.ndim != 3 or arr.shape[2] < 3:
        return None
    if arr.dtype != np.uint8:
        arr = np.clip(arr, 0, 255).astype(np.uint8)
    if arr.shape[2] == 3:
        arr = np.dstack([arr, np.full(arr.shape[:2], 255, np.uint8)])
    arr = np.ascontiguousarray(arr[..., :4])
    height, width = arr.shape[:2]
    image = QImage(arr.data, width, height, width * 4,
                   QImage.Format.Format_RGBA8888)
    if size and (width > size or height > size):
        image = image.scaled(size, size, Qt.KeepAspectRatio, Qt.SmoothTransformation)
    return QPixmap.fromImage(image.copy())


# --------------------------------------------------------------------------- #
# model library page
# --------------------------------------------------------------------------- #
class StatusStrip(QWidget):
    def __init__(self, window, parent=None) -> None:
        super().__init__(parent)
        self.host_window = window
        row = QHBoxLayout(self)
        row.setContentsMargins(10, 4, 10, 4)
        row.setSpacing(14)
        self.icon_label = QLabel(self)
        self.icon_label.setFixedSize(24, 24)
        self.icon_label.setScaledContents(True)
        self.icon_label.setVisible(False)
        self.path_label = BodyLabel("未加载资产")
        self.path_label.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
        self.tris_label = BodyLabel("三角形 0")
        self.tris_label.setSizePolicy(QSizePolicy.Minimum, QSizePolicy.Preferred)
        self.cache_label = BodyLabel("缓存 0 B")
        self.cache_label.setSizePolicy(QSizePolicy.Minimum, QSizePolicy.Preferred)
        self.progress = ProgressBar(self)
        self.progress.setFixedWidth(160)
        self.progress.setVisible(False)
        row.addWidget(self.icon_label)
        row.addWidget(self.path_label, 1)
        row.addWidget(self.tris_label)
        row.addWidget(self.cache_label)
        row.addWidget(self.progress)
        self.setFixedHeight(34)

    def set_asset(self, text: str) -> None:
        self.path_label.setText(_elide(text))

    def set_icon(self, path: Optional[str]) -> None:
        """状态栏左侧的物品图标（没有就隐藏）。"""
        if not path or not os.path.isfile(path):
            self.icon_label.setVisible(False)
            return
        pix = QPixmap(path)
        if pix.isNull():
            self.icon_label.setVisible(False)
            return
        self.icon_label.setPixmap(pix.scaled(24, 24, Qt.KeepAspectRatio,
                                            Qt.SmoothTransformation))
        self.icon_label.setVisible(True)

    def set_triangles(self, count: int) -> None:
        self.tris_label.setText(f"三角形 {count:,}")
        self.tris_label.setMinimumWidth(self.tris_label.sizeHint().width() + 2)

    def set_cache(self, size: int) -> None:
        self.cache_label.setText(f"缓存 {human_bytes(size)}")
        self.cache_label.setMinimumWidth(self.cache_label.sizeHint().width() + 2)

    def set_progress(self, value: Optional[float]) -> None:
        if value is None:
            self.progress.setVisible(False)
            return
        self.progress.setVisible(True)
        if value < 0:
            self.progress.setRange(0, 0)
        else:
            self.progress.setRange(0, 100)
            self.progress.setValue(int(max(0, min(100, value))))


class LibraryPage(QWidget):
    def __init__(self, window, viewport, parent=None) -> None:
        super().__init__(parent)
        self.setObjectName("libraryPage")
        self.host_window = window
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        toolbar = QWidget(self)
        toolbar.setObjectName("libraryToolbar")
        bar = QHBoxLayout(toolbar)
        bar.setContentsMargins(12, 8, 12, 8)
        bar.setSpacing(8)
        self.open_button = PushButton(qicon("folder"), "游戏目录", toolbar)
        self.uef_open_button = PushButton(qicon("folder"), ".uemodel", toolbar)
        self.export_button = PushButton(qicon("save"), "导出 OBJ", toolbar)
        self.glb_button = PushButton(qicon("save"), "导出 GLB", toolbar)
        self.glb_button.setToolTip("导出 GLB。默认包含模型原有的骨骼与权重，长按拖出也使用此设置")
        self.blender_button = PushButton(qicon("play"), "Blender", toolbar)
        self.blender_button.setToolTip("导出当前模型并用 Blender 打开；视口里按住 Ctrl+Shift 拖动也能触发")
        self.capture_button = PushButton(qicon("camera"), "抓图", toolbar)
        self.fullscreen_button = PushButton(qicon("fullscreen"), "全屏", toolbar)
        for button in (self.open_button, self.uef_open_button, self.export_button,
                       self.glb_button, self.blender_button, self.capture_button, self.fullscreen_button):
            bar.addWidget(button)
        self.more_button = PushButton('更多', toolbar)
        self.more_menu = W.ActionMenu(self.more_button)
        self.more_menu.add_action("仅导出骨骼 GLB", callback=lambda: window.export_glb(skeleton_only=True))
        for button, label in ((self.open_button, '选择游戏目录'),
                              (self.uef_open_button, '打开 .uemodel'),
                              (self.export_button, '导出 OBJ'),
                              (self.blender_button, '发送到 Blender'),
                              (self.fullscreen_button, '全屏')):
            bar.removeWidget(button)
            button.hide()
            self.more_menu.add_action(label, callback=button.click)
        self.more_button.clicked.connect(lambda: self.more_menu.popup(self.more_button))
        bar.addWidget(self.more_button)
        from app.profile_wizard import switch_game
        self.profiles_button = PushButton("游戏档案", toolbar)
        self.profiles_button.setToolTip("当前档案 · 三角洲行动（示例档案）")
        self.profiles_button.clicked.connect(lambda: switch_game(window))
        bar.addWidget(self.profiles_button)
        bar.addStretch(1)
        self.parameters_button = PushButton('参数', toolbar)
        self.parameters_button.setCheckable(True)
        self.parameters_button.setToolTip('显示材质与灯光参数')
        self.parameters_button.clicked.connect(self._update_panels)
        bar.addWidget(self.parameters_button)
        self.melee_button = PushButton(qicon("play"), "播放刀皮检视", toolbar)
        self.melee_button.clicked.connect(window.toggle_inspect)
        self.melee_button.hide()
        bar.addWidget(self.melee_button)
        self.character_button = PushButton(qicon("play"), "角色动作", toolbar)
        self.character_button.setToolTip("打开独立的角色与动作页面")
        self.character_button.clicked.connect(lambda: window.switchTo(window.character_page))
        bar.addWidget(self.character_button)
        self.backend_label = CaptionLabel("渲染器：—")
        bar.addWidget(self.backend_label)
        root.addWidget(toolbar)

        splitter = QSplitter(Qt.Horizontal, self)
        self.splitter = splitter
        splitter.setContentsMargins(8, 0, 8, 0)
        self.browser = window.browser
        self.viewport = viewport
        self.inspector = Inspector(window, self)
        splitter.addWidget(self.browser)
        splitter.addWidget(self.viewport)
        splitter.addWidget(self.inspector)
        splitter.setStretchFactor(0, 0)
        splitter.setStretchFactor(1, 1)
        splitter.setStretchFactor(2, 0)
        splitter.setSizes([372, 880, 310])
        root.addWidget(splitter, 1)

        self.status = StatusStrip(window, self)
        root.addWidget(self.status)

        self.open_button.clicked.connect(window.open_game_dir)
        self.uef_open_button.clicked.connect(self._open_uemodel)
        self.export_button.clicked.connect(window.export_current)
        self.glb_button.clicked.connect(lambda: window.export_glb())
        self.blender_button.clicked.connect(lambda: window.send_to_blender())
        self.capture_button.clicked.connect(window.capture_view)
        self.fullscreen_button.clicked.connect(window.toggle_fullscreen)
        self.refresh_backend()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if hasattr(self, 'inspector'):
            self._update_panels()

    def _update_panels(self, *_):
        narrow = self.width() < 1040
        parameters = self.parameters_button.isChecked()
        self.browser.setVisible(not narrow or not parameters)
        self.inspector.setVisible(parameters)
        self.backend_label.setVisible(False)

    def refresh_backend(self) -> None:
        vp = self.viewport
        name = "OpenGL" if vp.is_gl else "软件着色"
        self.backend_label.setText(name)
        self.backend_label.setToolTip(f"渲染器：{name}\n{vp.backend_detail}")

    def refresh_cache(self) -> None:
        try:
            self.status.set_cache(self.host_window.cache.size_bytes())
        except Exception:                                   # noqa: BLE001
            pass


# --------------------------------------------------------------------------- #
# textures
# --------------------------------------------------------------------------- #
    def _open_uemodel(self) -> None:
        """直接打开 UEFormat `.uemodel`（别人用 FModel/UEFormat 导出的也能看）。"""
        from app.fluent_api import QFileDialog
        from core import ueformat as _uef
        from core.types import ModelBundle

        path, _ = QFileDialog.getOpenFileName(self, "打开 .uemodel", "",
                                              "UEFormat 模型 (*.uemodel)")
        if not path:
            return
        try:
            mesh, name, obj_path = _uef.read_uemodel(path)
        except Exception as exc:                            # noqa: BLE001
            self._append(f"打不开 {os.path.basename(path)}：{type(exc).__name__}: {exc}")
            return
        bundle = ModelBundle(mesh=mesh, materials=[], textures=[],
                             display_name=name or os.path.basename(path))
        # 视图和检查器都吃同一个 bundle
        views = [self.host_window.viewport, getattr(self.host_window, "inspector", None)]
        self.host_window.set_bundle(bundle) if hasattr(self.host_window, "set_bundle") else None
        try:
            self.host_window.viewport.set_mesh(mesh, [], [])
        except Exception:                                   # noqa: BLE001
            pass
        self._append(f"已打开 UEFormat 模型 {os.path.basename(path)} · "
                     f"{len(mesh.lods)} LOD · {len(mesh.lods[0].indices)//3:,} 三角形")

class MaterialsPage(QWidget):
    SLOTS = {
        "base_color_texture": "基础色", "normal_texture": "法线", "orm_texture": "材质通道",
        "emissive_texture": "自发光", "roughness_texture": "粗糙度", "metallic_texture": "金属度",
        "hair_data_texture": "毛发数据", "hair_mask_texture": "染色遮罩", "hair_color_texture": "毛发颜色",
        "skin_data_texture": "皮肤数据", "skin_micro_texture": "皮肤细节",
        "surface_base_texture": "表面基础色", "surface_mra_texture": "表面材质通道",
    }

    def __init__(self, window, parent=None):
        super().__init__(parent)
        self.setObjectName("materialsPage")
        self.host_window = window
        self._materials, self._textures, self._visible = [], [], []
        self._candidates, self._by_path, self._by_name = [], {}, {}
        root = QVBoxLayout(self)
        root.setContentsMargins(18, 16, 18, 14)
        header = QHBoxLayout()
        header.addWidget(TitleLabel("材质与贴图"))
        self.count_label = CaptionLabel("未加载模型")
        header.addWidget(self.count_label, 1)
        root.addLayout(header)
        split = QSplitter(Qt.Horizontal, self)
        split.setChildrenCollapsible(False)
        root.addWidget(split, 1)
        left = QWidget(split)
        controls = QVBoxLayout(left)
        controls.setContentsMargins(0, 0, 8, 0)
        self.table = QTableWidget(0, 3, left)
        self.table.setHorizontalHeaderLabels(["材质", "金属度", "粗糙度"])
        self.table.verticalHeader().hide()
        self.table.setSelectionBehavior(QTableWidget.SelectRows)
        self.table.setSelectionMode(QTableWidget.SingleSelection)
        self.table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.table.horizontalHeader().setSectionResizeMode(0, QHeaderView.Stretch)
        for col in (1, 2):
            self.table.horizontalHeader().setSectionResizeMode(col, QHeaderView.ResizeToContents)
        controls.addWidget(self.table, 1)
        self.detail = BodyLabel("")
        self.detail.setWordWrap(True)
        controls.addWidget(self.detail)
        self.apply_btn = PushButton("将所选材质应用到整个模型", left)
        self.apply_btn.setEnabled(False)
        self.apply_btn.clicked.connect(lambda: self.host_window.apply_material_index(self.table.currentRow()))
        controls.addWidget(self.apply_btn)

        right = QWidget(split)
        images = QVBoxLayout(right)
        images.setContentsMargins(8, 0, 0, 0)
        row = QHBoxLayout()
        row.addWidget(StrongBodyLabel("贴图"), 1)
        self.scope = ComboBox(right)
        self.scope.addItems(["当前材质", "模型全部贴图"])
        row.addWidget(self.scope)
        images.addLayout(row)
        self.preview = QLabel("选择模型以查看贴图", right)
        self.preview.setAlignment(Qt.AlignCenter)
        self.preview.setMinimumSize(120, 120)
        self.preview.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Ignored)
        self.preview.setStyleSheet("background-color: rgba(105,113,130,0.12); border-radius: 8px;")
        images.addWidget(self.preview, 3)
        self.info = CaptionLabel("")
        self.info.setWordWrap(True)
        images.addWidget(self.info)
        self.list = QListWidget(right)
        images.addWidget(self.list, 2)
        split.setSizes([380, 630])
        self.table.currentCellChanged.connect(self._select_material)
        self.scope.currentIndexChanged.connect(self._refresh_textures)
        self.list.currentRowChanged.connect(self._show_texture)
        self.preview.installEventFilter(self)

    @staticmethod
    def _path_key(path):
        path = str(path).replace("\\", "/").strip().casefold()
        if "/content/" in path:
            path = "/game/" + path.split("/content/", 1)[1]
        path = path.removesuffix(".uasset")
        # Unreal soft references include the export name after a dot.
        leaf = path.rsplit("/", 1)[-1]
        if "." in leaf and leaf.split(".", 1)[0] == leaf.split(".", 1)[1]:
            path = path.rsplit(".", 1)[0]
        return path

    def set_bundle(self, bundle, vpath=""):
        self._materials = list(getattr(bundle, "materials", ()) or ())
        self._textures = list(getattr(bundle, "textures", ()) or ())
        self._by_path, self._by_name = {}, {}
        for texture in self._textures:
            key = self._path_key(texture.pak_path)
            if key:
                self._by_path[key] = texture
            for name in {texture.name.casefold(), key.rsplit("/", 1)[-1]} - {""}:
                self._by_name.setdefault(name, []).append(texture)
        self._candidates = _gen_tex_candidates(vpath) if bundle and not self._textures else []
        rows = [(m.name, f"{m.metallic:.2f}", f"{m.roughness:.2f}", m.pak_path) for m in self._materials]
        if not rows:
            mesh = getattr(bundle, "mesh", None)
            refs = dict.fromkeys(s.material_path for lod in getattr(mesh, "lods", ())
                                 for s in lod.sections if s.material_path)
            rows = [(os.path.basename(p), "—", "—", p) for p in refs]
        self.table.blockSignals(True)
        self.table.clearContents()
        self.table.setRowCount(len(rows))
        for row, (name, metallic, roughness, path) in enumerate(rows):
            for column, value in enumerate((name, metallic, roughness)):
                item = QTableWidgetItem(value)
                item.setToolTip(path)
                self.table.setItem(row, column, item)
        if rows:
            self.table.setCurrentCell(0, 0)
        self.table.blockSignals(False)
        self.scope.blockSignals(True)
        self.scope.setCurrentIndex(0 if self._materials else 1)
        self.scope.blockSignals(False)
        self.scope.setEnabled(bool(self._materials))
        self.apply_btn.setEnabled(len(self._materials) > 1)
        self.count_label.setText(f"{len(rows)} 个材质 · {len(self._textures)} 张已载入贴图" if bundle else "未加载模型")
        self._select_material()

    def _select_material(self, *_):
        row = self.table.currentRow()
        if 0 <= row < len(self._materials):
            mat = self._materials[row]
            parent = os.path.basename(mat.parent) if mat.parent else "—"
            color = " / ".join(f"{c:.2f}" for c in mat.base_color)
            self.detail.setText(f"父材质  {_elide(parent, 35)}\n{mat.blend_mode} · "
                                f"{'双面' if mat.two_sided else '单面'}\n基础色  {color}")
            params = "\n".join(f"{name} = {v}" for name, v in mat.scalar_params.items())
            self.detail.setToolTip("\n".join(filter(None, (mat.pak_path, mat.parent, params))))
        else:
            self.detail.setText("仅有材质引用，尚无可预览的参数。" if self.table.rowCount() else "")
            self.detail.setToolTip("")
        self._refresh_textures()

    def _material_slots(self, mat):
        refs = [(label, getattr(mat, field, "")) for field, label in self.SLOTS.items()]
        if mat.weapon_effect:
            refs.extend([("特效遮罩", mat.weapon_effect.mask_texture), ("特效图案", mat.weapon_effect.pattern_texture)])
        refs.extend(mat.texture_params.items())
        grouped = {}
        for label, path in refs:
            if not path or not isinstance(path, str) or path.casefold() == "none":
                continue
            key = self._path_key(path)
            tex = self._by_path.get(key)
            if tex is None and key.startswith("/game/") and not key.startswith("/game/gentexdirhd/"):
                tex = self._by_path.get("/game/gentexdirhd" + key)
            if tex is None and "/" not in key:
                matches = self._by_name.get(key, ())
                tex = matches[0] if len(matches) == 1 else None
            group = grouped.setdefault(id(tex) if tex is not None else key, ([], path, tex))
            if label not in group[0]:
                group[0].append(label)
        return [(" / ".join(labels), path, tex) for labels, path, tex in grouped.values()]

    def _refresh_textures(self, *_):
        row = self.table.currentRow()
        if self.scope.currentIndex() == 0 and 0 <= row < len(self._materials):
            self._visible = self._material_slots(self._materials[row])
        else:
            self._visible = [("", t.pak_path, t) for t in self._textures]
            self._visible.extend(("", p, None) for _, p in self._candidates)
        self.list.blockSignals(True)
        self.list.clear()
        for label, path, tex in self._visible:
            name = tex.name if tex is not None else os.path.basename(path)
            item = QListWidgetItem(f"{label}   {name}" if label else name)
            item.setToolTip(path)
            if tex is None:
                item.setText(item.text() + "（未载入）")
            self.list.addItem(item)
        if self._visible:
            self.list.setCurrentRow(0)
        self.list.blockSignals(False)
        self._show_texture(self.list.currentRow())

    def _show_texture(self, row):
        self.preview.clear()
        self.info.clear()
        self.info.setToolTip("")
        if not 0 <= row < len(self._visible):
            self.preview.setText("当前材质没有贴图引用" if self.scope.currentIndex() == 0 else "当前模型没有贴图")
            return
        _, path, tex = self._visible[row]
        self.info.setToolTip(path)
        if tex is None:
            self.preview.setText("该贴图尚未载入")
            self.info.setText(_elide(path, 76))
            return
        pix = texture_pixmap(tex, max(1, min(1280, max(self.preview.width(), self.preview.height()))))
        if pix is None:
            self.preview.setText("无法解码该贴图")
        else:
            self.preview.setPixmap(pix.scaled(self.preview.size(), Qt.KeepAspectRatio, Qt.SmoothTransformation))
        self.info.setText(f"{_elide(tex.name, 54)} · {tex.width} × {tex.height} · "
                          f"{'sRGB' if tex.srgb else '线性'} · {tex.source_format}")

    def eventFilter(self, obj, event):
        from PySide6.QtCore import QEvent
        if obj is self.preview and event.type() == QEvent.Resize:
            self._show_texture(self.list.currentRow())
        return super().eventFilter(obj, event)


# export
# --------------------------------------------------------------------------- #
class ExportPage(QWidget):
    def __init__(self, window, parent=None) -> None:
        super().__init__(parent)
        self.setObjectName("exportPage")
        self.host_window = window
        root = QVBoxLayout(self)
        root.setContentsMargins(16, 14, 16, 12)
        root.setSpacing(10)
        header = QHBoxLayout()
        header.addWidget(TitleLabel("模型导出"))
        self.target_label = CaptionLabel("未加载模型")
        header.addSpacing(10)
        header.addWidget(self.target_label, 1)
        self.model_glb_button = PushButton("导出模型 GLB", self)
        self.model_glb_button.setEnabled(False)
        self.model_glb_button.clicked.connect(lambda: self._export_glb(skeleton_only=False))
        header.addWidget(self.model_glb_button)
        self.rig_button = PushButton("仅导出骨骼 GLB", self)
        self.rig_button.setToolTip("保存原始骨骼层级和绑定姿势。也可按住 Shift 长按模型并拖出")
        self.rig_button.setEnabled(False)
        self.rig_button.clicked.connect(lambda: self._export_glb(skeleton_only=True))
        header.addWidget(self.rig_button)
        root.addLayout(header)

        options = CardWidget(self)
        grid = QVBoxLayout(options)
        grid.setContentsMargins(14, 12, 14, 12)
        grid.setSpacing(8)

        row1 = QHBoxLayout()
        row1.addWidget(BodyLabel("LOD"))
        self.lod_combo = ComboBox(options)
        self.lod_combo.addItem("全部 LOD", userData=-1)
        row1.addWidget(self.lod_combo)
        row1.addSpacing(18)
        row1.addWidget(BodyLabel("缩放"))
        self.scale_spin = W.DoubleSpinBox(options)
        self.scale_spin.setDecimals(3)
        self.scale_spin.setRange(0.001, 1000.0)
        self.scale_spin.setValue(1.0)
        self.scale_spin.setSingleStep(0.1)
        row1.addWidget(self.scale_spin)
        row1.addSpacing(18)
        row1.addWidget(BodyLabel("坐标轴"))
        self.axis_combo = ComboBox(options)
        self.axis_combo.addItem("GL（Y 上）", userData="gl")
        self.axis_combo.addItem("UE（Z 上 / cm）", userData="ue")
        row1.addWidget(self.axis_combo)
        row1.addStretch(1)
        grid.addLayout(row1)

        row2 = QHBoxLayout()
        self.mtl_switch = SwitchButton(options)
        self.mtl_switch.setChecked(True)
        row2.addWidget(BodyLabel("导出 .mtl 与贴图"))
        row2.addWidget(self.mtl_switch)
        row2.addSpacing(18)
        self.flip_switch = SwitchButton(options)
        self.flip_switch.setChecked(True)
        row2.addWidget(BodyLabel("翻转 UV 的 V 轴"))
        row2.addWidget(self.flip_switch)
        row2.addSpacing(18)
        self.merge_switch = SwitchButton(options)
        row2.addWidget(BodyLabel("合并 section 到单个对象"))
        row2.addWidget(self.merge_switch)
        row2.addStretch(1)
        grid.addLayout(row2)

        buttons = QHBoxLayout()
        self.export_button = PrimaryPushButton(qicon("save"), "选择目录并导出", options)
        self.quick_button = PushButton(qicon("download"), "导出到 exports/", options)
        self.uemodel_button = PushButton(qicon("save"), "先导出 .uemodel（几何）", options)
        self.uemodel_button.setToolTip(
            "两段式导出的第一段：只写几何（顶点/法线/UV/切线/索引），不解析贴图。\n"
            "第二段用「.uemodel 上材质」把材质和贴图补回去再导 OBJ。")
        self.export_button.clicked.connect(lambda: self._export(choose=True))
        self.quick_button.clicked.connect(lambda: self._export(choose=False))
        self.uemodel_button.clicked.connect(lambda: self._export_uemodel(choose=True))
        self.fmodel_button = PushButton(qicon("folder"), "按 FModel 目录导出（模型+材质+贴图）", options)
        self.fmodel_button.setToolTip(
            "照 FModel 的口径落盘：模型目录下放 .uemodel/.json/.obj，贴图放进同一模型的\n"
            "Textures/（按包路径还原）。材质里引用的贴图写成相对路径，换机器也能直接用。")
        self.fmodel_button.clicked.connect(lambda: self._export_fmodel(choose=True))
        buttons.addWidget(self.export_button)
        buttons.addWidget(self.quick_button)
        buttons.addWidget(self.uemodel_button)
        buttons.addWidget(self.fmodel_button)
        buttons.addStretch(1)
        grid.addLayout(buttons)
        root.addWidget(options)

        log_editor = W.CodeEdit(self, language='plain')
        log_editor.setReadOnly(True)
        log_editor.setMinimumHeight(220)
        self.log = log_editor.text_edit
        self.log.setLineWrapMode(QPlainTextEdit.WidgetWidth)
        root.addWidget(log_editor, 1)

    def set_bundle(self, bundle, vpath: str = "") -> None:
        self.lod_combo.blockSignals(True)
        self.lod_combo.clear()
        self.lod_combo.addItem("全部 LOD", userData=-1)
        lods = list(getattr(getattr(bundle, "mesh", None), "lods", []) or []) if bundle else []
        for index, lod in enumerate(lods):
            self.lod_combo.addItem(
                f"LOD {index} · {lod.triangle_count:,} tris", userData=index)
        self.lod_combo.blockSignals(False)
        self.target_label.setText(_elide(vpath or "未加载模型", 80))
        self.model_glb_button.setEnabled(bool(lods))
        from exporters.static_glb import has_bone_hierarchy
        self.rig_button.setEnabled(has_bone_hierarchy(getattr(bundle, "mesh", None)))

    def _export_glb(self, *, skeleton_only):
        from app.fluent_api import QFileDialog
        folder = QFileDialog.getExistingDirectory(self, "选择 GLB 导出目录")
        if folder:
            info = self.host_window.export_glb(directory=folder, skeleton_only=skeleton_only)
            if info:
                self._append(f"GLB · {info['bones']} 根骨骼 · {info['path']}")

    def _export_uemodel(self, *, choose: bool) -> None:
        """第一段导出：几何存成 .uemodel，材质只留引用。"""
        bundle = self.host_window.bundle
        if bundle is None:
            self._append("还没有加载模型。")
            return
        target = None
        if choose:
            from app.fluent_api import QFileDialog

            name = getattr(getattr(bundle, "mesh", None), "name", "model") or "model"
            target, _ = QFileDialog.getSaveFileName(
                self, "保存 .uemodel", os.path.join(os.path.abspath("exports"), name + ".uemodel"),
                "UE 模型 (*.uemodel)")
            if not target:
                return
        else:
            target = os.path.join(os.path.abspath("exports"),
                                  getattr(bundle.mesh, "name", "model") + ".uemodel")
        lod_data = self.lod_combo.currentData()
        lod = 0 if lod_data in (None, -1) else int(lod_data)
        try:
            # 严格按 h4lfheart/UEFormat 的二进制规范写（UEFORMAT / UEMODEL）
            from core import ueformat as _uef
            from core.types import Mesh as _Mesh

            mesh = _Mesh(name=getattr(bundle.mesh, "name", "model"),
                         pak_path=getattr(bundle.mesh, "pak_path", ""),
                         lods=[bundle.mesh.lods[lod]], source_format="UEFORMAT")
            paths = {i: (m.pak_path or "") for i, m in enumerate(bundle.materials or [])}
            with busy(self, "正在写出 UE 模型…"):
                info = _uef.write_uemodel(
                    mesh, target,
                    object_name=getattr(bundle.mesh, "name", "model"),
                    object_path=getattr(bundle.mesh, "pak_path", ""),
                    material_paths=paths)
            info["materials"] = len(bundle.materials or [])
            info["verts"], info["tris"], info["lods"] = info["vertices"], info["triangles"], 1
        except Exception as exc:                            # noqa: BLE001
            self._append(f".uemodel 导出失败：{type(exc).__name__}: {exc}")
            return
        self._append(f"已写 {info['path']} · {info['verts']:,} v / {info['tris']:,} f · "
                     f"{info['lods']} LOD · {info['materials']} 材质引用 · "
                     f"{info['bytes'] / 1024:.0f} KB")
        self._append("下一段：导出页的 OBJ 导出会自动用当前材质上材质；"
                     "命令行可用 python -m exporters.uemodel <file>.uemodel --materialize exports/")

    def _export_fmodel(self, *, choose: bool) -> None:
        """按 FModel 的目录结构导出：模型目录里放 .uemodel/.json/.obj，贴图进 Textures/。"""
        bundle = self.host_window.bundle
        if bundle is None:
            self._append("还没有加载模型，先在「模型库」里选一个资产。")
            return
        vpath = getattr(self.host_window, "current_vpath", "") or ""
        if not vpath:
            vpath = getattr(getattr(bundle, "mesh", None), "pak_path", "") or ""
        directory = None
        if choose:
            from app.fluent_api import QFileDialog

            directory = QFileDialog.getExistingDirectory(
                self, "选择导出根目录", os.path.abspath("exports"))
            if not directory:
                return
        else:
            directory = os.path.abspath("exports")
        try:
            from exporters import fmodel_layout

            with busy(self, "正在导出模型、材质和贴图目录…"):
                info = fmodel_layout.export_tree(bundle, directory, vpath)
        except Exception as exc:                            # noqa: BLE001
            self._append(f"FModel 目录导出失败：{type(exc).__name__}: {exc}")
            return
        self._append(f"已按 FModel 结构写 {info['files']} 个文件 → {info['folder']}")
        self._append(f"  模型 .uemodel + 材质 .json + OBJ/MTL · {info['triangles']:,} tris · "
                     f"{info['materials']} 材质 · {info['textures']} 张贴图（同目录 Textures/）")

    def _export(self, *, choose: bool) -> None:
        bundle = self.host_window.bundle
        if bundle is None:
            self._append("还没有加载模型，先在「模型库」里选一个资产。")
            return
        lod_data = self.lod_combo.currentData()
        lod = None if lod_data in (None, -1) else int(lod_data)
        directory = None
        if choose:
            from app.fluent_api import QFileDialog
            directory = QFileDialog.getExistingDirectory(self, "选择 OBJ 输出目录",
                                                         os.path.abspath("exports"))
            if not directory:
                return
        t0 = time.time()
        try:
            info = self.host_window.export_obj(
                lod=lod,
                directory=directory,
                scale=float(self.scale_spin.value()),
                mtl=bool(self.mtl_switch.isChecked()),
                flip_uv=bool(self.flip_switch.isChecked()),
                axis=str(self.axis_combo.currentData()),
                merge_sections=bool(self.merge_switch.isChecked()),
            )
        except Exception as exc:                            # noqa: BLE001
            self._append(f"导出失败：{type(exc).__name__}: {exc}")
            return
        elapsed = time.time() - t0
        items = info if isinstance(info, list) else [info]
        for item in items:
            self._append(
                f"OK {os.path.basename(item.get('obj', '?'))}  v={item.get('v')} "
                f"vt={item.get('vt')} vn={item.get('vn')} f={item.get('f')} "
                f"材质={item.get('materials')} 贴图={item.get('textures')} "
                f"· {human_bytes(item.get('bytes', 0))}")
        self._append(f"完成 {len(items)} 个文件，用时 {elapsed:.2f}s → "
                     f"{os.path.dirname(items[0].get('obj', ''))}")

    def _append(self, text: str) -> None:
        stamp = time.strftime("%H:%M:%S")
        self.log.appendPlainText(f"[{stamp}] {text}")


# --------------------------------------------------------------------------- #
# settings
# --------------------------------------------------------------------------- #
class SettingsPage(QWidget):
    def _change_keyfile(self):
        from app.keyfile_dialog import KeyfileDialog
        from core import loader
        if KeyfileDialog(self, startup=False, previous=loader.saved_keyfile()).exec():
            self.key_path.setText(loader.saved_keyfile() + "（重启后生效）")

    def __init__(self, window, parent=None) -> None:
        super().__init__(parent)
        self.setObjectName("settingsPage")
        self.host_window = window
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        scroll = ScrollArea(self)
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        body = QWidget()
        body.setObjectName("settingsBody")
        scroll.setWidget(body)
        self.sections = QStackedWidget(self)
        outer.addWidget(self.sections)
        self.sections.addWidget(scroll)
        self.about_page = AboutPage()
        self.sections.addWidget(self.about_page)
        self.about_page.back.connect(lambda: self.sections.setCurrentWidget(scroll))
        root = QVBoxLayout(body)
        root.setContentsMargins(16, 14, 16, 16)
        root.setSpacing(12)
        heading = QHBoxLayout()
        heading.addWidget(TitleLabel("设置"), 1)
        self.about_button = PushButton(qicon("info"), "关于", body)
        self.about_button.clicked.connect(lambda: self.sections.setCurrentWidget(self.about_page))
        heading.addWidget(self.about_button)
        root.addLayout(heading)

        # 版本 / 数据目录 / 索引路径：别人报问题时让他把这张卡片读给你
        info_card = CardWidget(body)
        info_layout = QVBoxLayout(info_card)
        info_layout.setContentsMargins(14, 12, 14, 12)
        info_layout.setSpacing(6)
        info_layout.addWidget(StrongBodyLabel("版本与数据"))
        detail = QLabel("", info_card)
        detail.setWordWrap(True)
        detail.setTextInteractionFlags(Qt.TextSelectableByMouse)
        try:
            from core import indexdb
            from core import loader as _ld
            from core.version import stamp
            if indexdb.is_ready():
                idx = f"SQLite（{indexdb.count()} 条）\n{indexdb.db_path()}"
            else:
                idx = "还没建好（点下面「重建索引」，或等它自动扫描 pak）"
            detail.setText(f"版本：{stamp()}\n数据目录：{_ld.WORK}\n索引：{idx}")
        except Exception as exc:                             # noqa: BLE001
            detail.setText(f"读不到版本信息：{exc}")
        info_layout.addWidget(detail)
        from core import loader
        key_row = QHBoxLayout()
        self.key_path = CaptionLabel(loader.saved_keyfile() or "未选择 AESKey 文件")
        self.key_path.setWordWrap(True)
        key_row.addWidget(self.key_path, 1)
        key_button = PushButton("更换 AESKey 文件", info_card)
        key_button.clicked.connect(self._change_keyfile)
        key_row.addWidget(key_button)
        info_layout.addLayout(key_row)
        root.addWidget(info_card)
        self._info_detail = detail          # 重建索引后要让这张卡片自己更新

        from core import gpu
        self.gpu_card = CardWidget(body)
        gpu_layout = QVBoxLayout(self.gpu_card)
        gpu_layout.setContentsMargins(14, 12, 14, 12)
        gpu_layout.addWidget(StrongBodyLabel('显卡与动画预览'))
        self.gpu_current = BodyLabel('当前渲染设备：等待预览初始化')
        self.gpu_current.setWordWrap(True)
        gpu_layout.addWidget(self.gpu_current)
        devices = gpu.adapters()
        detected = CaptionLabel('系统识别：'+' / '.join(dict.fromkeys(d['name'] for d in devices)) if devices else '无法枚举显卡，可打开 Windows 图形设置进行选择。')
        detected.setWordWrap(True)
        gpu_layout.addWidget(detected)
        row = QHBoxLayout()
        row.addWidget(BodyLabel('显卡偏好'))
        self.gpu_picker = ComboBox(self.gpu_card)
        for label, value in gpu.choices(devices):
            self.gpu_picker.addItem(label, value)
        self.gpu_picker.setCurrentIndex(max(0, self.gpu_picker.findData(gpu.preference())))
        row.addWidget(self.gpu_picker, 1)
        self.gpu_apply = PrimaryPushButton('保存显卡选择', self.gpu_card)
        self.gpu_apply.clicked.connect(self._save_gpu)
        self.gpu_apply.setEnabled(sys.platform == 'win32' and bool(getattr(sys, 'frozen', False)))
        row.addWidget(self.gpu_apply)
        gpu_layout.addLayout(row)
        note = CaptionLabel('保存后重启软件生效。该设置是显卡偏好，实际使用的设备以预览上方的 GPU 名称为准；多张独显可在 Windows 图形设置中进一步指定。')
        note.setWordWrap(True)
        gpu_layout.addWidget(note)
        self.gpu_status = CaptionLabel('' if getattr(sys, 'frozen', False) else '源码运行共用 Python 进程；请在打包版中保存显卡选择。')
        self.gpu_status.setWordWrap(True)
        gpu_layout.addWidget(self.gpu_status)
        row = QHBoxLayout()
        gpu_windows = PushButton('打开 Windows 图形设置', self.gpu_card)
        gpu_windows.clicked.connect(self._windows_gpu_settings)
        row.addWidget(gpu_windows)
        self.gpu_restart = PushButton('重启软件', self.gpu_card)
        self.gpu_restart.setEnabled(bool(getattr(sys, 'frozen', False)))
        self.gpu_restart.clicked.connect(self._restart_gpu)
        row.addWidget(self.gpu_restart)
        row.addStretch(1)
        gpu_layout.addLayout(row)
        root.addWidget(self.gpu_card)

        # appearance
        theme_card = CardWidget(body)
        theme_layout = QVBoxLayout(theme_card)
        theme_layout.setContentsMargins(14, 12, 14, 12)
        theme_layout.setSpacing(6)
        theme_layout.addWidget(StrongBodyLabel("外观"))
        theme_row = QHBoxLayout()
        theme_row.addWidget(BodyLabel("深色主题（Fluent 亚克力）"), 1)
        self.theme_switch = SwitchButton(theme_card)
        self.theme_switch.setChecked(isDarkTheme())
        self.theme_switch.checkedChanged.connect(self._set_theme)
        theme_row.addWidget(self.theme_switch)
        theme_layout.addLayout(theme_row)
        theme_layout.addWidget(BodyLabel("预览背景"))
        self.background_picker = BackgroundPicker(window.preview_background, theme_card)
        theme_layout.addWidget(self.background_picker)
        root.addWidget(theme_card)

        # materials
        mat_card = CardWidget(body)
        mat_layout = QVBoxLayout(mat_card)
        mat_layout.setContentsMargins(14, 12, 14, 12)
        mat_layout.setSpacing(6)
        mat_layout.addWidget(StrongBodyLabel("材质"))
        mat_row = QHBoxLayout()
        mat_row.addWidget(BodyLabel("贴图只在模型/材质自己的目录里找（FModel 语义）"), 1)
        self.strict_switch = SwitchButton(mat_card)
        from core import loader as _ldr

        self.strict_switch.setChecked(bool(getattr(_ldr, "STRICT_DIRS", True)))
        self.strict_switch.checkedChanged.connect(self._set_strict_dirs)
        mat_row.addWidget(self.strict_switch)
        mat_layout.addLayout(mat_row)
        mat_note = CaptionLabel(
            "开着的时候：模型目录 → `<模型>/Textures/`、GenTexDirHD 同名的镜像目录、"
            "皮肤目录（WeaponAppear/.../Texture）。都没有就不贴图（中性灰），"
            "不会拿别的部位的同名图顶上去。关掉它才会退回「全局按名字猜」，容易出现材质错位。")
        mat_note.setWordWrap(True)
        mat_layout.addWidget(mat_note)
        root.addWidget(mat_card)

        export_card = CardWidget(body)
        export_layout = QVBoxLayout(export_card)
        export_layout.setContentsMargins(14, 12, 14, 12)
        export_layout.addWidget(StrongBodyLabel("模型导出"))
        export_row = QHBoxLayout()
        export_row.addWidget(BodyLabel("拖出模型或导出 GLB 时保留骨骼"), 1)
        self.keep_glb_rig = SwitchButton(export_card)
        self.keep_glb_rig.setChecked(bool((_ldr._read_config() or {}).get("glb_keep_rig", True)))
        self.keep_glb_rig.checkedChanged.connect(self._set_glb_rig)
        export_row.addWidget(self.keep_glb_rig)
        export_layout.addLayout(export_row)
        root.addWidget(export_card)

        # cache
        cache_card = CardWidget(body)
        cache_layout = QVBoxLayout(cache_card)
        cache_layout.setContentsMargins(14, 12, 14, 12)
        cache_layout.setSpacing(6)
        cache_layout.addWidget(StrongBodyLabel("缓存"))
        self.cache_path = BodyLabel(str(getattr(window.cache, "root", "—")))
        self.cache_path.setWordWrap(True)
        cache_layout.addWidget(self.cache_path)
        self.cache_size = StrongBodyLabel("—")
        cache_layout.addWidget(self.cache_size)
        cache_note = CaptionLabel("缓存为会话缓存：退出程序（aboutToQuit / atexit）时整目录删除，"
                                  "启动时也会清掉超过 1 天的残留目录。")
        cache_note.setWordWrap(True)
        cache_layout.addWidget(cache_note)
        cache_buttons = QHBoxLayout()
        self.stats_button = PushButton("重新统计", cache_card)
        self.purge_button = PushButton(qicon("delete"), "立即清理缓存", cache_card)
        self.stats_button.clicked.connect(self.refresh_cache)
        self.purge_button.clicked.connect(self._purge)
        cache_buttons.addWidget(self.stats_button)
        cache_buttons.addWidget(self.purge_button)
        cache_buttons.addStretch(1)
        cache_layout.addLayout(cache_buttons)
        root.addWidget(cache_card)

        # 数据维护：别人最常见的两个问题就是「索引丢了」「设置乱了」，
        # 这里各给一个一键按钮，不用再去翻 %LOCALAPPDATA%
        maint_card = CardWidget(body)
        maint_layout = QVBoxLayout(maint_card)
        maint_layout.setContentsMargins(14, 12, 14, 12)
        maint_layout.setSpacing(6)
        maint_layout.addWidget(StrongBodyLabel("数据维护"))
        maint_note = CaptionLabel(
            "索引存在用户目录的 VertexViewer/index.db（SQLite 单文件），换机器/删掉了都不要紧。"
            "点「重建索引」会直接扫描游戏目录里的 .pak 重建它，大约 1 分钟，全程有进度。")
        maint_note.setWordWrap(True)
        maint_layout.addWidget(maint_note)
        self.maint_status = BodyLabel("")
        self.maint_status.setWordWrap(True)
        maint_layout.addWidget(self.maint_status)
        self.maint_bar = ProgressBar(maint_card)
        self.maint_bar.setRange(0, 1000)
        self.maint_bar.setValue(0)
        self.maint_bar.setVisible(False)
        maint_layout.addWidget(self.maint_bar)
        maint_buttons = QHBoxLayout()
        self.rebuild_button = PushButton(qicon("sync"), "重建索引", maint_card)
        self.reset_button = PushButton(qicon("delete"), "恢复出厂设置", maint_card)
        self.opendir_button = PushButton(qicon("folder"), "打开数据目录", maint_card)
        self.diag_button = PushButton(qicon("document"), "生成诊断报告", maint_card)
        self.wizard_button = PushButton(qicon("info"), "重看首次向导", maint_card)
        self.rebuild_button.clicked.connect(self._rebuild_index)
        self.reset_button.clicked.connect(self._factory_reset)
        self.opendir_button.clicked.connect(self._open_data_dir)
        self.diag_button.clicked.connect(self._diagnose)
        self.wizard_button.clicked.connect(self._replay_wizard)
        maint_buttons.addWidget(self.rebuild_button)
        maint_buttons.addWidget(self.reset_button)
        maint_buttons.addWidget(self.wizard_button)
        maint_buttons.addWidget(self.opendir_button)
        maint_buttons.addWidget(self.diag_button)
        maint_buttons.addStretch(1)
        maint_layout.addLayout(maint_buttons)
        names_row = QHBoxLayout()
        self.names_button = PushButton(qicon('sync'), '重新扫描游戏原名', maint_card)
        self.names_button.clicked.connect(self._rebuild_names)
        self.names_status = CaptionLabel('名称自动读取当前游戏中文文本，更新游戏后可重新扫描。')
        self.names_status.setWordWrap(True)
        names_row.addWidget(self.names_button)
        names_row.addWidget(self.names_status, 1)
        maint_layout.addLayout(names_row)
        root.addWidget(maint_card)

        # renderer / assets
        info_card = CardWidget(body)
        info_layout = QVBoxLayout(info_card)
        info_layout.setContentsMargins(14, 12, 14, 12)
        info_layout.setSpacing(6)
        info_layout.addWidget(StrongBodyLabel("渲染器与资产"))
        self.renderer_label = BodyLabel("—")
        self.renderer_label.setWordWrap(True)
        self.assets_label = BodyLabel("—")
        self.assets_label.setWordWrap(True)
        self.fluent_label = BodyLabel("—")
        self.fluent_label.setWordWrap(True)
        for widget in (self.renderer_label, self.assets_label, self.fluent_label):
            info_layout.addWidget(widget)
        root.addWidget(info_card)

        self.credits_button = PushButton(qicon("info"), "感谢名单", body)
        self.credits_button.clicked.connect(self._show_credits)
        root.addWidget(self.credits_button, 0, Qt.AlignLeft)
        root.addStretch(1)
        self.refresh()

    def _save_gpu(self):
        from core import gpu
        try:
            path = gpu.save_preference(self.gpu_picker.currentData())
            self.gpu_status.setText('已保存，请重启软件。当前程序：'+path)
        except (OSError, ValueError) as exc:
            self.gpu_status.setText('保存失败：'+str(exc))

    def _windows_gpu_settings(self):
        try:
            os.startfile('ms-settings:display-advancedgraphics')
        except OSError as exc:
            self.gpu_status.setText('无法打开 Windows 图形设置：'+str(exc))

    def _restart_gpu(self):
        import subprocess
        for name in ('character_page', 'inspection_page', 'gunsmith_page'):
            page = getattr(self.host_window, name, None)
            for attr in ('_worker', '_export_worker'):
                worker = getattr(page, attr, None)
                if worker is not None and worker.isRunning():
                    self.gpu_status.setText('正在加载或导出，请完成后再重启。')
                    return
        try:
            env = os.environ.copy()
            env['PYINSTALLER_RESET_ENVIRONMENT'] = '1'
            subprocess.Popen([sys.executable, *sys.argv[1:]], cwd=os.path.dirname(sys.executable),
                             env=env, creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
            self.host_window.close()
        except OSError:
            self.gpu_status.setText('未能自动重启，请手动关闭后重新打开软件。')

    def _refresh_gpu(self):
        rows = []
        for title, viewport in (('模型库', self.host_window.viewport),
                                ('角色预览', self.host_window.character_page.viewport)):
            info = getattr(viewport.inner, 'gl_info', {}) or {}
            renderer = info.get('renderer')
            error = getattr(viewport.inner, 'gl_error', None)
            rows.append(title+'：'+(renderer or ('OpenGL 初始化失败：'+error if error else
                                                '软件渲染' if not viewport.is_gl else '等待预览初始化')))
        self.gpu_current.setText('\n'.join(rows))

    def _show_credits(self) -> None:
        from app.credits import show_credits
        show_credits(self)

    def _set_glb_rig(self, on: bool) -> None:
        from core import loader
        try:
            cfg = loader._read_config() or {}
            cfg["glb_keep_rig"] = bool(on)
            loader._write_config(cfg)
        except OSError as exc:
            self.host_window.toast("设置保存失败", str(exc), ok=False)

    def _set_strict_dirs(self, on: bool) -> None:
        from core import loader as _loader

        _loader.set_strict_dirs(on)
        try:
            cfg = _loader._read_config()
            cfg["strict_dirs"] = bool(on)
            _loader._write_config(cfg)
        except Exception:                                   # noqa: BLE001
            pass
        self.host_window.status("贴图查找：%s" % ("只按目录（FModel 语义）" if on else "允许全局按名字猜"))

    def _set_theme(self, dark: bool) -> None:
        try:
            setTheme(Theme.DARK if dark else Theme.LIGHT)
            from app.studio_theme import apply_studio_theme
            apply_studio_theme(self.host_window)
            self.host_window.character_page.apply_studio_style()
        except Exception as exc:                            # noqa: BLE001
            self.host_window.status(f"主题切换失败：{exc}")

    def _purge(self) -> None:
        try:
            self.host_window.cache.purge()
        except Exception as exc:                            # noqa: BLE001
            self.host_window.status(f"清理失败：{exc}")
        self._refresh_info_detail()
        self.refresh_cache()
        self.host_window.status("缓存已清理")

    # ---- 数据维护 -------------------------------------------------------- #
    def _maintenance(self):
        from core import maintenance
        return maintenance

    def _open_data_dir(self) -> None:
        path = self._maintenance().open_data_dir()
        try:
            os.startfile(path)                                   # noqa: S606
        except Exception as exc:                                 # noqa: BLE001
            self.host_window.status(f"打开目录失败：{exc}（{path}）")

    def _replay_wizard(self) -> None:
        from app.profile_wizard import switch_game
        switch_game(self.window(), replay=True)

    def _diagnose(self) -> None:
        """生成诊断报告：写盘 + 弹窗预览 + 一键复制 / 打开所在目录。"""
        from core import diag
        try:
            path = diag.write_report()
        except Exception as exc:                                 # noqa: BLE001
            self.host_window.status(f"生成诊断报告失败：{exc}")
            return
        try:
            with open(path, "r", encoding="utf-8") as fh:
                text = fh.read()
        except OSError:
            text = ""
        self.host_window.status(f"诊断报告已生成：{path}")
        from app.diagnostic_report import DiagnosticReportBox
        box = DiagnosticReportBox(self)
        box.setWindowTitle("诊断报告")
        box.setText("报告已生成。一定一定把这个文件发送给开发者：3281644795\n"
                    "不然我只能帮你算一卦。\n\n" + path)
        box.setDetailedText(text)
        copy_btn = box.addButton("复制全文", QMessageBox.ActionRole)
        open_btn = box.addButton("打开所在目录", QMessageBox.ActionRole)
        box.addButton("关闭", QMessageBox.AcceptRole)
        box.exec()
        if box.clickedButton() is copy_btn:
            QApplication.clipboard().setText(text)
            self.host_window.status("诊断报告已复制到剪贴板")
        elif box.clickedButton() is open_btn:
            try:
                os.startfile(os.path.dirname(path))              # noqa: S606
            except Exception as exc:                             # noqa: BLE001
                self.host_window.status(f"打开目录失败：{exc}")
        box.deleteLater()

    def _set_busy(self, busy: bool, text: str = "") -> None:
        self.rebuild_button.setEnabled(not busy)
        self.reset_button.setEnabled(not busy)
        self.maint_bar.setVisible(busy)
        if busy:
            self.maint_bar.setValue(0)
        if text:
            self.maint_status.setText(text)

    def _rebuild_index(self) -> None:
        """后台线程重建索引，进度条读 loader.progress()（真进度，不是转圈）。"""
        import threading

        from core import loader as _ld

        if getattr(self, "_rebuilding", False):
            return
        self._rebuilding = True
        self._set_busy(True, "正在扫描游戏 pak…（约 40 秒，别关窗口）")
        notice = self.host_window.processing
        token = notice.begin("正在扫描游戏资源并重建索引…")

        def _work():
            try:
                from core import maintenance
                ok, text = maintenance.rebuild(write_json=True)
            except Exception as exc:
                ok, text = False, str(exc)
            self._rebuild_result = (ok, text)

        threading.Thread(target=_work, daemon=True, name="dfv-rebuild").start()

        from app.fluent_api import QTimer

        timer = QTimer(self)
        timer.setInterval(160)

        def _poll():
            info = _ld.progress() or {}
            total = int(info.get("total") or 0)
            done = int(info.get("done") or 0)
            if total > 0:
                self.maint_bar.setValue(int(1000 * done / total))
                self.maint_status.setText(
                    f"{info.get('stage') or '正在重建索引'} · {info.get('detail') or ''}")
                notice.update(token, self.maint_status.text(), done, total)
            if hasattr(self, "_rebuild_result"):
                timer.stop()
                notice.end(token)
                self._rebuilding = False
                ok, text = self._rebuild_result
                del self._rebuild_result
                self._set_busy(False, ("✅ " if ok else "❌ ") + text)
                if ok:
                    self.host_window.status("索引已重建，重启后从新索引秒开")
                    try:
                        self.host_window.browser.reload_index()
                    except Exception:                        # noqa: BLE001
                        pass
                else:
                    self.host_window.status("重建失败，详情见上方说明")

        timer.timeout.connect(_poll)
        timer.start()
        self._rebuild_timer = timer

    def _rebuild_names(self) -> None:
        import threading
        from PySide6.QtCore import QTimer
        from core import game_text, cnnames
        if getattr(self, '_names_scanning', False):
            return
        self._names_scanning = True
        self.names_button.setEnabled(False)
        state = {'message': '正在读取游戏中文原文…'}
        notice = self.host_window.processing
        token = notice.begin(state['message'])
        def work():
            try:
                result = game_text.scan(force=True, progress=lambda s: state.update(message=s))
                cnnames.load(force=True)
                state.update(done=True, count=len(result['map']))
            except Exception as exc:
                state.update(done=True, error=str(exc))
        threading.Thread(target=work, daemon=True, name='vertex-game-text').start()
        timer = QTimer(self)
        def poll():
            self.names_status.setText(state['message'])
            notice.update(token, state['message'])
            if state.get('done'):
                timer.stop()
                notice.end(token)
                self._names_scanning = False
                self.names_button.setEnabled(True)
                if state.get('error'):
                    self.names_status.setText('扫描失败：'+state['error'])
                else:
                    self.names_status.setText(f"已读取 {state['count']:,} 条游戏原文名称")
                    browser = self.host_window.browser
                    browser._build_meta()
                    browser._refresh_cards()
                    self.host_window.character_page._pick_animation()
        timer.timeout.connect(poll)
        timer.start(150)
        self._names_timer = timer

    def _factory_reset(self) -> None:
        from app.fluent_api import QMessageBox

        box = QMessageBox(self)
        box.setWindowTitle("恢复出厂设置")
        box.setText("会清空这些内容，然后需要重启软件：\n"
                    "· 会话缓存、导出的 .uemodel\n"
                    "· 自定义图标表与图标文件\n"
                    "· 游戏目录等配置项\n"
                    "· 启动日志\n"
                    "（已重建好的索引默认保留；勾上「连索引一起删」才会删）")
        box.setIcon(QMessageBox.Warning)
        keep = box.addButton("恢复出厂设置", QMessageBox.AcceptRole)
        box.addButton("取消", QMessageBox.RejectRole)
        box.setDefaultButton(box.buttons()[-1])
        box.exec()
        if box.clickedButton() is not keep:
            return
        ok, text = self._maintenance().factory_reset(keep_index=True)
        self.maint_status.setText(("✅ " if ok else "⚠️ ") + text + "\n\n请关闭软件后重新打开。")
        self.host_window.status("已恢复出厂设置，重启后生效")
        self.refresh_cache()

    def showEvent(self, event) -> None:                 # noqa: N802
        super().showEvent(event)
        self._refresh_info_detail()
        self._refresh_gpu()

    def _refresh_info_detail(self) -> None:
        """索引状态会变（重建完就从「还没建好」变成 SQLite），卡片要跟着刷新。"""
        detail = getattr(self, "_info_detail", None)
        if detail is None:
            return
        try:
            from core import indexdb
            from core import loader as _ld
            from core.version import stamp
            if indexdb.is_ready():
                idx = "SQLite（%d 条）\n%s" % (indexdb.count(), indexdb.db_path())
            else:
                idx = "还没建好（点下面「重建索引」，或等它自动扫描 pak）"
            detail.setText("版本：%s\n数据目录：%s\n索引：%s"
                           % (stamp(), _ld.WORK, idx))
        except Exception as exc:                             # noqa: BLE001
            detail.setText(f"读不到版本信息：{exc}")

    def refresh_cache(self) -> None:
        cache = self.host_window.cache
        try:
            stats = cache.stats() if hasattr(cache, "stats") else {}
            size = cache.size_bytes()
        except Exception:                                   # noqa: BLE001
            stats, size = {}, 0
        files = stats.get("files") if isinstance(stats, dict) else None
        self.cache_size.setText(f"当前占用 {human_bytes(size)}"
                                + (f" · {files} 个文件" if files else ""))
        self.cache_path.setText(str(getattr(cache, "root", "—")))

    def refresh(self) -> None:
        self._refresh_gpu()
        vp = self.host_window.viewport
        self.renderer_label.setText(
            f"渲染后端：{vp.backend} · {vp.backend_detail}")
        browser = self.host_window.browser
        self.assets_label.setText(
            f"资产索引：{browser.count} 个模型"
            + (f" · 索引错误 {browser._error}" if getattr(browser, "_error", "") else ""))
        try:
            from app import fluent_api
            info = fluent_api.describe()
            level = info.get("level")
            kind = "首选" if level == 1 else "降级"
            self.fluent_label.setText(
                f"Fluent 组件：{info.get('level_name')}（{kind}）· {info.get('source')}")
        except Exception:                                   # noqa: BLE001
            self.fluent_label.setText("Fluent 组件：—")
        self.refresh_cache()
