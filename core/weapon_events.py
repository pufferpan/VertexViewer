"""Resolve previewable events from weapon appearance tables and component defaults."""
from __future__ import annotations

from dataclasses import dataclass, replace
from functools import lru_cache
import struct

from . import loader, sockets, weapon_appearance
from .action_props import ScenePackage
from .game_text import asset_path
from .uasset import Reader, UnexpectedEnd


_READ_ERRORS = (ValueError, TypeError, KeyError, IndexError, OSError, RuntimeError, UnexpectedEnd, struct.error)


class EventPackage(ScenePackage):
    def _read_value(self, reader, typ, size, info, depth):
        start = reader.pos
        inner = info.get("inner_type")
        # Several cooked screen arrays serialize paths as name + subpath.
        if typ == "ArrayProperty" and inner in ("StrProperty", "SoftObjectProperty") and size >= 4:
            count = reader.i32()
            if 0 <= count <= 128 and size == 4 + count * 12:
                values = []
                for _ in range(count):
                    value = reader.fname()
                    if reader.i32() or not value.startswith("/Game/"):
                        break
                    values.append(value)
                if len(values) == count:
                    return values
            reader.seek(start)
        if typ == "MapProperty" and inner in ("EnumProperty", "NameProperty", "ByteProperty"):
            if info.get("value_type") == "StructProperty" and depth < 6 and size >= 8:
                end = reader.end
                reader.end = min(end, start + size)
                try:
                    removed, count = reader.i32(), reader.i32()
                    if removed == 0 and 0 <= count <= 128:
                        values = {reader.fname(): self.read_properties(reader, depth + 1) for _ in range(count)}
                        if reader.pos == start + size:
                            return values
                except _READ_ERRORS:
                    pass
                finally:
                    reader.end = end
                reader.seek(start)
        return super()._read_value(reader, typ, size, info, depth)


def _package(path):
    blobs = loader.load_blobs(path)
    return EventPackage(blobs["uasset"], blobs.get("uexp"), blobs.get("ubulk"), path)


@lru_cache(maxsize=1)
def component_index():
    _, rows, data, names = weapon_appearance._rows("WeaponSkinAppearanceTable.uasset")
    result = {}
    for row, props in rows:
        offset, length = weapon_appearance._field(props, "SkinFunctional")
        if not row.isdecimal() or length <= 8:
            continue
        refs = []
        for key, _, _, _, start, size in sockets._read_props(
                sockets._Rd(data[offset:offset + length]), names):
            if key in ("SkinApperanceModiferClasses", "SkinComponents") and size >= 4:
                count, = struct.unpack_from("<i", data, offset + start)
                if 0 <= count <= 64 and size == 4 + count * 12:
                    refs.extend(sockets._name(names, *struct.unpack_from("<ii", data, offset + start + 4 + 12 * i))
                                for i in range(count))
            elif key == "SkinFunctionComponentClassInGame" and size == 12:
                refs.append(sockets._name(names, *struct.unpack_from("<ii", data, offset + start)))
        if refs:
            result[int(row)] = tuple(p for ref in refs if (p := asset_path(ref)))
    return result


@lru_cache(maxsize=128)
def _defaults(path):
    if path not in loader.index():
        return {}
    package = _package(path)
    for export in package.exports:
        if not export.serial_size:
            continue
        name = package.object_path(export.index + 1)
        if name.split(".")[-1].startswith("Default__"):
            return package.read_properties(package.export_reader(export))
    return {}


@dataclass(frozen=True)
class ScreenCue:
    item: int
    slot: str
    texture: str
    columns: int
    rows: int
    fps: float
    loop: bool = False
    delay: float = 0.0
    frame: int = -1
    counter: bool = False
    first_frame: int = 0
    frame_count: int = 0
    digits: int = 1

    @property
    def duration(self):
        return self.delay + (self.frame_count or self.columns * self.rows) / max(1.0, self.fps)


@dataclass(frozen=True)
class Event:
    key: str
    title: str
    duration: float
    screens: tuple = ()
    flow: float = 0.0
    audio: str = ""
    particles: tuple = ()
    post_material: str = ""
    count: int = 0


@dataclass(frozen=True)
class ParticleCue:
    path: str
    socket: str = ""
    offset: tuple = ()
    angles: tuple = ()


