"""Pair authored body/item tracks and attach the item to its animated hand joint."""
from copy import copy, deepcopy
from dataclasses import replace
from pathlib import PurePosixPath
import re
from functools import lru_cache

import numpy as np

from core.inspection import (SkinPlayer, decode_animation, related_animations,
                             sample_pose, world_matrices)
from core.types import Mesh, ModelBundle


@lru_cache(maxsize=96)
def native_sockets(game_dir,path):
    from core import loader,uasset
    ua=loader.read_entry(path);sibling=loader.siblings(path).get('uexp')
    pkg=uasset.Package(ua,loader.read_entry(sibling) if sibling else None,None,path)
    return [pkg.read_properties(pkg.export_reader(e)) for e in pkg.exports
            if pkg.export_class(e)=='SkeletalMeshSocket']


def camera_mount(mesh_path,clip):
    from core import loader
    from core.sockets import fr_matrix
    bones={n.casefold():i for i,n in enumerate(clip.bones)}
    for path in (mesh_path,mesh_path[:-7]+'_Skeleton.uasset'):
        try:
            for socket in native_sockets(loader.PAK_DIR,path):
                bone=bones.get(str(socket.get('BoneName','')).casefold())
                if str(socket.get('SocketName','')).casefold()=='fppcamera' and bone is not None:
                    matrix=np.eye(4);matrix[:3,:3]=fr_matrix(socket.get('RelativeRotation',(0,0,0)))
                    matrix[:3,3]=socket.get('RelativeLocation',(0,0,0))
                    return dict(bone=bone,local=matrix)
        except (OSError,KeyError,ValueError):pass
    bone=bones.get('camera_joint')
    if bone is not None:
        # Character animation authoring faces +Y; FPPCamera normally declares
        # this exact 90-degree camera socket on Camera_Joint.
        matrix=np.eye(4);matrix[:3,:3]=fr_matrix((0,90,0))
        return dict(bone=bone,local=matrix)
    return None


def action_key(path):
    # UI duplicate numbers are import variants, not different body actions.
    stem=PurePosixPath(path).stem.casefold()
    return re.sub(r'(?:_\d+)?_ui$', '', stem)


def melee_action_key(path):
    key = re.sub(r'(?:_weapon|_?w)$', '', action_key(path))
    return key.replace('_1p_', '_')


def is_melee_hand(meta):
    skeleton = (meta or {}).get('skeleton', '')
    return '/characters/' in skeleton and skeleton.endswith('_1p_skeleton')


def held_knife_clip(mesh, body):
    """A rigidly held blade inherits the hand socket for the body clip's duration."""
    from core.inspection import Clip
    if mesh.reference_pose is None or body.duration <= 0:
        raise ValueError('缺少刀体绑定姿势或手臂动作')
    pose = np.asarray(mesh.reference_pose, np.float32)
    return Clip(body.name, body.fps, list(mesh.lods[0].bones), list(mesh.bone_parents),
                pose, np.broadcast_to(pose, (len(body.poses), *pose.shape)))


def _paired_duration(item, hand, melee):
    # Named knife tracks can include a blade-only tail (Observer has 64 extra
    # frames). Preserve both original rates and hold the last hand pose there.
    if melee and 0 <= item - hand <= min(1.5, item*.1):
        return True
    return abs(hand-item) <= max(.04, item*.015)


