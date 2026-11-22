"""Manual playback for the current assembly's cooked weapon effects."""
from __future__ import annotations

from dataclasses import replace
import threading
import time

import numpy as np
from PySide6.QtCore import QByteArray, QBuffer, QIODevice, QObject, QThread, QTimer, QUrl, Signal
from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer
from PySide6.QtWidgets import QMenu

from core import gunsmith as gs, items, loader, sockets, weapon_appearance, weapon_events, weapon_skins
from core.types import WeaponSurfaceEffect


class _Prepare(QThread):
    ready = Signal(object, object, str)

    def __init__(self, event, extra_paths, parent):
        super().__init__(parent)
        self.cue = event
        self.extra_paths = extra_paths
        self.cancel = threading.Event()

    def run(self):
        try:
            prepared = weapon_events.prepare(self.cue, self.cancel)
            extras = []
            for spec in self.extra_paths:
                if self.cancel.is_set():
                    return
                bundle = loader.load_model(spec.vpath, want_cn=False)
                if gs._lod0(bundle) is not None:
                    extras.append((spec, bundle))
            if not self.cancel.is_set():
                self.ready.emit(prepared, extras, "")
        except InterruptedError:
            return
        except Exception as exc:
            if not self.cancel.is_set():
                self.ready.emit(None, (), str(exc))