def _screen_cues(item, slot, values, defaults=None, delay=0.0):
    defaults = defaults or {}
    if not item or not slot or not isinstance(values, dict):
        return ()
    refs = [path for ref in values.get("AnimSeqTexs", ()) if (path := asset_path(ref))
            and path in loader.index()]
    columns = min(32, max(1, int(values.get("MaterialParamValue_XFrames",
                                             defaults.get("MaterialParamValue_XFrames", 1)))))
    rows = min(32, max(1, int(values.get("MaterialParamValue_YFrames",
                                         defaults.get("MaterialParamValue_YFrames", 1)))))
    interval = float(values.get("TimerPlaySpeed", defaults.get("PlaySpeed", .1)))
    fps = 1.0 / min(1.0, max(.017, interval))
    result = []
    for path in refs[:8]:
        cue = ScreenCue(int(item), str(slot), path, columns, rows, fps,
                        not bool(values.get("NoLoop", 1)), delay)
        result.append(cue)
        delay = cue.duration
    return tuple(result)


def _slot_texture(values, prefix, texture, *, columns=1, rows=1, frame=-1, counter=False):
    path = asset_path(texture)
    item = values.get(prefix + "BindItemId", 0)
    name = values.get(prefix + "MaterialSlot") or values.get(prefix + "BindMaterialName")
    if item and name and path in loader.index():
        return ScreenCue(int(item), str(name), path, columns, rows, 1.0, frame=frame, counter=counter)
    return None


def _counter(values):
    bind = values.get("BindInfo")
    if not isinstance(bind, dict):
        return ()
    slot = bind.get("BindMaterialName", "")
    material = _exact_asset(slot)
    if not material:
        return ()
    from .weapon_effects import _defaults as shader_defaults
    params = shader_defaults(material)
    number = params.get("numbermap")
    digits = sum(key.startswith("number") and key[6:].isdigit() for key in params)
    primary = _slot_texture(bind, "", number, columns=10, frame=0, counter=True)
    if primary:
        primary = replace(primary, digits=max(1, digits))
    small = _slot_texture(values, "LittleScreen", number, columns=10, frame=0, counter=True)
    return tuple(cue for cue in (primary, small) if cue)


@lru_cache(maxsize=1)
def _filenames():
    names = {}
    for path in loader.index():
        if path.endswith(".uasset"):
            name = path.rsplit("/", 1)[-1][:-7].casefold()
            names.setdefault(name, []).append(path)
    return names


def _exact_asset(name, prefix=""):
    paths = [p for p in _filenames().get(str(name).casefold(), ()) if not prefix or prefix in p]
    return paths[0] if len(paths) == 1 else ""


def _particle_cue(values, kit):
    name = values.get("EffectId", "")
    path = (_exact_asset(name, kit) if kit else "") or _exact_asset(name) or _exact_asset(name + "_HD")
    if path:
        return ParticleCue(path, str(values.get("AttachSocketName", "")),
                           tuple(values.get("LocationOffset", ())), tuple(values.get("RotationOffset", ())))
    return None


def _weather_events(data, kit):
    clips = {}
    for variant in ("AnimSeqs_Big", "AnimSeqs_Little"):
        group = data.get(variant, {})
        if not isinstance(group, dict):
            continue
        for anim in group.get("Anims", ()):
            clips.setdefault(anim.get("AnimSeqTag", ""), []).extend(
                _screen_cues(group.get("BindItemId"), group.get("BindMaterialSlotName"), anim))
    for state in data.get("AnimStates", ()):
        kind = str(state.get("State", "")).rsplit("::", 1)[-1].casefold()
        count = int(state.get("ContinueKillNum", 0))
        key = title = ""
        if kind == "inspect":
            key, title = "inspect", "检视特效"
        elif kind == "inspectempty":
            key, title = "inspect-empty", "空弹检视"
        elif kind.startswith("state") and 1 <= count < 100:
            key = "kill" if count == 1 else "combo"
            title = "击杀" if count == 1 else f"{count} 连杀"
        if not key:
            continue
        particle = _particle_cue(state, kit)
        cues = tuple(clips.get(state.get("AnimSeqTag", ""), ()))
        audio = state.get("StartGameAudioAsset") or ""
        audio = audio if audio.startswith("/Game/") else ""
        if key == "inspect" and not audio:
            audio = next((entry["StartGameAudioAsset"] for entry in data.get("WeatherForecastAudioStates", ())
                          if entry.get("StartTag") == "WeatherAudioStart" and entry.get("StartGameAudioAsset")), "")
        if particle or cues or audio:
            duration = max((cue.duration for cue in cues), default=2.0)
            yield Event(key, title, duration, cues, audio=audio,
                        particles=(particle,) if particle else (), count=count if count < 100 else 0)


