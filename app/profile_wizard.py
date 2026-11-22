"""Select or create a game profile before starting its workspace."""
from __future__ import annotations

from dataclasses import replace
import json
import os
from pathlib import Path
import subprocess
import sys

from fluentpy import widgets as W
from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (QFileDialog, QFormLayout, QHBoxLayout,
                               QLabel, QLineEdit, QListWidget, QListWidgetItem, QStackedWidget,
                               QScrollArea, QWidget)

from core.game_locations import _paks_under
from core import game_profiles as games


class ProfileEditor(QStackedWidget):
    warning = Signal(str)
    activated = Signal()

    def __init__(self, parent=None, current=""):
        super().__init__(parent)
        self.template = None
        self._choice = None
        self.list = QListWidget()
        self.list.setStyleSheet("""
            QListWidget { background: rgba(13, 32, 53, 165); color: #eaf4ff; border: 0; border-radius: 6px; padding: 4px; }
            QListWidget::item { padding: 10px 12px; border-radius: 4px; }
            QListWidget::item:selected { background: palette(highlight); color: palette(highlighted-text); }
        """)
        self.list.setSpacing(3)
        self.addWidget(self.list)
        saved = games.profiles()
        known = {os.path.normcase(os.path.normpath(p.root)) for p in saved if p.root}
        for profile in saved:
            self.add_choice(profile, "示例档案 · 专用模型库" if profile.kind == "native" else "已保存")
            if profile.id == current:
                self.list.setCurrentRow(self.list.count() - 1)
        for profile in games.discover_installs():
            if os.path.normcase(os.path.normpath(profile.root)) not in known:
                self.add_choice(profile, "本机已安装")
        self.add_choice(None, "手动选择安装目录或模型文件夹")
        if self.list.currentRow() < 0:
            self.list.setCurrentRow(0)
        self.list.itemDoubleClicked.connect(lambda _: self.activated.emit())
        form_page = QWidget()
        self.form = QFormLayout(form_page)
        self.name = W.LineEdit()
        self.root = W.LineEdit()
        self.root.setPlaceholderText("游戏安装目录或本地模型文件夹")
        self.kind = W.ComboBox()
        self.kind.addItem("Unreal 游戏资源包", "unreal")
        self.kind.addItem("本地模型文件夹", "files")
        self.engine = W.ComboBox()
        self.engine.addItem("请选择引擎版本", "")
        for major, versions in ((4, range(28)), (5, range(8))):
            for minor in versions:
                self.engine.addItem(f"Unreal Engine {major}.{minor}", f"GAME_UE{major}_{minor}")
        self.key = W.LineEdit()
        self.key.setEchoMode(QLineEdit.Password)
        self.mapping = W.LineEdit()
        self.mapping.setPlaceholderText("可选 · 游戏版本对应的 .usmap")
        self.form.addRow("档案名称", self.name)
        self.form.addRow("目录", self.browse_row(self.root, self.pick_root))
        self.form.addRow("资源类型", self.kind)
        self.form.addRow("引擎版本", self.engine)
        self.form.addRow("AESKey", self.browse_row(self.key, self.pick_key))
        self.form.addRow("属性映射", self.browse_row(self.mapping, self.pick_mapping))
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QScrollArea.NoFrame)
        scroll.setWidget(form_page)
        scroll.setStyleSheet("QScrollArea { background: transparent; border: none; }")
        scroll.viewport().setAutoFillBackground(False)
        form_page.setAutoFillBackground(False)
        self.addWidget(scroll)
        self.kind.currentIndexChanged.connect(self.fields)
        self.root.editingFinished.connect(self.guess)

    def add_choice(self, profile, group):
        label = profile.name if profile else "＋  添加其他游戏"
        item = QListWidgetItem(f"{label}     ·     {group}")
        item.setData(Qt.UserRole, profile)
        if profile and profile.root:
            item.setToolTip(profile.root)
        self.list.addItem(item)

    def browse_row(self, field, callback):
        widget = QWidget()
        layout = QHBoxLayout(widget)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(field, 1)
        button = W.Button("手动选择…" if field is self.root else "浏览…")
        button.clicked.connect(callback)
        layout.addWidget(button)
        return widget

    def pick_root(self):
        path = QFileDialog.getExistingDirectory(self, "选择目录", self.root.text())
        if path:
            self.root.setText(path)
            self.guess()

    def guess(self):
        path = self.root.text().strip()
        if not path or self.template.kind == "native" or path == self.template.root:
            return
        if not self.name.text().strip():
            self.name.setText(Path(path).name)
        self.kind.setCurrentIndex(0 if games.archive_dir(path) else 1)
        detected = games.detect_engine(path)
        if detected:
            self.engine.setCurrentIndex(max(0, self.engine.findData(detected)))

    def pick_mapping(self):
        path, _ = QFileDialog.getOpenFileName(self, "选择属性映射", self.mapping.text(), "Unreal 属性映射 (*.usmap)")
        if path:
            self.mapping.setText(path)

    def pick_key(self):
        path, _ = QFileDialog.getOpenFileName(self, "选择密钥文件", "", "密钥文件 (*.txt *.json)")
        if not path:
            return
        try:
            value = Path(path).read_text(encoding="utf-8-sig").strip()
            if path.lower().endswith(".json"):
                data = json.loads(value)
                value = data.get("MainKey", "") if isinstance(data, dict) else data
            if not isinstance(value, str) or not games.seal_key(value):
                raise ValueError("文件中没有有效的主密钥。")
        except (ValueError, OSError):
            self.warning.emit("请选择包含单个 AESKey 的文本文件，或含 MainKey 的 JSON 文件。")
            return
        self.key.setText(value)
        self.warning.emit("")

    def fields(self):
        native = self.template.kind == "native"
        unreal = not native and self.kind.currentData() == "unreal"
        self.name.setReadOnly(native)
        self.form.setRowVisible(2, not native)
        for row in (3, 4, 5):
            self.form.setRowVisible(row, unreal)

    def read_fields(self):
        t = self.template
        root = self.root.text().strip().strip('"')
        name = self.name.text().strip()
        if not name:
            raise ValueError("请填写档案名称。")
        if (root and not Path(root).is_dir()) or (not root and t.kind != "native"):
            raise ValueError("请选择存在的目录。")
        root = str(Path(root).resolve()) if root else ""
        if t.kind == "native":
            if root and not _paks_under(root):
                raise ValueError("请选择三角洲行动的安装目录。其他游戏请使用「添加其他游戏」。")
            return replace(t, root=root)
        kind = self.kind.currentData()
        engine = self.engine.currentData() if kind == "unreal" else ""
        mapping = self.mapping.text().strip() if kind == "unreal" else ""
        if kind == "unreal" and (not games.archive_dir(root) or not engine):
            raise ValueError("请选择含 .pak 或 .utoc 的游戏目录，并指定引擎版本。")
        if mapping and (not Path(mapping).is_file() or Path(mapping).suffix.lower() != ".usmap"):
            raise ValueError("请选择可读取的 .usmap 文件。")
        matching = next((p for p in games.profiles() if p.kind == kind and p.root and
                         Path(p.root) == Path(root)), None)
        target = matching or t
        secret = b""
        if kind == "unreal":
            if self.key.text().strip():
                secret = games.seal_key(self.key.text())
            elif Path(root) == Path(target.root):
                secret = target.secret
        return replace(target, root=root, name=name, kind=kind, engine=engine, mapping=mapping, secret=secret)

    def configure(self):
        chosen = next(iter(self.list.selectedItems()), self.list.currentItem())
        if chosen is not self._choice:
            self._choice = chosen
            t = self.template = chosen.data(Qt.UserRole) or games.new_profile()
            self.name.setText(t.name)
            self.root.setText(t.root)
            self.kind.setCurrentIndex(max(0, self.kind.findData(t.kind)))
            self.engine.setCurrentIndex(max(0, self.engine.findData(t.engine)))
            self.mapping.setText(t.mapping)
            self.key.clear()
            self.key.setPlaceholderText("已安全保存，输入可替换" if t.secret else "仅加密资源包需要")
            self.fields()
        self.setCurrentIndex(1)

    def summary(self, profile):
        lines = [profile.name, profile.root or "自动查找三角洲行动的安装目录"]
        if profile.kind == "native":
            lines += ["示例档案 · 角色与动作、改枪、物品检视", "首次使用时可选择自己的 AESKey 文件。"]
        elif profile.kind == "unreal":
            lines += [self.engine.currentText(), "AESKey 已配置" if profile.secret else "未设置 AESKey"]
            from core.game_library import mapping_for
            mapping = mapping_for(profile)
            if mapping:
                lines.append("属性映射 · " + mapping.name)
        return "\n".join(lines)


def switch_game(window, *, replay=False):
    from app.wizard import choose_profile
    profile = choose_profile(window, current=games.active_id(), welcome=replay)
    if profile is None:
        return
    try:
        games.remember(profile)
        args = [sys.executable]
        if not getattr(sys, "frozen", False):
            args.append(str(Path(__file__).resolve().parents[1] / "__main__.py"))
        args.extend(("--game-profile", profile.id))
        if profile.kind == "native" and profile.root:
            args.extend(("--profile-root", profile.root))
        env = dict(os.environ, PYINSTALLER_RESET_ENVIRONMENT="1")
        env.pop("VERTEXVIEWER_GAME", None)
        subprocess.Popen(args, env=env, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except (OSError, ValueError) as exc:
        from PySide6.QtWidgets import QMessageBox
        QMessageBox.warning(window, "无法切换游戏", str(exc))
        return
    window.close()
