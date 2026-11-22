"""Character and game-configured items sharing a clock, sockets and GPU palette."""
from copy import copy, deepcopy
import os

import numpy as np
from core.inspection import Clip, SkinPlayer, local_matrices
from core.inspection_scene import InspectionScene, native_sockets
from core.types import Mesh, ModelBundle


def relative_matrix(value):
    value = value or {}
    rotation = value.get('Rotation', (0, 0, 0, 1))
    translation = value.get('Translation', (0, 0, 0))
    scale = value.get('Scale3D', (1, 1, 1))
    if len(rotation) != 4 or len(translation) != 3 or len(scale) != 3:
        raise ValueError('不支持的道具相对变换')
    return local_matrices(np.asarray([[*rotation, *translation, *scale]], np.float32))[0]


def resolve_socket(mesh, name):
    if not name or name == 'None':
        return None, np.eye(4)
    bones = {n.casefold(): i for i, n in enumerate(mesh.lods[0].bones)}
    if name.casefold() == 'camrea_root' and 'camrea_root' not in bones:
        name = 'Camera_Root'
    if name.casefold() in bones:
        return bones[name.casefold()], np.eye(4)
    from core import loader
    from core.action_props import ScenePackage
    from core.sockets import fr_matrix
    paths = [mesh.pak_path]
    blobs = loader.load_blobs(mesh.pak_path)
    package = ScenePackage(blobs['uasset'], blobs.get('uexp'), None, mesh.pak_path)
    for export in package.find_exports('SkeletalMesh'):
        props = package.read_properties(package.export_reader(export))
        path = loader.resolve_asset(str(props.get('Skeleton', '')), os.path.dirname(mesh.pak_path))
        if path:
            paths.append(path)
    for path in paths:
        for socket in native_sockets(loader.PAK_DIR, path):
            if str(socket.get('SocketName', '')).casefold() != name.casefold():
                continue
            joint = bones.get(str(socket.get('BoneName', '')).casefold())
            if joint is None:
                continue
            local = np.eye(4)
            local[:3, :3] = fr_matrix(socket.get('RelativeRotation', (0, 0, 0)))
            local[:3, :3] *= socket.get('RelativeScale', (1, 1, 1))
            local[:3, 3] = socket.get('RelativeLocation', (0, 0, 0))
            return joint, local
    raise ValueError('角色骨架中不存在道具挂点：'+name)


def visible_at(config, seconds, duration):
    start = max(0, float(config.get('TppVisibleTime', 0)))
    end = float(config.get('TppHiddenTime', 0))
    if end <= start:
        lifespan = float(config.get('LifeSpan', 0))
        end = start+lifespan if lifespan > 0 else duration+1
    return start <= seconds < end