def _melee_base(path, clip, index, cancel):
    """Restore self-referenced local deltas onto the matching knife's idle grip."""
    from core import loader, uasset
    from core.inspection import _multiply_quaternions
    blobs = loader.load_blobs(path)
    pkg = uasset.Package(blobs['uasset'], blobs.get('uexp'), None, path)
    export = next((e for e in pkg.exports if pkg.export_class(e) == 'AnimSequence'), None)
    if export is None:
        return None
    props = pkg.read_properties(pkg.export_reader(export))
    def enum(key):
        field = props.get(key)
        return field.get('value', '') if isinstance(field, dict) else field
    if (enum('AdditiveAnimType') != 'AAT_LocalSpaceBase' or enum('RefPoseType') != 'ABPT_AnimFrame'
            or str(props.get('RefPoseSeq', '')).casefold() != PurePosixPath(path).stem.casefold()):
        return None
    anchor = int(props.get('RefFrameIndex', 0))
    if not 0 <= anchor < len(clip.poses):
        return None
    prefix = re.split(r'_inspect', path[:-7], flags=re.I)[0]
    for stem in dict.fromkeys([prefix+'_Pose', prefix+'_Idle_Pose']):
        idle = loader.resolve_asset(stem.rsplit('/', 1)[-1], str(PurePosixPath(path).parent))
        if not idle or PurePosixPath(idle).parent != PurePosixPath(path).parent:
            continue
        if (index.metadata(idle) or {}).get('skeleton') != index.metadata(path)['skeleton']:
            continue
        base = next((c for c in decode_animation(idle, cancel) if not c.additive and
                     c.bones == clip.bones and c.parents == clip.parents), None)
        if base is None:
            continue
        ref, grip = clip.poses[anchor], base.poses[0]
        poses = clip.poses.copy()
        inverse = ref[:, :4].copy()
        inverse[:, :3] *= -1
        q = _multiply_quaternions(poses[..., :4], _multiply_quaternions(inverse, grip[:, :4]))
        poses[..., :4] = q / np.maximum(np.linalg.norm(q, axis=-1, keepdims=True), 1e-8)
        poses[..., 4:7] += grip[:, 4:7] - ref[:, 4:7]
        poses[..., 7:] = (1 + poses[..., 7:]) / np.maximum(1 + ref[:, 7:], 1e-6) * grip[:, 7:]
        return replace(clip, poses=poses, additive=False)
    return None


def companion_candidates(model_path, animation, index):
    """Exact action identity only; timing and rig are checked before decoding."""
    from core import loader
    melee = 'knife' in PurePosixPath(model_path).stem.casefold() and 'inspect' in action_key(animation)
    if melee and is_melee_hand(index.metadata(animation)):
        return [animation]
    identity = melee_action_key if melee else action_key
    key=identity(animation)
    nearby={r[0] for r in related_animations(model_path,index.catalog)}
    candidates=set(nearby)
    # Shared gun body tracks live outside the receiver directory. Some are
    # absent from the legacy class catalog, but are present in the actual pak.
    if melee:
        from core.inspection import _group_prefix
        candidates.update(index._weapon_action_candidates(_group_prefix(model_path)))
    elif '/models/weapons/' in model_path.casefold():
        for p in loader.index():
            low=p.casefold()
            if low.endswith('.uasset') and '/models/weapons/guns/' in low:
                if action_key(p)==key: candidates.add(p)
    meta=index.metadata(animation)
    if not meta: return []
    out=[]
    for p in sorted(candidates):
        if p==animation or identity(p)!=key: continue
        m=index.metadata(p)
        if (not m or m['duration']<=0 or m['skeleton']==meta['skeleton']
                or not m['skeleton'].endswith('_1p_skeleton')): continue
        # Different-length Start/Loop/End or magazine variants cannot be paired.
        if not _paired_duration(meta['duration'], m['duration'], melee): continue
        out.append(p)
    return sorted(out,key=lambda p:(p not in nearby,p))