class WeaponEventPreview(QObject):
    def __init__(self, page):
        super().__init__(page)
        self.page = page
        self._workers = set()
        self._worker = None
        self._prepared = None
        self._rest_bundle = None
        self._screen_targets = []
        self._flow_targets = {}
        self._anchor = None
        self._anchors = {}
        self._timer = QTimer(self)
        self._timer.setInterval(24)
        self._timer.timeout.connect(self._tick)
        self._audio = QMediaPlayer(self)
        self._output = QAudioOutput(self)
        self._audio.setAudioOutput(self._output)
        self._output.setVolume(.55)
        self._audio_buffer = QBuffer(self)

    def options(self):
        recipe = self.page.recipe
        if not recipe.base:
            return ()
        skin = weapon_skins.selected_skin(recipe)
        weapon = (skin.weapon_item if skin else 0) or items.item_of_mesh(recipe.base)
        return weapon_events.events_for_skin(skin.appearance if skin else 0,
                                             skin.kit_dir if skin else "", weapon)

    def open_menu(self):
        page = self.page
        if page._assembled_bundle is None:
            page.status.setText("先选择主件，再预览特效。")
            return
        if not page.viewport.is_gl:
            page.status.setText("特效预览需要 OpenGL 视口。")
            return
        menu = QMenu(page.btn_events)
        if self._prepared or self._worker:
            menu.addAction("停止预览", self.stop)
            menu.addSeparator()
        options = self.options()
        for event in options:
            menu.addAction(event.title, lambda _checked=False, selected=event: self.start(selected))
        if not options:
            menu.addAction("当前外观没有可读取的特效").setEnabled(False)
        menu.exec(page.btn_events.mapToGlobal(page.btn_events.rect().bottomLeft()))
        menu.deleteLater()

    def _auxiliary_parts(self, event):
        recipe = self.page.recipe
        skin = weapon_skins.selected_skin(recipe)
        if not skin:
            return ()
        targets = {cue.item for cue in event.screens}
        present = {spec.item_id for spec in recipe.parts} | {skin.weapon_item}
        config = weapon_appearance.part_appearances(skin.appearance).get(skin.weapon_item)
        if not config:
            return ()
        specs = []
        for item, socket in config.extras:
            if item not in targets or item in present:
                continue
            path = items.resolve(item, "UI") or items.resolve(item, "1P")
            if path and socket and sockets.socket_matrix(recipe.base, socket) is not None:
                specs.append(gs.PartSpec(vpath=path, item_id=item, slot="other", socket=socket))
        return tuple(specs)

    def start(self, event):
        page = self.page
        self.stop()
        if page._assembled_bundle is None or not page.viewport.is_gl:
            return
        page._stop_inspection()
        page.status.setText(f"正在读取{event.title}资源…")
        worker = _Prepare(event, self._auxiliary_parts(event), self)
        self._workers.add(worker)
        self._worker = worker
        worker.ready.connect(self._play)
        worker.finished.connect(self._finished)
        from app.processing import watch
        watch(page, worker, f"正在读取{event.title}资源…")
        worker.start()

    def _finished(self):
        worker = self.sender()
        self._workers.discard(worker)
        if self._worker is worker:
            self._worker = None
        worker.deleteLater()

    @staticmethod
    def _materials_for(materials, item, slot):
        name = slot.casefold()
        return [mat for mat in materials if mat.assembly_item == item and
                name in {mat.assembly_slot.casefold(), mat.name.casefold(),
                         mat.parent.rsplit("/", 1)[-1].split(".")[0].casefold()}]

    def _muzzle(self):
        page = self.page
        base = page.recipe.base
        base_lod = gs._lod0(page._current_receiver())
        pairs = [(spec, gs._lod0(bundle)) for spec, bundle in page._assembled_pairs
                 if gs._lod0(bundle) is not None]
        placements = gs.resolve_placements(base, base_lod, pairs, adjusted=True)
        for wanted in ("muzzle", "barrel"):
            for spec, _ in pairs:
                if spec.slot != wanted or id(spec) not in placements:
                    continue
                for socket in ("Muzzle_point", "MuzzlePoint", "FirePoint"):
                    matrix = sockets.socket_matrix(spec.vpath, socket)
                    if matrix is not None:
                        return placements[id(spec)] @ matrix
        for socket in ("Muzzle_point", "MuzzlePoint", "FirePoint"):
            matrix = sockets.socket_matrix(base, socket)
            if matrix is not None:
                return matrix
        return None

    def _effect_socket(self, name):
        if not name or name.casefold() in ("none", "root"):
            return np.eye(4)
        page = self.page
        direct = sockets.socket_matrix(page.recipe.base, name)
        if direct is not None:
            return direct
        base_lod = gs._lod0(page._current_receiver())
        pairs = [(spec, gs._lod0(bundle)) for spec, bundle in page._assembled_pairs
                 if gs._lod0(bundle) is not None]
        transforms = gs.resolve_placements(page.recipe.base, base_lod, pairs, adjusted=True)
        for spec, _ in pairs:
            local = sockets.socket_matrix(spec.vpath, name)
            if local is not None and id(spec) in transforms:
                return transforms[id(spec)] @ local
        return None

    def _play(self, prepared, extras, error):
        if self.sender() is not self._worker:
            return
        page = self.page
        if error:
            page.status.setText("读取特效失败 · " + error)
            return
        event = prepared.event
        view = page.viewport.inner
        if extras:
            self._rest_bundle = page._assembled_bundle
            skin = weapon_skins.selected_skin(page.recipe)
            assembled = gs.assemble(page._current_receiver(), (*page._assembled_pairs, *extras),
                                    page.recipe.base, receiver_item=skin.weapon_item if skin else 0)
            page.viewport.set_mesh(assembled.mesh, assembled.materials, assembled.textures,
                                   preserve_camera=True)
        materials = view._state.materials
        self._screen_targets = [(cue, mat) for cue in event.screens if cue.texture in prepared.textures
                                for mat in self._materials_for(materials, cue.item, cue.slot)]
        if event.flow:
            for mat in materials:
                effect = mat.weapon_effect
                if effect is not None and effect.mode == 0 and effect.mask_texture:
                    light = effect.flow_color if any(effect.flow_color) else effect.emission
                    if any(light):
                        self._flow_targets[id(mat)] = replace(effect, flow_color=light,
                                                              motion=(event.flow, *effect.motion[1:]))
        self._anchor = self._muzzle() if event.key == "fire" else np.eye(4)
        self._anchors = {name: self._effect_socket(name) if name else self._anchor
                         for name in {emitter.socket for emitter in prepared.emitters}}
        usable_particles = any(anchor is not None for anchor in self._anchors.values())
        if not (self._screen_targets or self._flow_targets or any(prepared.glitch)
                or usable_particles or prepared.audio):
            self.stop()
            page.status.setText("当前装配没有可播放的特效轨道。")
            return
        self._prepared = prepared
        self._start = time.monotonic()
        if prepared.audio:
            self._audio_buffer.setData(QByteArray(prepared.audio))
            self._audio_buffer.open(QIODevice.OpenModeFlag.ReadOnly)
            self._audio.setSourceDevice(self._audio_buffer, QUrl("event.wav"))
            self._audio.play()
        suffix = f" · {len(prepared.missing)} 项素材缺失" if prepared.missing else ""
        page.status.setText(f"正在预览{event.title}{suffix}")
        self._timer.start()
        self._tick()

    def _frame(self, seconds):
        prepared = self._prepared
        state = self.page.viewport.inner._state
        overrides = dict(self._flow_targets)
        for cue, mat in self._screen_targets:
            if seconds < cue.delay:
                continue
            previous = mat.weapon_effect
            strength = previous.emission if previous and any(previous.emission) else (1, 1, 1)
            overrides[id(mat)] = WeaponSurfaceEffect(
                mode=2, pattern_texture=cue.texture, emission=strength,
                screen=(cue.columns, cue.rows, cue.fps),
                screen_loop=cue.loop, screen_frame=prepared.event.count if cue.counter else cue.frame,
                start_time=cue.delay, screen_first=cue.first_frame, screen_count=cue.frame_count,
                screen_digits=cue.digits)
        if overrides != state.event_effects:
            state.event_effects = overrides
            state.event_textures = tuple(prepared.textures.values())
            state.event_revision += 1
        state.event_time = seconds
        state.event_glitch = prepared.glitch
        state.particle_textures = {emitter.texture_key: emitter.texture for emitter in prepared.emitters}
        state.particles = [sample for emitter in prepared.emitters
                           if (sample := emitter.sample(seconds, self._anchors.get(emitter.socket))) is not None]
        self.page.viewport.inner.update()

    def _tick(self):
        elapsed = time.monotonic() - self._start
        if self._prepared is None:
            return
        if elapsed >= self._prepared.event.duration:
            self.stop()
            self.page.status.setText("特效预览结束。")
        else:
            self._frame(elapsed)

    def stop(self):
        self._timer.stop()
        if self._worker is not None:
            self._worker.cancel.set()
            self._worker = None
        self._prepared = None
        self._screen_targets.clear()
        self._flow_targets.clear()
        self._anchors.clear()
        self._audio.stop()
        if self._audio_buffer.isOpen():
            self._audio.setSource(QUrl())
            self._audio_buffer.close()
        state = getattr(self.page.viewport.inner, "_state", None)
        if state is not None and (state.event_effects or state.particles or any(state.event_glitch)):
            state.event_effects = {}
            state.event_textures = ()
            state.event_revision += 1
            state.event_glitch = (0.0, 0.0, 0.0)
            state.event_time = 0.0
            state.particles = []
            state.particle_textures = {}
            self.page.viewport.inner.update()
        if self._rest_bundle is not None:
            rest, self._rest_bundle = self._rest_bundle, None
            self.page.viewport.set_mesh(rest.mesh, rest.materials, rest.textures, preserve_camera=True)

    def shutdown(self):
        self.stop()
        for worker in tuple(self._workers):
            worker.cancel.set()
            worker.wait()
