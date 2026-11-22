"""Read game-authored emote item associations, never directory-name guesses."""
import struct
from functools import lru_cache

from core.uasset import Package, RAW_STRUCTS, Reader


class ScenePackage(Package):
    """UE tagged struct arrays have one element-type header, not one per item."""
    def _read_value(self, reader, typ, size, info, depth):
        start = reader.pos
        if typ == 'SoftObjectProperty' and size >= 12:
            value = reader.fname()
            reader.fstring()
            return value
        if typ == 'StructProperty' and info.get('struct_name') == 'Transform' and size > 48:
            return self.read_properties(reader, depth+1)
        if typ == 'ArrayProperty' and info.get('inner_type') == 'StructProperty' and size >= 53:
            count = reader.i32()
            reader.fname()
            if reader.fname() == 'StructProperty':
                payload_size, _ = reader.i32(), reader.i32()
                name = reader.fname()
                reader.guid()
                if reader.u8():
                    reader.guid()
                if not 0 <= count <= 100000 or reader.pos+payload_size > start+size:
                    raise ValueError('Invalid scene struct array')
                end = reader.end
                reader.end = min(end, start+size)
                try:
                    if name in RAW_STRUCTS and count:
                        stride = payload_size//count
                        return [self._read_raw_struct(reader, name, stride) for _ in range(count)]
                    return [self.read_properties(reader, depth+1) for _ in range(count)]
                finally:
                    reader.end = end
            reader.seek(start)
        if typ in ('MulticastSparseDelegateProperty', 'MulticastInlineDelegateProperty',
                   'MulticastDelegateProperty', 'DelegateProperty'):
            return {'_raw': reader.take(size).hex()}
        return super()._read_value(reader, typ, size, info, depth)


@lru_cache(maxsize=2)
def _resource_rows(game, stamp):
    from core import loader
    from core.sockets import _export_rows, _name
    from core.game_text import asset_path
    path = next((p for p in loader.index() if p.endswith('/ResourceCommercializationTable.uasset')), '')
    if not path:
        return None, {}, b'', []
    blobs = loader.load_blobs(path)
    package = ScenePackage(blobs['uasset'], blobs.get('uexp'), None, path)
    rows, data, names = _export_rows(path)
    matches = {}
    for row_id, props in rows:
        for name, typ, _, _, offset, size in props:
            if name in ('TPPDef', 'TPPDefFemale', 'TPPProneDef', 'TPPProneDefFemale') and typ == 'SoftObjectProperty' and size >= 12:
                ref = asset_path(_name(names, *struct.unpack_from('<ii', data, offset)))
                if ref:
                    match = (row_id, props, name.startswith('TPPProne'))
                    if match not in matches.setdefault(ref, []):
                        matches[ref].append(match)
    return package, matches, data, names


@lru_cache(maxsize=256)
def avatar_ids(game, model):
    from core import loader
    from core.sockets import _export_rows
    from core.game_text import row_asset_refs, character_variant
    path = next((p for p in loader.index() if p.endswith('/CharacterAvatarData.uasset')), '')
    if not path:
        return set()
    rows, data, names = _export_rows(path)
    variant = character_variant(model)
    return {row for row, props in rows if any(field == 'MeshPath' and character_variant(ref) == variant
                                            for field, ref in row_asset_refs(data, props, names))}


def item_configs(animation):
    """Exact body-animation -> resource row -> Items, including timing/socket."""
    from core import loader
    from core import cnnames
    from core.game_text import installation_stamp
    return _item_configs(animation, _resource_rows(loader.PAK_DIR, installation_stamp()), cnnames)


def _item_configs(animation, resource, cnnames):
    package, matches, data, names = resource
    candidates = matches.get(animation, [])
    if len(candidates) > 1:
        preferred = cnnames.lookup(animation).get('row')
        selected = [row for row in candidates if row[0] == preferred]
        if len(selected) != 1:
            raise ValueError('该动作对应多个不同的道具配置，无法自动确定。')
        candidates = selected
    if not candidates:
        return []
    if len(candidates) != 1:
        raise ValueError('该动作对应多个不同的道具配置，无法自动确定。')
    row_id, props, prone = candidates[0]
    for field, typ, _, _, offset, size in props:
        if field == 'Items' and typ == 'ArrayProperty':
            reader = Reader(data, offset, names, package, end=offset+size)
            items = package._read_value(reader, typ, size, {'inner_type': 'StructProperty'}, 0)
            items = [dict(item, resource_id=row_id) for item in items]
            if prone:
                for item in items:
                    if item.get('ItemTppProneAnim') not in (None, 'None'):
                        item['ItemTppAnim'] = item['ItemTppProneAnim']
                    start = item.get('TppProneVisibleTime', 0)
                    end = item.get('TppProneHiddenTime', 0)
                    if end > start:
                        item['TppVisibleTime'], item['TppHiddenTime'] = start, end
            return items
    return []


def skill_action_paths():
    from core import loader, cnnames
    from core.game_text import installation_stamp
    resource = _resource_rows(loader.PAK_DIR, installation_stamp())
    result = []
    for animation in resource[1]:
        try:
            items = _item_configs(animation, resource, cnnames)
        except ValueError:
            continue
        if any(item.get('ItemUseOption', '').endswith('::SkillMesh') for item in items):
            result.append(animation)
    return result


def load_action_props(animation, model, cancel=None):
    from core import loader
    from core.game_text import asset_path
    from core.inspection import decode_animation, SkinPlayer
    result, notes = [], []
    items = item_configs(animation)
    # A skill base must be loaded before attachments referencing the skill mesh.
    items.sort(key=lambda item: not item.get('ItemUseOption', '').endswith('::SkillMesh'))
    for item in items:
        if cancel and cancel.is_set():
            raise InterruptedError('已取消道具加载')
        allowed, excluded = set(map(str, item.get('AvatarID', []))), set(map(str, item.get('ExcludedAvatarID', [])))
        if allowed or excluded:
            identities = avatar_ids(loader.PAK_DIR, model)
            if (allowed and not allowed.intersection(identities)) or excluded.intersection(identities):
                continue
        path = asset_path(item.get('ItemTppMesh', ''))
        if not path:
            continue
        try:
            target = str(item.get('MeshToAttach', '')).split('::')[-1]
            if target not in ('CharacterMesh', 'SkillMesh'):
                raise ValueError('该道具需要未加载的技能或武器挂载组件')
            bundle = loader.load_model(path)
            if bundle.mesh is None or not bundle.mesh.lods:
                raise ValueError('道具模型无法读取')
            anim_path = asset_path(item.get('ItemTppAnim', ''))
            clip = None
            if anim_path:
                clips = decode_animation(anim_path, cancel)
                compatible = []
                for candidate in clips:
                    try:
                        SkinPlayer(bundle.mesh, candidate)
                        compatible.append(candidate)
                    except (ValueError, IndexError):
                        pass
                if len(compatible) != 1:
                    raise ValueError('无法确定道具的独立骨骼轨道')
                clip = compatible[0]
            elif bundle.mesh.lods[0].bone_weights is not None:
                # A skeletal item without a clip is intentionally held in bind pose.
                from core.inspection import Clip
                import numpy as np
                mesh = bundle.mesh
                clip = Clip(mesh.name, 1, list(mesh.lods[0].bones), list(mesh.bone_parents),
                            mesh.reference_pose, np.asarray([mesh.reference_pose]))
            result.append(dict(bundle=bundle, clip=clip, config=item, animation=anim_path))
        except InterruptedError:
            raise
        except Exception as exc:
            notes.append(path.rsplit('/', 1)[-1]+'：'+str(exc))
    return result, notes