def load_companion(record, model_path, index, cancel, bundles=None):
    from core import loader
    from core.prop_inspection import for_action
    result=dict(record,hands_checked=True,hands=None)
    bundles=bundles if bundles is not None else {}
    failures=[]
    prop = for_action(model_path, record['animation'])
    paths = companion_candidates(model_path,record['animation'],index)
    if prop and prop.hands and prop.action.casefold() == record['animation'].casefold():
        paths = list(dict.fromkeys([prop.hands, *paths]))
    for path in paths:
        if cancel.is_set(): raise InterruptedError()
        try:
            skeleton=index.metadata(path)['skeleton']
            # The skeleton's own first-person mesh gives the authored hand rig;
            # never substitute a whole third-person character or a random skin.
            asset=skeleton.removesuffix('_skeleton')
            mesh_path=next((p for p,c in index.catalog.items() if c=='SkeletalMesh'
                            and ('/game/'+p.split('/Content/',1)[-1].removesuffix('.uasset')).casefold()==asset),None)
            if mesh_path is None:
                mesh_path = next((p for p in loader.index() if p.endswith('.uasset') and
                    ('/game/'+p.split('/Content/',1)[-1][:-7]).casefold() == asset), None)
            if mesh_path is None: continue
            clips=decode_animation(path,cancel)
            if 'knife' in PurePosixPath(model_path).stem.casefold():
                clips = [_melee_base(path, c, index, cancel) if c.additive else c for c in clips]
                clips = [c for c in clips if c is not None]
            if mesh_path not in bundles: bundles[mesh_path]=loader.load_model(mesh_path)
            bundle=bundles[mesh_path]
            paired=[]
            for item in record['clips']:
                matches=[c for c in clips if not c.additive and _paired_duration(item.duration,c.duration,
                         'knife' in PurePosixPath(model_path).stem.casefold())
                         and (len(clips)==len(record['clips'])==1 or action_key(c.name)==action_key(item.name))]
                if len(matches)!=1: paired.append(None); continue
                body=matches[0]
                SkinPlayer(bundle.mesh,body)
                mount = hand_mount(mesh_path, body, prop.socket if prop else '')
                paired.append(dict(clip=body, camera=camera_mount(mesh_path,body), **mount) if mount else None)
            if any(paired):
                from core.operator_hands import choices
                result['hands']=dict(bundle=bundle,path=mesh_path,animation=path,tracks=paired,
                                     operators=choices(loader.PAK_DIR))
                return result
        except InterruptedError: raise
        except Exception as exc: failures.append(str(exc).splitlines()[0])
    result['hands_note']='配套手臂加载失败：'+failures[0] if failures else '该动作没有可匹配的第一人称手臂资源'
    return result


def hand_mount(mesh_path, clip, socket_name):
    from core import loader
    from core.sockets import fr_matrix
    joints = {bone.casefold(): i for i, bone in enumerate(clip.bones)}
    key = socket_name.casefold()
    if key in joints:
        return dict(socket=joints[key], socket_local=np.eye(4) if key != 'b_ik_gun' else None)
    if key:
        for path in (mesh_path, mesh_path[:-7] + '_Skeleton.uasset'):
            try:
                sockets = native_sockets(loader.PAK_DIR, path)
            except (ValueError, KeyError, OSError):
                continue
            for socket in sockets:
                bone = joints.get(str(socket.get('BoneName', '')).casefold())
                if str(socket.get('SocketName', '')).casefold() == key and bone is not None:
                    local = np.eye(4)
                    local[:3, :3] = (fr_matrix(socket.get('RelativeRotation', (0,0,0)))
                                     @ np.diag(socket.get('RelativeScale', (1,1,1))))
                    local[:3, 3] = socket.get('RelativeLocation', (0,0,0))
                    return dict(socket=bone, socket_local=local)
    for name in ('b_ik_gun', 'weapon_righthand_joint', 'weapon_lefthand_joint'):
        if name in joints:
            return dict(socket=joints[name])
    return None


def item_mount_offset(mesh, track=None):
    """Convert the item's authored root reference frame into the hand socket frame.

    UE reference skeletons put the root first. Its bind rotation is already
    represented by the body socket; applying it again turns some props sideways.
    Keep child bone offsets and animation untouched, and derive this from the
    actual item rig rather than applying a fixed rotation to every item.
    """
    if track is not None and track.get('socket_local') is not None:
        return track['socket_local']
    return np.linalg.inv(world_matrices(mesh.reference_pose,mesh.bone_parents)[0])


