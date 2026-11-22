"""Installed weapon skins joined by item, appearance and blueprint IDs."""
from dataclasses import dataclass
from functools import lru_cache
import struct

from core import loader, sockets
from core.action_props import ScenePackage
from core.game_text import asset_path, text_reference
from core.uasset import Reader, UnexpectedEnd


@dataclass(frozen=True)
class SkinRecord:
    item: int
    appearance: int
    blueprint: int
    name: str
    brick: int


@dataclass(frozen=True)
class PartAppearance:
    mesh: str
    materials: tuple
    extras: tuple = ()


def _rows(filename):
    path = next((path for path in loader.index() if path.endswith('/'+filename)), '')
    if not path:
        return '', [], b'', ()
    rows, data, names = sockets._export_rows(path)
    return path, rows, data, names


def _field(properties, name):
    return next(((offset, length) for key, _, _, _, offset, length in properties if key == name), (0, 0))


def _number(data, properties, field):
    offset, length = _field(properties, field)
    return int.from_bytes(data[offset:offset+length], 'little') if length in (4, 8) else 0


def _name(data, names, properties, field):
    offset, length = _field(properties, field)
    return sockets._name(names, *struct.unpack_from('<ii', data, offset)) if length == 8 else ''


@lru_cache(maxsize=1)
def skin_icon_models():
    """The skin item's own inventory icon names the weapon and a skinned component."""
    _, rows, data, names = _rows('CommonItemAssets_Weapon.uasset')
    models = {}
    for row, props in rows:
        offset, size = _field(props, 'ItemIconPath')
        if not row.isdecimal() or size != 12:
            continue
        path = sockets._name(names, *struct.unpack_from('<ii', data, offset))
        stem = path.rsplit('/', 1)[-1].split('.')[0].casefold()
        fields = stem.removesuffix('_commerical').split('_', 2)
        if len(fields) == 3 and fields[0] == row and fields[1].isdecimal():
            models[int(row)] = (int(fields[1]), fields[2])
    return models


@lru_cache(maxsize=1)
def skin_records():
    from core.weapon_names import skin_name
    _, policies, policy_data, policy_names = _rows('WeaponSkinPakPolicy.uasset')
    labels = {row: _name(policy_data, policy_names, properties, 'SubCategory')
              for row, properties in policies}
    _, rows, data, names = _rows('WeaponSkinDataTable.uasset')
    records = {}
    for row, props in rows:
        weapon = _number(data, props, 'BaseWeaponId')
        appearance = _number(data, props, 'DefaultSkinApperaranceId')
        if not weapon or not appearance or not row.isdecimal():
            continue
        offset, length = _field(props, 'SkinName')
        namespace, key, source = text_reference(data, offset, length, names)
        label = skin_name(int(row), weapon, namespace, key, source) or labels.get(row, '')
        if label == 'None':
            label = ''
        record = SkinRecord(int(row), appearance, _number(data, props, 'BlueprintId'),
                            label, _number(data, props, 'MandelBrickID'))
        extra_offset, extra_size = _field(props, 'ExtraSkinApperaranceId')
        variants = []
        if extra_size >= 4 and (extra_size-4) % 8 == 0:
            count, = struct.unpack_from('<I', data, extra_offset)
            if count*8 == extra_size-4:
                variants = list(struct.unpack_from(f'<{count}Q', data, extra_offset+4))
        records.setdefault(weapon, []).append((record, tuple(variants)))
    return records


@lru_cache(maxsize=1)
def _appearance_rows():
    path, rows, data, names = _rows('WeaponSkinAppearanceTable.uasset')
    if not path:
        return None, b'', (), {}
    blobs = loader.load_blobs(path)
    package = ScenePackage(blobs['uasset'], blobs.get('uexp'), None, path)
    return package, data, names, {int(row): _field(props, 'PartConfigsMap')
                                  for row, props in rows if row.isdecimal()}


def _mesh_reference(value, names):
    if isinstance(value, dict):
        raw = bytes.fromhex(value.get('_raw', ''))
        value = sockets._name(names, *struct.unpack_from('<ii', raw)) if len(raw) == 12 else ''
    return asset_path(value)


@lru_cache(maxsize=512)
def part_appearances(appearance):
    package, data, names, rows = _appearance_rows()
    offset, length = rows.get(appearance, (0, 0))
    if length < 8:
        return {}
    reader = Reader(data, offset, names, package, end=offset+length)
    removed, count = reader.i32(), reader.i32()
    if removed or not 0 <= count <= 2000:
        return {}
    result = {}
    try:
        for _ in range(count):
            item = reader.u64()
            props = package.read_properties(reader)
            path = _mesh_reference(props.get('MeshPath3P'), names)
            overrides = props.get('MaterialOverridesFor3P' if props.get('b3PUseIndependentMaterial')
                                  else 'MaterialOverrides', ())
            bindings = []
            for override in overrides:
                material = _mesh_reference(override.get('MaterialPath'), names)
                if material:
                    bindings.append((int(override.get('SectionIndex', 0)),
                                     str(override.get('MaterialSlot', '')) if override.get('bUseNameSlot') else '',
                                     material))
            extras = tuple((int(extra.get("ItemId", 0)), extra.get("SocketName", ""))
                           for extra in props.get("ExtraModels", ()) if isinstance(extra, dict)
                           and not extra.get("bUIExclude"))
            if path or bindings or extras:
                result[item] = PartAppearance(path, tuple(bindings), extras)
    except (ValueError, RuntimeError, IndexError, TypeError, UnexpectedEnd, struct.error):
        return {}
    return result


@lru_cache(maxsize=512)
def meshes(appearance):
    return {item: config.mesh for item, config in part_appearances(appearance).items() if config.mesh}


def clear_cache():
    skin_icon_models.cache_clear()
    skin_records.cache_clear()
    _appearance_rows.cache_clear()
    meshes.cache_clear()
    part_appearances.cache_clear()
    extra_models.cache_clear()


@lru_cache(maxsize=1)
def extra_models():
    """Index authored accessory rules by the owning receiver or part item."""
    path, rows, data, names = _rows('WeaponExtraModelTable.uasset')
    if not path:
        return {}
    blobs = loader.load_blobs(path)
    package = ScenePackage(blobs['uasset'], blobs.get('uexp'), None, path)
    result = {}
    for _, props in rows:
        owner = _number(data, props, 'RecId')
        if not owner or not props or props[0][:2] != ('ItemId', 'UInt64Property'):
            continue
        offset = props[0][4]
        # First tag is ItemId (UInt64Property), with no property GUID.
        if data[offset-1]:
            continue
        reader = Reader(data, offset-25, names, package)
        try:
            rule = package.read_properties(reader)
        except (ValueError, IndexError, UnexpectedEnd, struct.error):
            continue
        result.setdefault(owner, []).append(rule)
    return result