def _appearance_effects(kit):
    result = {}
    if not kit:
        return result
    for path in loader._under(kit):
        low = path.casefold()
        if not low.endswith(".uasset") or "/effect" not in low:
            continue
        filename = low.rsplit("/", 1)[-1]
        parts = filename.split("_")
        if len(parts) < 3 or parts[0] not in ("p", "ps", "ns"):
            continue
        event = {"kill": "kill", "reload": "reload", "inspect": "inspect",
                 "fire": "fire", "muzzle": "fire", "muzzleflash": "fire", "equip": "equip"}.get(parts[1])
        if event:
            result.setdefault(event, []).append(path)
    return {key: tuple(paths) for key, paths in result.items()}


@lru_cache(maxsize=4)
def _rows_by_id(name, field):
    _, rows, data, names = weapon_appearance._rows(name)
    return data, names, {weapon_appearance._number(data, props, field): props for _, props in rows}


@lru_cache(maxsize=1)
def _weapon_records():
    number = weapon_appearance._number
    _, rows, data, _ = weapon_appearance._rows("WeaponAppearanceTable.uasset")
    result = {}
    for _, props in rows:
        key = (number(data, props, "RecId"), number(data, props, "SkinApperanceId"))
        result.setdefault(key, number(data, props, "SkinApperanceMuzzleFXId") or number(data, props, "FXId"))
    return result


def _fire_assets(weapon, appearance):
    number = weapon_appearance._number
    records = _weapon_records()
    ids = dict.fromkeys((records.get((weapon, appearance)), records.get((weapon, 0))))
    data, _, rows = _rows_by_id("WeaponFXTable.uasset", "FXId")
    resources = [number(data, rows.get(effect_id, ()), "MuzzleFlashResId") for effect_id in ids if effect_id]
    data, names, refs = _rows_by_id("WeaponDataFXResTable.uasset", "FXResId")
    for res in resources:
        record = refs.get(res, ())
        for field in ("ResIdFor3P", "ResIdForTPP", "ResIdForFPP"):
            particle = weapon_appearance._name(data, names, record, field)
            path = _exact_asset(particle) or _exact_asset(particle + "_HD")
            if path:
                return (path,)
    return ()


@lru_cache(maxsize=256)
def events_for_skin(appearance, kit="", weapon=0):
    """Each menu entry comes from the exact appearance's cooked data."""
    screens = {}
    flow, combo, combo_duration = (), 0, 0.0
    audio, post = "", ""
    counter = ()
    weather = {}
    particle_cues = _appearance_effects(kit)
    for component in component_index().get(appearance, ()):
        try:
            data = _defaults(component)
        except _READ_ERRORS:
            continue
        if data.get("bEnableKillFlowEffect"):
            flow = tuple(data.get("KillFlowSpeeds", ()))
            combo = int(data.get("KillState2Num", 0))
            combo_duration = float(data.get("KillState2Duration", 0))
        audio = data.get("OnKnockDownOrKillAudio") or audio
        seq = data.get("BigScreenTextureSeqAnimConfig")
        if isinstance(seq, dict):
            for cfg in seq.get("Anims", ()):
                if cfg.get("AnimSeqTag") == "OnKilled":
                    screens["kill"] = _screen_cues(seq.get("BindItemId"),
                                                  seq.get("BindMaterialSlotName"), cfg)
        if data.get("KillScreenBindItemId"):
            cue = _slot_texture(data, "KillScreen",
                                "/Game/MaterialLib/Materials/Weapon/Parent/Unique/Ma1/Textures/T_GameboyS2_2x_Kill")
            if cue:
                screens["kill"] = (replace(cue, columns=5, rows=5, fps=12,
                                           first_frame=10, frame_count=5),)
        if not counter and "killcounter" in component.casefold():
            counter = _counter(data)
        if "AnimStates" in data and "AnimSeqs_Big" in data:
            for authored in _weather_events(data, kit):
                weather[authored.key] = authored
        if data.get("ParticleEffects"):
            authored = tuple(cue for entry in data["ParticleEffects"] if (cue := _particle_cue(entry, kit)))
            if authored:
                particle_cues["inspect"] = authored
        if data.get("SeqConfig"):
            timeline = []
            for group in data["SeqConfig"]:
                for clip in group.get("Params", ()):
                    cues = _screen_cues(data.get("BindItemId"), data.get("BindMaterialName"), clip,
                                        data, timeline[-1].duration if timeline else 0)
                    timeline.extend(cues)
            if timeline:
                screens["inspect"] = tuple(timeline)
        for cfg in data.get("NotifyScreenEffectConfig", {}).get("Events", ()):
            if cfg.get("AddNotifyName") == "GameStartEffect":
                post = _exact_asset(cfg.get("ScreenEffectName"), "/Postprocess_HD/") or post
    events = []
    kill = screens.get("kill", ())
    if counter:
        kill = (*kill, *counter)
    if kill or flow or audio or particle_cues.get("kill"):
        duration = max((cue.duration for cue in kill if cue.frame < 0), default=1.2)
        # A static kill-card has no per-frame duration in the material.
        duration = max(1.2, duration)
        events.append(Event("kill", "击杀", duration, kill, flow[0] if flow else 0, audio,
                            particle_cues.get("kill", ()), count=1))
        if 1 < combo <= len(flow):
            events.append(Event("combo", f"{combo} 连杀", max(duration, combo_duration), kill,
                                flow[combo - 1], audio, particle_cues.get("kill", ()), count=combo))
    inspect = screens.get("inspect", ())
    if inspect or post or particle_cues.get("inspect"):
        duration = max((cue.duration for cue in inspect), default=0.8)
        events.append(Event("inspect", "检视特效", duration, inspect,
                            particles=particle_cues.get("inspect", ()), post_material=post))
    for key, title in (("fire", "开火特效"), ("reload", "换弹特效"), ("equip", "装备特效")):
        effects = particle_cues.get(key) or (_fire_assets(weapon, appearance) if key == "fire" and weapon else ())
        if effects:
            events.append(Event(key, title, 1.2, particles=effects))
    catalog = {event.key: event for event in events}
    for key, authored in weather.items():
        current = catalog.get(key)
        if current:
            authored = replace(authored, screens=authored.screens + current.screens,
                               duration=max(authored.duration, current.duration))
        catalog[key] = authored
    return tuple(catalog.values())