class InspectionScene:
    """Private deforming meshes; immutable sources also feed the GLB exporter."""
    def __init__(self, bundle, clip, hands=None, track=None,*,show_hands=True):
        self.source=bundle
        self.bundle=copy(bundle); self.bundle.mesh=deepcopy(bundle.mesh)
        self.item=SkinPlayer(self.bundle.mesh,clip)
        self.gpu_skinning = False
        self.skin_matrices = None
        self.clip=clip
        self.hands_source=hands if show_hands else None
        self.track=track
        self._mount_offset=item_mount_offset(bundle.mesh, track) if track is not None else None
        self.body=None
        self._body_world=None
        self.display=self.bundle
        if hands is not None and track is not None and show_hands:
            from core.gunsmith import merge
            self.hands=copy(hands); self.hands.mesh=deepcopy(hands.mesh)
            self.body=SkinPlayer(self.hands.mesh,track['clip'])
            lod,materials=merge([(self.bundle.mesh.lods[0],bundle.materials),
                                 (self.hands.mesh.lods[0],hands.materials)])
            self.display=ModelBundle(mesh=Mesh(name=bundle.mesh.name,lods=[lod],
                                     preview_environment=bundle.mesh.preview_environment),materials=materials,
                                     textures=bundle.textures+hands.textures)
        self.sample(0)

    def sample(self, seconds):
        if self.track is None:
            if self.gpu_skinning:
                self.skin_matrices = self.item.matrices_at(seconds)
            else:
                self.item.sample(seconds)
            return
        body_clip=self.track['clip']
        world=world_matrices(sample_pose(body_clip,seconds),body_clip.parents)
        self._body_world=world
        transform=self.item.basis @ world[self.track['socket']] @ self._mount_offset @ self.item.inverse_basis
        if self.gpu_skinning:
            blade = (transform @ self.item.matrices_at(seconds)).astype(np.float32)
            self.skin_matrices = np.concatenate((blade, self.body.matrices_at(seconds))) if self.body else blade
            return
        self.item.sample(seconds)
        if self.body is not None:self.body.sample(seconds)
        item=self.bundle.mesh.lods[0]
        item.positions=item.positions @ transform[:3,:3].T+transform[:3,3]
        item.normals=item.normals @ np.linalg.inv(transform[:3,:3])
        item.normals/=np.maximum(np.linalg.norm(item.normals,axis=1,keepdims=True),1e-9)
        if item.tangents is not None:
            item.tangents[:,:3]=item.tangents[:,:3] @ transform[:3,:3].T
        if self.body is None:return
        body=self.hands.mesh.lods[0]
        target=self.display.mesh.lods[0]
        n=item.vertex_count
        target.positions[:n]=item.positions;target.positions[n:]=body.positions
        target.normals[:n]=item.normals;target.normals[n:]=body.normals
        if item.tangents is not None: target.tangents[:n]=item.tangents
        if body.tangents is not None: target.tangents[n:]=body.tangents

    def enable_gpu_skinning(self):
        lod = self.display.mesh.lods[0]
        players = [self.item, self.body] if self.body else [self.item]
        parts = [player.mesh.lods[0] for player in players]
        width = max(p.bone_weights.shape[1] for p in parts)
        if width > 8:
            return False
        self.gpu_skinning = True
        lod.positions = np.concatenate([p.original_positions for p in players])
        lod.normals = np.concatenate([p.original_normals for p in players])
        if self.body:
            indices, weights, tangents = [], [], []
            offset = 0
            for player, part in zip(players, parts):
                pad = ((0,0),(0,width-part.bone_weights.shape[1]))
                indices.append(np.pad(part.bone_indices.astype(np.int32) + offset, pad))
                weights.append(np.pad(part.bone_weights, pad))
                offset += len(player.bind_world)
                tangent = player.original_tangents
                if tangent is None:
                    tangent = np.zeros((part.vertex_count, 4), np.float32)
                    tangent[:,3] = 1.
                tangents.append(tangent)
            lod.bone_indices = np.concatenate(indices)
            lod.bone_weights = np.concatenate(weights)
            lod.tangents = np.concatenate(tangents)
        else:
            lod.tangents = None if self.item.original_tangents is None else self.item.original_tangents.copy()
        return True

    def camera_pose(self):
        mount=self.track.get('camera') if self.track else None
        if mount is None or self._body_world is None:return None
        world=self._body_world[mount['bone']] @ mount['local']
        basis=self.item.basis[:3,:3]
        eye=basis @ world[:3,3]
        forward=basis @ world[:3,0];forward/=np.linalg.norm(forward)
        up=basis @ world[:3,2];up/=np.linalg.norm(up)
        return eye,forward,up
