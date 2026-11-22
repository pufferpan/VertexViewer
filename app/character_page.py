"""Independent character studio, using real game animations and skinned GLB."""
import os
import threading

from fluentpy import widgets as W
from pathlib import Path
from PySide6.QtCore import QTemporaryDir, QThread, Qt, QUrl, Signal
from PySide6.QtMultimedia import QAudioOutput, QMediaDevices, QMediaPlayer
from PySide6.QtWidgets import QComboBox, QFrame, QHBoxLayout, QLabel, QSlider, QVBoxLayout, QWidget

from app.asset_picker import asset_picker
from app.inspection_page import InspectionPage
from core import cnnames
from core.characters import (assemble, character_actions, character_models,
                             is_character, retarget_clip)
from core.inspection import decode_animation


class _CharacterWorker(QThread):
    ready = Signal(object, str)
    progress = Signal(str)

    def __init__(self, path, model, bundle, parent=None):
        super().__init__(parent)
        self.path, self.model, self.bundle = path, model, bundle
        self.cancel = threading.Event()

    def run(self):
        try:
            if self.model:
                self.progress.emit('正在拼装角色身体、面部和材质…')
                bundle = assemble(self.path, cancel=self.cancel)
                self.progress.emit('正在读取游戏内角色动作…')
                rows = character_actions()
                result = dict(bundle=bundle, path=self.path, rows=rows)
            else:
                clips = decode_animation(self.path, self.cancel)
                accepted, errors = [], []
                for clip in clips:
                    try:
                        accepted.append(retarget_clip(self.bundle.mesh, clip))
                    except ValueError as exc:
                        errors.append(str(exc))
                if not accepted:
                    raise ValueError(errors[0] if errors else '该资源没有可播放的角色动作。')
                from core.action_props import load_action_props
                try:
                    props, prop_notes = load_action_props(self.path, self.bundle.mesh.pak_path, self.cancel)
                except InterruptedError:
                    raise
                except Exception as exc:
                    props, prop_notes = [], ['道具配置读取失败：'+str(exc)]
                from core.action_audio import load_action_audio, notify_entries
                from core.action_effects import load_action_effects
                self.progress.emit('正在读取音效和粒子…')
                entries = []
                for source in dict.fromkeys([self.path, *(item['animation'] for item in props)]):
                    if not source:
                        continue
                    try:
                        entries.extend(notify_entries(source))
                    except (OSError, ValueError, KeyError, RuntimeError) as exc:
                        prop_notes.append('动作事件读取失败：'+str(exc))
                audio, audio_count, audio_notes = load_action_audio(entries, accepted[0].duration, self.cancel)
                effects, effect_notes = load_action_effects(self.path, entries, accepted[0].duration)
                result = dict(bundle=None, path=self.bundle.mesh.pak_path, clips=accepted,
                              animation=self.path, hands_checked=True, props=props,
                              audio=audio, audio_count=audio_count, effects=effects,
                              prop_notes=prop_notes+audio_notes+effect_notes)
            if not self.cancel.is_set():
                self.ready.emit(result, '')
        except Exception as exc:
            if not self.cancel.is_set():
                self.ready.emit(None, str(exc))


