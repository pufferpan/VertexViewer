"""Read and preview sprite-based Cascade tracks from game animation assets."""
import math
import struct
from functools import lru_cache
from pathlib import PurePosixPath

import numpy as np

from core import loader
from core.action_audio import objects, read_package
from core.game_text import asset_path
from core.uasset import Reader
from core.sockets import fr_matrix

UE_TO_VIEW = np.array([[0, .01, 0], [0, 0, .01], [-.01, 0, 0]])


def _particle_keys(raw, package, ticks_per_second):
    reader = Reader(bytes.fromhex(raw['_raw']), names=package.names, package=package)
    if tuple(reader.fname() for _ in range(2)) != ('Times', 'ArrayProperty'):
        raise ValueError('无法读取粒子时间轴')
    reader.i32()
    reader.i32()
    if reader.fname() != 'StructProperty' or reader.u8():
        raise ValueError('不支持的粒子时间属性')
    count = reader.i32()
    if not 0 < count <= 2048:
        raise ValueError('无效的粒子关键帧数量')
    if tuple(reader.fname() for _ in range(2)) != ('Times', 'StructProperty'):
        raise ValueError('无法定位粒子关键帧')
    if reader.i32() != count*4:
        raise ValueError('不支持的关键帧大小')
    reader.i32()
    if reader.fname() != 'FrameNumber':
        raise ValueError('无法确认粒子关键帧类型')
    reader.guid()
    if reader.u8():
        reader.guid()
    times = [reader.i32()/ticks_per_second for _ in range(count)]
    values = package.read_properties(reader).get('Values', ())
    if len(values) != count or any(value not in (0, 1, 2) for value in values):
        raise ValueError('不支持的粒子开关格式')
    return list(zip(times, values))


def _sections(tracks, objects, kind, field='Sections'):
    for track in tracks:
        if track in objects and objects[track][0] == kind:
            for section in objects[track][1].get(field, ()):
                if section in objects:
                    yield objects[section][1]


def _sequence_events(path, body, duration):
    package = read_package(path)
    exports = {name: (kind, props) for name, kind, props in objects(package)}
    if not any(kind == 'MovieSceneSkeletalAnimationSection' and
               asset_path(props.get('Params', {}).get('Animation')) == body
               for kind, props in exports.values()):
        return []
    scene = next((props for kind, props in exports.values() if kind == 'MovieScene'), {})
    rate = scene.get('TickResolution', {})
    fps = rate.get('Numerator', 0)/max(1, rate.get('Denominator', 1))
    if fps <= 0:
        return []
    bindings = {x['ObjectGuid']: x.get('Tracks', ()) for x in scene.get('ObjectBindings', ())}
    actors = {x['Guid']: x['ObjectTemplate'] for x in scene.get('Spawnables', ())}
    events = []
    for component in scene.get('Possessables', ()):
        key = component['Guid']
        tracks = bindings.get(key, ())
        particle_sections = list(_sections(tracks, exports, 'MovieSceneParticleTrack', 'ParticleSections'))
        if not particle_sections:
            continue
        parent = component.get('ParentGuid')
        actor_props = exports.get(actors.get(parent), ('', {}))[1]
        component_props = exports.get(actor_props.get('RootComponent'), ('', {}))[1]
        template = asset_path(component_props.get('Template'))
        if not template:
            continue
        attachment = next(_sections(bindings.get(parent, ()), exports, 'MovieScene3DAttachTrack',
                                    'ConstraintSections'), {})
        transform = next(_sections(bindings.get(parent, ()), exports, 'MovieScene3DTransformTrack'), {})
        offset = [channel.get('DefaultValue', 0) for channel in transform.get('Translation', ())]
        angles = [channel.get('DefaultValue', 0) for channel in transform.get('Rotation', ())]
        rotation = fr_matrix([angles[1], angles[2], angles[0]]) if len(angles) == 3 else np.eye(3)
        for section in particle_sections:
            start = None
            for time, value in _particle_keys(section['ParticleKeys'], package, fps):
                if value == 0:
                    start = time
                elif value == 1 and start is not None:
                    events.append((template, attachment.get('AttachSocketName'), offset, rotation, start, time))
                    start = None
                elif value == 2:
                    events.append((template, attachment.get('AttachSocketName'), offset, rotation, time, time))
            if start is not None:
                events.append((template, attachment.get('AttachSocketName'), offset, rotation, start, duration))
    return events


