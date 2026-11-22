"""Player-facing inventory and skin names from the installed game's Chinese tables."""
from collections import defaultdict
from functools import lru_cache

from core import game_text, items, loader, sockets
from tools.ustbin import parse_ustbin


@lru_cache(maxsize=1)
def _texts():
    root = items.PREFIX
    index = loader.index()
    tables = {}
    for name in ('LOC_GameItem', 'LOC_CommonItemAssets_Weapon', 'LOC_WeaponSkinDataTable'):
        path = f'{root}StringTables/STForDataTable/Common/Base/{name}.ustbin'
        if path in index:
            namespace, rows = parse_ustbin(loader.read_entry(path))
            if namespace == name:
                tables[name] = dict(rows)
    # Rows can point to another item's text. M4A1's receiver, for example,
    # uses the Name key of the complete weapon. Preserve that exact reference.
    path = root + 'R13N/Common/Base/DataTables/GameItem.uasset'
    terms = tables.setdefault('LOC_GameItem', {})
    if path in index:
        rows, data, names = sockets._export_rows(path)
        for row, props in rows:
            for field, kind, _, _, offset, size in props:
                if kind != 'TextProperty' or field not in ('Name', 'ShortName'):
                    continue
                namespace, key, source = game_text.text_reference(data, offset, size, names)
                value = tables.get(namespace, {}).get(key) or source
                if value:
                    terms[f'{row}_{field}'] = value
    return game_text.TextResolver(tables)


@lru_cache(maxsize=8192)
def item_name(item):
    key = f'{item}_Name'
    texts = _texts()
    if key in texts.tables['LOC_GameItem']:
        label = texts.resolve('LOC_GameItem', key)
        if label:
            return label
    if key in texts.tables.get('LOC_CommonItemAssets_Weapon', {}):
        return texts.resolve('LOC_CommonItemAssets_Weapon', key)
    return ''


def skin_name(item, weapon, namespace, key, source):
    texts = _texts()
    table = namespace or 'LOC_WeaponSkinDataTable'
    key = key or f'{item}_SkinName'
    if key in texts.tables.get(table, {}) or source:
        label = texts.resolve(table, key, source)
        if label:
            return label
    label = item_name(item)
    owner = item_name(weapon)
    return label.removeprefix(owner + '-') if owner else label


@lru_cache(maxsize=1)
def _mesh_names():
    from core.weapon_skins import part_identity
    from core import presets
    paths = {}
    identities = defaultdict(set)
    for path, owners in items.mesh_item_index():
        identity = part_identity(path)
        if len(owners) > 1 and identity.startswith('rec_'):
            owners = [owner for owner in owners if presets.presets_of_item(owner)] or owners
        labels = {item_name(owner) for owner in owners}
        # An unidentified second owner cannot establish a shared label.
        if len(labels) == 1:
            paths[path] = next(iter(labels))
        if identity:
            identities[identity].update(labels)
    return paths, {key: next(iter(labels)) for key, labels in identities.items()
                   if len(labels) == 1}


def model_name(path, item=0):
    from core.weapon_skins import part_identity
    if item:
        label = item_name(item)
        if label:
            return label
    by_path, by_identity = _mesh_names()
    key = sockets.asset_key(path)
    if key in by_path:
        return by_path[key]
    return by_identity.get(part_identity(path), '')


def part_choices(rows):
    """Let callers retain the item identity when multiple parts use one mesh."""
    for path, label, slot, gun, kind in rows:
        choices = {}
        for item in items.items_of_mesh(path):
            name = item_name(item)
            if name:
                choices.setdefault(name, item)
        if choices:
            for name, item in choices.items():
                yield path, name, slot, gun, kind, item
        else:
            yield path, label, slot, gun, kind, 0


def clear_cache():
    _texts.cache_clear()
    item_name.cache_clear()
    _mesh_names.cache_clear()