class CharacterPage(InspectionPage):
    def __init__(self, window=None, parent=None):
        super().__init__(window, parent)
        self.setObjectName('characterPage')
        self.setProperty('studio', True)
        self._sound = QMediaPlayer(self)
        self._audio_output = QAudioOutput(self)
        self._media_devices = QMediaDevices(self)
        self._audio_output.setVolume(1.0)
        self._sound.setAudioOutput(self._audio_output)
        self._sound.mediaStatusChanged.connect(self._sound_status)
        self._sound.errorOccurred.connect(self._sound_error)
        self._sound_dir = QTemporaryDir()
        self._sound_file = None
        self._sound_sequence = 0
        self._advancing = False
        self._sound_failure = ''
        from core import loader
        self._preferred_output = loader._read_config().get('action_audio_device', '')
        self._sound_data = None
        self._all_rows = []
        self._build_studio()

    def _build_studio(self):
        root = self.layout()
        split = root.itemAt(3).widget()
        while root.count():
            root.takeAt(0)
        root.setContentsMargins(22, 14, 22, 14)
        root.setSpacing(12)
        header = QHBoxLayout()
        self.title = QLabel('角色与动作', self)
        title_font = self.title.font()
        title_font.setPointSize(19)
        title_font.setBold(True)
        self.title.setFont(title_font)
        header.addWidget(self.title)
        header.addSpacing(12)
        header.addWidget(self.model_label, 1)
        self.model_button.setText('选择角色')
        self.model_label.clear()
        self.options_button = W.Button('预览设置', self)
        self.export_button.setText('导出 GLB')
        for button in (self.cancel_button, self.model_button, self.options_button, self.export_button):
            header.addWidget(button)
        root.addLayout(header)

        self.search.setPlaceholderText('搜索动作，如庆生')
        self.table.setColumnHidden(1, True)
        self.table.horizontalHeader().hide()
        self.table.verticalHeader().hide()
        self.table.setShowGrid(False)
        self.table.setAlternatingRowColors(False)
        self.table.verticalHeader().setDefaultSectionSize(33)
        self.view_mode.setCurrentIndex(1)
        self.view_mode.hide()
        self.show_hands.setChecked(False)
        self.show_hands.hide()
        self.load_button.hide()
        self.export_button.setToolTip('导出角色、道具和骨骼动画。音效和粒子用于预览。')
        self.action_group = W.ComboBox(self)
        self.action_group.addItems(['全部动作', '通用动作', '角色专属'])
        self.actions_panel.layout().insertWidget(1, self.action_group)
        self.action_group.currentIndexChanged.connect(self._filter)
        split.setHandleWidth(8)
        split.setChildrenCollapsible(False)
        split.setStretchFactor(0, 0)
        split.setStretchFactor(1, 1)
        self.actions_panel.setMinimumWidth(188)
        split.setSizes([226, 980])
        root.addWidget(split, 1)

        controls = QHBoxLayout()
        self.reset_button.setText('重播')
        self.reset_button.setToolTip('回到动作开头')
        self.speed.setFixedWidth(76)
        self.play_sound = W.CheckBox('音效', self)
        for widget in (self.play_button, self.reset_button, self.timeline, self.time_label, self.speed, self.play_sound):
            controls.addWidget(widget, 1 if widget is self.timeline else 0)
        root.addLayout(controls)
        self.options = QFrame(self)
        self.options.setObjectName('studioOptions')
        options = QVBoxLayout(self.options)
        switches = QHBoxLayout()
        self.show_props = W.CheckBox('道具', self)
        self.show_effects = W.CheckBox('粒子', self)
        for widget in (self.show_props, self.show_effects, self.play_sound):
            widget.setChecked(True)
        for widget in (self.show_props, self.show_effects, self.loop, self.segment):
            switches.addWidget(widget)
        switches.addStretch()
        options.addLayout(switches)
        audio_row = QHBoxLayout()
        audio_row.addWidget(QLabel('声音输出'))
        self.output_selector = QComboBox(self)
        audio_row.addWidget(self.output_selector, 1)
        audio_row.addWidget(QLabel('音量'))
        self.volume = QSlider(Qt.Horizontal, self)
        self.volume.setRange(0, 100)
        self.volume.setValue(100)
        self.volume.setMaximumWidth(150)
        self.volume.valueChanged.connect(lambda value: self._audio_output.setVolume(value / 100))
        audio_row.addWidget(self.volume)
        options.addLayout(audio_row)
        self.audio_notice = QLabel(self)
        self.audio_notice.setWordWrap(True)
        self.output_selector.currentIndexChanged.connect(self._choose_output)
        self._media_devices.audioOutputsChanged.connect(self._refresh_outputs)
        self._refresh_outputs()
        device = QHBoxLayout()
        device.addWidget(self.gpu_label, 1)
        device.addWidget(self.gpu_settings_button)
        device.addWidget(self.use_button)
        self.use_button.setText('使用库中角色')
        self.any_button.setText('刷新动作')
        device.addWidget(self.any_button)
        options.addLayout(device)
        root.addWidget(self.options)
        self.options.hide()
        self.options_button.clicked.connect(lambda: self.options.setVisible(self.options.isHidden()))
        self.show_props.toggled.connect(self._toggle_props)
        self.show_effects.toggled.connect(lambda *_: self._refresh_particles())
        self.play_sound.toggled.connect(lambda *_: self._sync_sound(force=True))
        self.speed.currentIndexChanged.connect(lambda *_: self._sync_sound(force=True))
        root.addWidget(self.status)
        root.addWidget(self.audio_notice)
        root.addWidget(self.export_notice)
        self.status.setText('选择角色后，点击左侧动作即可播放。')
        self.cancel_button.hide()
        self.apply_studio_style()

    def apply_studio_style(self):
        from app.fluent_api import isDarkTheme
        dark = isDarkTheme()
        panel, border, muted = ('#25272b', '#3a3d43', '#b0b5c0') if dark else ('#ffffff', '#dfe3eb', '#546174')
        self.options.setStyleSheet(f'QFrame#studioOptions {{ background: {panel}; border: 1px solid {border}; border-radius: 8px; }}')
        self.status.setStyleSheet(f'color: {muted};')
        self.model_label.setStyleSheet(f'color: {muted};')
        self.title.setStyleSheet('font-size: 21px; font-weight: 650;')

    def _update_load_controls(self):
        super()._update_load_controls()
        self.cancel_button.setVisible(self._worker is not None)

    def set_bundle(self, bundle, vpath, *, autoplay=False):
        if not is_character(vpath) or getattr(bundle, 'mesh', None) is None:
            return
        self.begin_selection(vpath)
        self._start(vpath, True)

    def _pick_model(self):
        rows = []
        for p in character_models():
            name = cnnames.character_name(p) or ('未收录名称 · '+os.path.basename(p))
            variant = '高清' if '_hd.' in p.casefold() else '标准'
            view = '界面模型' if '_ui' in p.casefold() else '第三人称'
            rows.append((p, name+'  /  '+variant+' · '+view, '', '', ''))
        dialog = asset_picker('选择角色 · 推荐第三人称高清身体', rows, parent=self)
        if dialog.exec() and dialog.chosen:
            self.begin_selection(dialog.chosen)
            self._start(dialog.chosen, True)

    def _pick_animation(self):
        if self._source_bundle is not None:
            self._rows = self._all_rows = character_actions()
            self._filter()
            self.status.setText(f'已刷新 {len(self._rows)} 个游戏动作，点击动作即可播放。')

    def _launch(self, request):
        generation, path, model, candidates, record = request
        if generation != self._generation or self._closing:
            return
        self._pause()
        self.status.setText('正在加载角色…' if model else '正在解码游戏动作…')
        worker = _CharacterWorker(path, model, self._source_bundle, self)
        self._worker = worker
        self._update_load_controls()
        worker.ready.connect(lambda result, error: self._worker_ready(worker, generation, result, error, path, model))
        worker.progress.connect(lambda text: self.status.setText(text) if worker is self._worker and generation == self._generation else None)
        worker.finished.connect(lambda: self._finished(worker))
        from app.processing import watch
        watch(self, worker, "正在加载角色与贴图…" if model else "正在解码角色动作、道具与音效…",
              reports_text=True)
        worker.start()

    def _ready(self, result, error, path, model):
        if error:
            self.status.setText(error)
            return
        if model:
            self._source_bundle = result['bundle']
            self.selection_vpath = self.vpath = result['path']
            self._rows = self._all_rows = result['rows']
            self._verified = True
            self._preview_pending = False
            self._show_bundle(self._source_bundle, self.vpath)
            self.viewport.frame_all()
            title = self._source_bundle.display_name_cn or self._source_bundle.display_name
            self.model_label.setText(title or os.path.basename(path))
            self._set_sound(None)
            self._filter()
            self.status.setText(f'{len(self._rows)} 个动作 · 点击列表播放')
            self._update_load_controls()
        else:
            super()._ready(result, error, path, model)
            self._playable.pop(path, None)
            self._playable[path] = result
            if len(self._playable) > 6:
                self._playable.pop(next(iter(self._playable)))

    def _filter(self, *_):
        if not hasattr(self, '_all_rows'):
            return super()._filter()
        group = self.action_group.currentIndex()
        self._rows = [r for r in self._all_rows if group == 0 or
                      (('/generic/' in r[0].casefold() or 'emote_all_' in r[0].casefold()) == (group == 1))]
        super()._filter()
        if self.search.text().strip() and not self._shown:
            self.status.setText('当前游戏动作中未找到“'+self.search.text().strip()+'”。可尝试其他名称或在设置中重新扫描游戏原名。')

    def _activate_clip(self, index):
        record = self._record or {}
        self._set_sound(record.get('audio'))
        super()._activate_clip(index)
        self.segment.setVisible(len(self.clips) > 1)
        if self.player is not None:
            count = len(getattr(self.player, 'props', []))
            effects = len(record.get('effects', ()))
            audio = record.get('audio_count', 0)
            notes = list(record.get('prop_notes', []))+list(getattr(self.player, 'notes', []))
            if effects and not self.viewport.is_gl:
                notes.append('粒子预览需要 OpenGL')
            title = cnnames.resolve_cn(record.get('animation', '')) or self.player.clip.name
            detail = [title]
            for amount, noun in ((count, '道具'), (effects, '粒子发射器'), (audio, '音效')):
                if amount:
                    detail.append(f'{amount} 个{noun}')
            if not audio:
                detail.append('无可播放音轨')
            if notes:
                detail.append('部分轨道不可用 · 悬停查看')
            self.status.setText(' · '.join(detail))
            self.status.setToolTip('\n'.join(notes))

    def _create_scene(self, source, clip, hands, track, active):
        props = (self._record or {}).get('props', [])
        if props and self.show_props.isChecked():
            from core.character_scene import CharacterActionScene
            return CharacterActionScene(source, clip, props)
        return super()._create_scene(source, clip, hands, track, active)

    def _toggle_props(self, *_):
        if self.player is not None:
            seconds, playing = self.seconds, self._playing
            self._activate_clip(self.segment.currentIndex())
            self._seek(seconds)
            if not playing:
                self._pause()

    def _refresh_outputs(self):
        self._devices = list(QMediaDevices.audioOutputs())
        default = QMediaDevices.defaultAudioOutput()
        self.output_selector.blockSignals(True)
        self.output_selector.clear()
        default_name = default.description() or '无可用设备'
        self.output_selector.addItem('跟随系统 · ' + default_name, '')
        for device in self._devices:
            self.output_selector.addItem(device.description(), bytes(device.id()).hex())
        index = self.output_selector.findData(self._preferred_output)
        self.output_selector.setCurrentIndex(max(0, index))
        self.output_selector.blockSignals(False)
        self._apply_output()
        if self._sound_data:
            self._sync_sound(force=True)

    def _apply_output(self):
        index = self.output_selector.currentIndex()
        device = self._devices[index - 1] if index > 0 else QMediaDevices.defaultAudioOutput()
        if not device.isNull():
            self._audio_output.setDevice(device)
        self._update_audio_notice()

    def _choose_output(self, *_):
        from core import loader
        self._preferred_output = self.output_selector.currentData() or ''
        config = loader._read_config()
        config['action_audio_device'] = self._preferred_output
        loader._write_config(config)
        self._apply_output()
        self._sync_sound(force=True)

    def _update_audio_notice(self):
        text = self._sound_failure
        if not self._devices:
            text = '没有检测到声音输出设备。请连接耳机或扬声器。'
        self.audio_notice.setText(text)
        self.audio_notice.setVisible(bool(text))

    def _set_sound(self, data):
        if data is self._sound_data and not self._sound_failure:
            return
        self._sound_data = None
        self._sound.stop()
        self._sound.setSource(QUrl())
        if self._sound_file is not None:
            try:
                self._sound_file.unlink(missing_ok=True)
            except OSError:
                pass  # The backend may still be releasing it. QTemporaryDir cleans up on exit.
            self._sound_file = None
        self._sound_failure = ''
        if data:
            try:
                if not self._sound_dir.isValid():
                    raise OSError('无法创建音效缓存目录')
                self._sound_sequence += 1
                path = Path(self._sound_dir.path()) / f'action-{self._sound_sequence}.wav'
                self._sound_file = path
                path.write_bytes(data)
                self._sound_data = data
                self._sound.setSource(QUrl.fromLocalFile(str(path)))
            except OSError:
                self._sound_failure = '无法写入临时音轨，请检查临时目录的可用空间和权限。'
        self._update_audio_notice()

    def _sound_status(self, status):
        if status == QMediaPlayer.LoadedMedia:
            self._sync_sound(force=True)

    def _sound_error(self, error, message):
        if self._sound_data and error != QMediaPlayer.NoError:
            self._sound_failure = '动作音效播放失败：' + (message or error.name)
            self._update_audio_notice()

    def _sync_sound(self, force=False):
        if not self._sound_data or self._sound_failure:
            return
        milliseconds = round(self.seconds * 1000)
        playing = self._playing and self.play_sound.isChecked() and bool(self._devices)
        if not playing and self._sound.playbackState() == QMediaPlayer.PlayingState:
            self._sound.pause()
        speed = self.speed.currentData()
        if self._sound.playbackRate() != speed:
            self._sound.setPlaybackRate(speed)
        if force and self._sound.isSeekable():
            self._sound.setPosition(milliseconds)
        if playing and self._sound.playbackState() != QMediaPlayer.PlayingState:
            self._sound.play()

    def _pause(self):
        super()._pause()
        if hasattr(self, '_sound'):
            self._sync_sound()

    def _toggle(self):
        super()._toggle()
        self._sync_sound(force=True)

    def _tick(self):
        self._advancing = True
        try:
            super()._tick()
        finally:
            self._advancing = False

    def _seek(self, seconds):
        previous = self.seconds
        super()._seek(seconds)
        self._refresh_particles()
        # Let the audio device clock run between user seeks and animation loops.
        if not self._advancing or seconds < previous:
            self._sync_sound(force=True)

    def shutdown(self):
        super().shutdown()
        self._set_sound(None)
        self._sound_dir.remove()

    def _refresh_particles(self):
        inner = self.viewport.inner
        state = getattr(inner, '_state', None)
        if state is None or not self.viewport.is_gl:
            return
        effects = (self._record or {}).get('effects', ()) if self.show_effects.isChecked() else ()
        particles = []
        if self.player is not None:
            import numpy as np
            for effect in effects:
                if not effect.socket or effect.socket == 'None':
                    anchor = np.eye(4)
                elif hasattr(self.player, 'effect_anchor'):
                    anchor = self.player.effect_anchor(effect.socket)
                else:
                    owner = self.player.item
                    joint = next((i for i, bone in enumerate(owner.mesh.lods[0].bones)
                                  if bone.casefold() == effect.socket.casefold()), None)
                    anchor = None if joint is None else owner.basis @ owner.world[joint] @ owner.inverse_basis
                sampled = effect.sample(self.seconds, anchor)
                if sampled is not None:
                    particles.append(sampled)
        state.particles = particles
        state.particle_textures = {effect.texture_key: effect.texture for effect in effects}
        inner.update()

    def _export_ready(self, result, error):
        if self._closing:
            return
        self.export_notice.set_detail('导出失败：'+error if error else f"已导出角色、{result['actors']-1} 个联动道具与动作 · {result['frames']} 帧\n{result['path']}")
        self.export_notice.show()