def _curve(spec, time, size, default):
    table = spec.get('Table', {})
    values = table.get('Values', ())
    stride = int(table.get('EntryStride', {}).get('value', size))
    if not values or stride < size or len(values) % stride:
        return np.asarray(default, float)
    keys = np.asarray(values, float).reshape(-1, stride)
    index = np.clip((time-float(table.get('TimeBias', 0)))*float(table.get('TimeScale', 0)), 0, len(keys)-1)
    first = int(index)
    return (keys[first]*(1-index+first)+keys[min(first+1, len(keys)-1)]*(index-first))[:size]


def _range(spec, size, default):
    table = spec.get('Table', {})
    values = table.get('Values', ())
    if len(values) >= size*2 and table.get('SubEntryStride', {}).get('value') == size:
        return np.asarray(values[:size]), np.asarray(values[size:size*2])
    value = _curve(spec, 0, size, default)
    return value, value


@lru_cache(maxsize=12)
def _texture(installation, path):
    from core.texture import load_texture_from_path
    texture = load_texture_from_path(path, loader.read_entry, loader.oodle())
    if texture.rgba is None:
        raise ValueError('粒子贴图无法读取')
    rgba = np.array(texture.rgba, dtype=np.uint8, copy=True)
    if rgba[..., 3].min() == 255:
        rgba[..., 3] = rgba[..., 0]
    return rgba


@lru_cache(maxsize=16)
def _emitters(installation, path):
    records = {name: (kind, props) for name, kind, props in objects(read_package(path))}
    system = next((props for kind, props in records.values() if kind == 'ParticleSystem'), {})
    result = []
    for key in system.get('Emitters', ()):
        kind, emitter = records.get(key, ('', {}))
        lods = emitter.get('LODLevels', ())
        if kind != 'ParticleSpriteEmitter' or not lods:
            continue
        level = records[lods[0]][1]
        required = records[level['RequiredModule']][1]
        texture = asset_path(required.get('CutoutTexture'))
        if not texture:
            material = asset_path(required.get('Material'))
            if material:
                matt = list(objects(read_package(material)))
                refs = [asset_path(value.get('ParameterValue')) for _, _, props in matt
                        for value in props.get('TextureParameterValues', ())
                        if isinstance(value, dict)]
                refs = [ref for ref in refs if ref]
                texture = refs[0] if len(refs) == 1 else ''
        if not texture:
            continue
        modules = {records[name][0]: records[name][1] for name in level.get('Modules', ()) if name in records}
        spawn = records.get(level.get('SpawnModule'), ('', {}))[1]
        if not spawn:
            continue
        try:
            image = _texture(installation, texture)
        except (OSError, ValueError, KeyError, RuntimeError):
            continue
        result.append(dict(texture=image, texture_key=texture,
                           grid=(max(1, int(required.get('SubImages_Horizontal', 1))),
                                 max(1, int(required.get('SubImages_Vertical', 1)))),
                           modules=modules, spawn=spawn, warm=float(system.get('WarmupTime', 0))))
    if not result:
        raise ValueError('该预览暂不支持此粒子渲染器或材质')
    return result