@dataclass(frozen=True)
class PreparedEvent:
    event: Event
    textures: dict
    emitters: tuple
    glitch: tuple
    audio: bytes | None
    missing: tuple


def prepare(event, cancel=None):
    """Decode only the selected event, away from the GUI thread."""
    import io
    import wave

    import numpy as np

    from .action_audio import _decode_media, _event_media
    from .action_effects import Emitter, _emitters
    from .texture import load_texture

    textures, emitters, missing = {}, [], []
    glitch = (0.0, 0.0, 0.0)
    audio = None
    stamp = loader.indexed_pack_stamp()
    for path in dict.fromkeys(cue.texture for cue in event.screens):
        if cancel and cancel.is_set():
            raise InterruptedError()
        try:
            blobs = loader.load_blobs(path)
            tex = load_texture(blobs["uasset"], blobs.get("uexp"), blobs.get("ubulk"), path, blobs.get("uptnl"))
            if tex.rgba is not None:
                textures[path] = tex
            else:
                missing.append(path.rsplit("/", 1)[-1])
        except _READ_ERRORS:
            missing.append(path.rsplit("/", 1)[-1])
    for source in event.particles[:8]:
        if cancel and cancel.is_set():
            raise InterruptedError()
        cue = source if isinstance(source, ParticleCue) else ParticleCue(source)
        path = cue.path
        try:
            duration = min(event.duration, .13 if event.key == "fire" else .7)
            rotation = sockets.fr_matrix(cue.angles) if len(cue.angles) == 3 else np.eye(3)
            event_data = (path, cue.socket, cue.offset, rotation, 0.0, duration)
            emitters.extend(Emitter(data, event_data) for data in _emitters(stamp, path))
        except _READ_ERRORS:
            missing.append(path.rsplit("/", 1)[-1])
    if event.post_material:
        try:
            mat = loader._load_material_asset(event.post_material)
            if mat:
                params = mat.scalar_params
                glitch = (float(params.get("block_intensity", 0)),
                          float(params.get("rgb_offset_rgbsplit", 0)),
                          float(params.get("time_speed", 15)))
        except _READ_ERRORS:
            missing.append(event.post_material.rsplit("/", 1)[-1])
    if event.audio:
        try:
            refs = _event_media(event.audio)
        except _READ_ERRORS:
            refs = ()
        for path in refs[:12]:
            if cancel and cancel.is_set():
                raise InterruptedError()
            try:
                pcm = _decode_media(stamp, path)
            except _READ_ERRORS:
                continue
            if len(pcm):
                wav = io.BytesIO()
                with wave.open(wav, "wb") as stream:
                    stream.setparams((pcm.shape[1], 2, 48000, 0, "NONE", ""))
                    stream.writeframes(pcm[:round(event.duration * 48000)].clip(-32768, 32767).astype("<i2").tobytes())
                audio = wav.getvalue()
                break
        if not audio:
            missing.append("音效")
    return PreparedEvent(event, textures, tuple(emitters), glitch, audio, tuple(missing))


def clear_cache():
    component_index.cache_clear()
    _defaults.cache_clear()
    _filenames.cache_clear()
    _rows_by_id.cache_clear()
    _weapon_records.cache_clear()
    events_for_skin.cache_clear()