class CharacterActionScene:
    def __init__(self, bundle, clip, props):
        from core.gunsmith import merge
        self.character = InspectionScene(bundle, clip)
        self.source, self.clip = bundle, clip
        self.bundle, self.item = self.character.bundle, self.character.item
        self.hands_source = self.track = self.body = None
        self.gpu_skinning = False
        self.skin_matrices = None
        self.props, self.notes = [], []
        bundles = [bundle]
        for record in props:
            try:
                config = record['config']
                socket = config.get('SocketNameTpp', config.get('SocketName'))
                parent = None
                if config.get('MeshToAttach', '').endswith('::SkillMesh'):
                    candidates = [i for i, prop in enumerate(self.props)
                                  if prop['config'].get('ItemUseOption', '').endswith('::SkillMesh')]
                    if len(candidates) == 1:
                        parent = candidates[0]
                    elif not candidates and str(socket).casefold() in ('camera_root', 'camrea_root') and record['clip'] is not None:
                        # Standalone animated skill model on the shared preview anchor.
                        pass
                    else:
                        raise ValueError('不能确定技能道具的底座挂点')
                owner = bundle if parent is None else self.props[parent]['source']
                joint, local = resolve_socket(owner.mesh, socket)
                if joint is not None and parent is None:
                    name = bundle.mesh.lods[0].bones[joint].casefold()
                    local = getattr(clip, 'attachment_frames', {}).get(name, np.eye(4)) @ local
                local = local @ relative_matrix(config.get('RelativeTransform'))
                source = record['bundle']
                prop_clip = record['clip']
                if prop_clip is None:
                    source = copy(source)
                    source.mesh = deepcopy(source.mesh)
                    lod = source.mesh.lods[0]
                    lod.bones = ['Root']
                    lod.bone_indices = np.zeros((lod.vertex_count, 1), np.uint16)
                    lod.bone_weights = np.ones((lod.vertex_count, 1), np.float32)
                    ref = np.asarray([[0, 0, 0, 1, 0, 0, 0, 1, 1, 1]], np.float32)
                    source.mesh.reference_pose, source.mesh.bone_parents = ref, [-1]
                    prop_clip = Clip(source.mesh.name, 1, ['Root'], [-1], ref, ref[None])
                mesh = deepcopy(source.mesh)
                player = SkinPlayer(mesh, prop_clip)
                self.props.append(dict(source=source, player=player, clip=prop_clip,
                                       joint=joint, local=local, config=config, parent=parent))
                bundles.append(source)
            except (ValueError, KeyError, IndexError, OSError) as exc:
                self.notes.append(str(exc))
        lod, materials = merge([(b.mesh.lods[0], b.materials) for b in bundles])
        influence_count = max(b.mesh.lods[0].bone_weights.shape[1] for b in bundles)
        weights, indices, bones, offset = [], [], [], 0
        for number, b in enumerate(bundles):
            part = b.mesh.lods[0]
            pad = influence_count-part.bone_weights.shape[1]
            weights.append(np.pad(part.bone_weights, ((0, 0), (0, pad))))
            indices.append(np.pad(part.bone_indices.astype(np.int32)+offset, ((0, 0), (0, pad))))
            bones.extend(f'{number}/{n}' for n in part.bones)
            offset += len(part.bones)
        lod.bones = bones
        lod.bone_indices = np.concatenate(indices)
        lod.bone_weights = np.concatenate(weights)
        textures = {t.pak_path or t.name: t for b in bundles for t in b.textures}
        self.display = ModelBundle(mesh=Mesh(name=bundle.mesh.name, lods=[lod],
                                            preview_environment=bundle.mesh.preview_environment),
                                   materials=materials, textures=list(textures.values()))
        self.rest_positions = lod.positions.copy()
        self.rest_normals = lod.normals.copy()
        self.rest_tangents = None if lod.tangents is None else lod.tangents.copy()
        self.sample(0)

    def enable_gpu_skinning(self):
        if self.display.mesh.lods[0].bone_weights.shape[1] > 8:
            return False
        self.gpu_skinning = True
        lod = self.display.mesh.lods[0]
        lod.positions, lod.normals = self.rest_positions.copy(), self.rest_normals.copy()
        lod.tangents = None if self.rest_tangents is None else self.rest_tangents.copy()
        return True

    def sample(self, seconds):
        body_palette = self.item.matrices_at(seconds)
        palette = [body_palette]
        lod = self.display.mesh.lods[0]
        if not self.gpu_skinning:
            self.item.sample(seconds)
            body = self.item.mesh.lods[0]
            n = body.vertex_count
            lod.positions[:n], lod.normals[:n] = body.positions, body.normals
            if lod.tangents is not None and body.tangents is not None:
                lod.tangents[:n] = body.tangents
        else:
            n = self.item.mesh.lods[0].vertex_count
        for prop in self.props:
            parent = self.props[prop['parent']] if prop['parent'] is not None else None
            owner = parent['player'] if parent is not None else self.item
            joint = np.eye(4) if prop['joint'] is None else owner.world[prop['joint']]
            anchor = owner.basis @ joint @ prop['local'] @ owner.inverse_basis
            if parent is not None:
                anchor = parent['anchor'] @ anchor
            visible = visible_at(prop['config'], seconds, self.clip.duration)
            if parent is not None:
                visible = visible and parent['visible']
            prop['anchor'], prop['visible'] = anchor, visible
            player = prop['player']
            matrices = anchor @ player.matrices_at(seconds)
            palette.append(matrices.astype(np.float32) if visible else np.zeros_like(matrices, dtype=np.float32))
            count = player.mesh.lods[0].vertex_count
            if not self.gpu_skinning:
                player.sample(seconds)
                item = player.mesh.lods[0]
                lod.positions[n:n+count] = item.positions @ anchor[:3, :3].T+anchor[:3, 3] if visible else 0
                normals = item.normals @ anchor[:3, :3].T
                lod.normals[n:n+count] = normals/np.maximum(np.linalg.norm(normals, axis=1, keepdims=True), 1e-9)
                if lod.tangents is not None and item.tangents is not None:
                    lod.tangents[n:n+count, :3] = item.tangents[:, :3] @ anchor[:3, :3].T
                    lod.tangents[n:n+count, 3] = item.tangents[:, 3]
            n += count
        self.skin_matrices = np.concatenate(palette)

    def effect_anchor(self, socket):
        """Return the live transform of a named component socket in preview coordinates."""
        if not socket:
            return np.eye(4)
        for prop in self.props:
            joint = next((i for i, name in enumerate(prop['source'].mesh.lods[0].bones)
                          if name.casefold() == socket.casefold()), None)
            if joint is not None and prop['visible']:
                owner = prop['player']
                return prop['anchor'] @ owner.basis @ owner.world[joint] @ owner.inverse_basis
        joint = next((i for i, name in enumerate(self.source.mesh.lods[0].bones)
                      if name.casefold() == socket.casefold()), None)
        if joint is not None:
            return self.item.basis @ self.item.world[joint] @ self.item.inverse_basis
        return None

    def camera_pose(self):
        return None