class Emitter:
    """Sample authored sprite distributions from a repeatable emission history."""
    def __init__(self, resolved, event):
        template, self.socket, offset, self.rotation, start, end = event
        self.start, self.end = start, end
        self.offset = UE_TO_VIEW @ np.asarray(offset if len(offset) == 3 else (0, 0, 0))
        self.texture, self.texture_key, self.grid = resolved['texture'], resolved['texture_key'], resolved['grid']
        module = resolved['modules'].get
        spawn = resolved['spawn']
        rng = np.random.default_rng(42)
        rate = min(180, max(0, _curve(spawn.get('Rate', {}), 0, 1, [0])[0]
                            *_curve(spawn.get('RateScale', {}), 0, 1, [1])[0]))
        births = np.arange(start-min(5, resolved['warm']), end, 1/rate) if rate > 0 else np.empty(0)
        bursts = [start+float(b.get('Time', 0)) for b in spawn.get('BurstList', ())
                  for _ in range(min(300, max(0, int(b.get('Count', 0)))))]
        self.births = np.sort(np.concatenate((births, bursts)))[:8192]
        count = len(self.births)

        def random_values(kind, key, default):
            lo, hi = _range(module(kind, {}).get(key, {}), len(default), default)
            return rng.uniform(np.minimum(lo, hi), np.maximum(lo, hi), (count, len(default)))

        self.life = np.maximum(.001, random_values('ParticleModuleLifetime', 'Lifetime', [1])[:, 0])
        self.size = random_values('ParticleModuleSize', 'StartSize', [12, 12, 0])[:, :2]*.01
        self.velocity = random_values('ParticleModuleVelocity', 'StartVelocity', [0, 0, 0])
        self.spin = random_values('ParticleModuleRotation', 'StartRotation', [0])[:, 0]
        self.spin_rate = random_values('ParticleModuleRotationRate', 'StartRotationRate', [0])[:, 0]
        self.acceleration = _curve(module('ParticleModuleAcceleration', {}).get('Acceleration', {}), 0, 3, [0, 0, 0])
        location = module('ParticleModuleLocationPrimitiveCylinder', {})
        radius = _curve(location.get('StartRadius', {}), 0, 1, [0])[0]
        angle = rng.uniform(0, 2*math.pi, count)
        radius = radius*np.sqrt(rng.random(count))
        self.location = np.column_stack((radius*np.cos(angle), radius*np.sin(angle), np.zeros(count)))
        self.growth = module('ParticleModuleSizeMultiplyLife', {}).get('LifeMultiplier', {})
        color = module('ParticleModuleColorOverLife', {})
        self.alpha = color.get('AlphaOverLife', {})
        self.color = color.get('ColorOverLife', {})
        self.frame = module('ParticleModuleSubUV', {}).get('SubImageIndex', {})
        self.movie = module('ParticleModuleSubUVMovie', {})
        self.drag = module('ParticleModuleAccelerationDrag', {}).get('DragCoefficientRaw', {})

    def sample(self, seconds, anchor):
        if anchor is None or seconds < self.start:
            return None
        age = seconds-self.births
        active = np.flatnonzero((age >= 0) & (age < self.life))[-256:]
        if not len(active):
            return None
        ages = age[active]
        normalized = ages/self.life[active]
        drag = np.asarray([_curve(self.drag, t, 1, [0])[0] for t in normalized])
        travel = np.divide(-np.expm1(-drag*ages), drag, out=ages.copy(), where=drag > 1e-6)
        motion = self.location[active]+self.velocity[active]*travel[:, None]
        motion += .5*self.acceleration*(ages*travel)[:, None]
        # Offsets and emitter motion are expressed in socket space.
        position = motion @ (UE_TO_VIEW @ self.rotation).T + self.offset
        position = position @ anchor[:3, :3].T + anchor[:3, 3]
        growth = np.asarray([_curve(self.growth, t, 2, [1, 1]) for t in normalized])
        size = self.size[active]*growth
        alpha = np.asarray([_curve(self.alpha, t, 1, [1])[0] for t in normalized])
        color = np.asarray([_curve(self.color, t, 3, [1, 1, 1]) for t in normalized])
        frames = np.asarray([_curve(self.frame, t, 1, [0])[0] for t in normalized])
        if self.movie:
            play_time = seconds-self.start if self.movie.get('bUseEmitterTime') else ages
            frames += np.asarray(play_time)*_curve(self.movie.get('FrameRate', {}), 0, 1, [0])[0]
        spin = (self.spin[active]+ages*self.spin_rate[active])*2*math.pi
        return (self.texture_key, self.texture, self.grid, position, size, spin, frames, color, alpha)


def load_action_effects(path, entries, duration):
    events, notes = [], []
    for notify, entry in entries:
        ref = asset_path(entry.get('PSTemplate') or entry.get('ParticleSystem') or entry.get('Template'))
        if ref:
            start = max(0, float(notify.get('LinkValue', 0)))
            end = start+float(notify.get('Duration', 0))
            events.append((ref, entry.get('SocketName'), entry.get('LocationOffset', ()), np.eye(3), start, end))
        elif entry.get('NiagaraSystem') or entry.get('TimedNiagaraEffect'):
            notes.append('此动作包含 Niagara 轨道，当前预览仅支持 Cascade 精灵')
    stem = PurePosixPath(path).stem.casefold()
    variants = {stem+'_hd.uasset'}
    if stem.startswith('emote_all_'):
        variants.add(stem.replace('emote_all_', 'emote_all_f_', 1)+'_hd.uasset')
    for candidate in loader.index():
        if '/commercialperformance/' not in candidate.casefold():
            continue
        if candidate.rsplit('/', 1)[-1].casefold() not in variants:
            continue
        try:
            sequence = _sequence_events(candidate, path, duration)
            if sequence:
                events.extend(sequence)
                break
        except (OSError, ValueError, KeyError, TypeError, RuntimeError, struct.error) as exc:
            notes.append('粒子时间轴读取失败：'+str(exc))
    emitters = []
    for event in events:
        try:
            emitters.extend(Emitter(data, event) for data in _emitters(loader.PAK_DIR, event[0]))
        except (OSError, ValueError, KeyError, TypeError, RuntimeError) as exc:
            notes.append(event[0].rsplit('/', 1)[-1]+'：'+str(exc))
    return emitters, notes
