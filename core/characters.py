"""Character assembly, emote discovery and explicit bone-name retargeting."""
from copy import copy
from pathlib import PurePosixPath
import re
from functools import lru_cache

import numpy as np

from core import loader, cnnames
from core.inspection import SkinPlayer, retarget_local_pose, world_matrices


def is_character(path):
    low = path.casefold()
    return any(p in low for p in ('/characters/hero/', '/characters_hd/hero_hd/',
                                  '/charappear/')) and not any(p in low for p in (
        '/commercialperformance/', '/militaryprop/', '/animation/', '/textures/', '/materials/'))


def character_models():
    paths = [p for p in loader.index() if p.endswith('.uasset') and is_character(p)
             and re.search(r'_(?:body|upper|lower)(?:_(?:3p|ui))?(?:_hd)?\.uasset$', p, re.I)
             and not PurePosixPath(p).stem.startswith(('ABP_', 'MI_', 'M_Anim'))
             and (loader.catalog().get(p) == 'SkeletalMesh' or
                  (p not in loader.catalog() and _skeletal_asset(loader.PAK_DIR, p)))]
    # Prefer the third-person rig used by the actual game emotes.
    return sorted(paths, key=lambda p: ('_body_3p_hd.' not in p.casefold(),
                                       '_body_' not in p.casefold(), p.casefold()))


@lru_cache(maxsize=512)
def _skeletal_asset(installation, path):
    """The static catalog may lag the installed game; inspect its real header."""
    from tools.mini_upk import Upk
    try:
        package = Upk(loader.read_entry(path))
        return any(package.class_name_of(e) == 'SkeletalMesh' for e in package.exports)
    except (ValueError, IndexError, OSError, RuntimeError):
        return False


def _counterpart(path):
    stem = PurePosixPath(path).stem
    candidates = []
    for a, b in (('_Body_', '_Face_'), ('_Upper_', '_Lower_'), ('_Upper_', '_Face_'), ('_Face_', '_Body_')):
        if a.casefold() in stem.casefold():
            name = re.sub(re.escape(a), b, stem, flags=re.I)
            candidates.append(str(PurePosixPath(path).parent / (name+'.uasset')))
            if b == '_Face_':
                candidates.append(str(PurePosixPath(path).parent / (name.replace('_3P', '_UI')+'.uasset')))
    idx = loader.index()
    chosen = {}
    for p in dict.fromkeys(candidates):
        if p in idx:
            part = 'face' if '_face_' in p.casefold() else 'body'
            chosen.setdefault(part, p)
    return list(chosen.values())


def _additional_sections(part, primary, adding_body):
    """Keep missing pieces of a counterpart without drawing two sets of eyes or skin."""
    lod = part.mesh.lods[0]
    main = primary.mesh.lods[0]
    occupied = {}
    for sec in main.sections:
        if sec.material_path and sec.num_triangles:
            ids = main.indices[sec.first_index:sec.first_index + 3 * sec.num_triangles]
            verts = main.positions[ids]
            occupied.setdefault(sec.material_path, []).append((verts.min(0), verts.max(0)))
    ranges, sections = [], []
    cursor = 0
    for sec in lod.sections:
        ids = lod.indices[sec.first_index:sec.first_index + 3 * sec.num_triangles].reshape(-1, 3)
        if sec.material_path in occupied:
            if not adding_body:
                continue
            # The selected UI face is authoritative. A body section can share
            # its skin or hair atlas while extending well below the face.
            centers = lod.positions[ids].mean(axis=1)
            covered = np.zeros(len(ids), dtype=bool)
            for lower, upper in occupied[sec.material_path]:
                covered |= ((centers >= lower-.007) & (centers <= upper+.007)).all(axis=1)
            ids = ids[~covered]
        if ids.size:
            section = copy(sec)
            section.first_index, section.num_triangles = cursor, len(ids)
            cursor += ids.size
            ranges.append(ids.reshape(-1))
            sections.append(section)
    if not ranges:
        return None
    if cursor == lod.indices.size:
        return part
    compact = copy(lod)
    vertices, indices = np.unique(np.concatenate(ranges), return_inverse=True)
    compact.indices, compact.sections = indices.astype(np.uint32), sections
    for name in ('positions', 'normals', 'tangents', 'uvs', 'uv_sets', 'bone_indices', 'bone_weights'):
        attr = getattr(lod, name)
        if attr is not None:
            setattr(compact, name, attr[vertices])
    for sec in sections:
        span = compact.indices[sec.first_index:sec.first_index + 3 * sec.num_triangles]
        sec.first_vertex = int(span.min())
        sec.num_vertices = int(span.max()) - sec.first_vertex + 1
    extra = copy(part)
    extra.mesh = copy(part.mesh)
    extra.mesh.lods = [compact]
    return extra


def assemble(path, source=None, cancel=None):
    from core.gunsmith import merge
    from core.types import Mesh, ModelBundle
    source = source or loader.load_model(path)
    if source.mesh is None or not source.mesh.lods or source.mesh.reference_pose is None:
        raise ValueError('请选择带骨骼的角色身体模型。')
    bundles = [source]
    for p in _counterpart(path):
        if cancel and cancel.is_set():
            raise InterruptedError('已取消角色加载')
        # Some 3P bodies already contain the complete head, eyeballs and hair.
        # A UI face with the same section materials is an alternate mesh at
        # another detail level. Drawing both causes flicker and double brows.
        adding_face = '_face_' in PurePosixPath(p).stem.casefold()
        adding_body = '_face_' in PurePosixPath(path).stem.casefold()
        if adding_face:
            candidate = loader.load_mesh(p)
            if candidate is not None and candidate.lods:
                parts = {s.material_path for s in candidate.lods[0].sections}
                present = {s.material_path for s in source.mesh.lods[0].sections}
                if parts and all(parts) and parts <= present:
                    continue
        b = loader.load_model(p)
        if b.mesh is not None and b.mesh.lods and b.mesh.reference_pose is not None:
            if adding_face or adding_body:
                b = _additional_sections(b, source, adding_body)
            if b is not None:
                bundles.append(b)
    # Union local bone hierarchies in parent-first order; weights follow names.
    bones, parents, refs, lookup = [], [], [], {}
    for b in bundles:
        mesh = b.mesh
        for i, name in enumerate(mesh.lods[0].bones):
            key = name.casefold()
            parent = mesh.bone_parents[i]
            parent_key = mesh.lods[0].bones[parent].casefold() if parent >= 0 else None
            if key in lookup:
                existing = parents[lookup[key]]
                old_parent = bones[existing].casefold() if existing >= 0 else None
                if old_parent != parent_key:
                    raise ValueError('角色部件的骨骼层级不一致，无法自动拼装。')
                continue
            lookup[key] = len(bones)
            bones.append(name)
            parents.append(lookup[parent_key] if parent_key is not None else -1)
            refs.append(mesh.reference_pose[i])
    lod, materials = merge([(b.mesh.lods[0], b.materials) for b in bundles])
    weights, indices = [], []
    influences = max(b.mesh.lods[0].bone_weights.shape[1] for b in bundles)
    for b in bundles:
        part = b.mesh.lods[0]
        mapping = np.array([lookup[n.casefold()] for n in part.bones], np.int32)
        pad = influences-part.bone_weights.shape[1]
        weights.append(np.pad(part.bone_weights, ((0, 0), (0, pad))))
        indices.append(np.pad(mapping[part.bone_indices], ((0, 0), (0, pad))))
    lod.bones = bones
    lod.bone_weights = np.concatenate(weights)
    lod.bone_indices = np.concatenate(indices)
    mesh = Mesh(name=source.mesh.name, pak_path=path, source_format='SkeletalMesh',
                lods=[lod], bone_parents=parents, reference_pose=np.asarray(refs, np.float32),
                preview_environment=source.mesh.preview_environment)
    textures = {t.pak_path or t.name: t for b in bundles for t in b.textures}
    result = ModelBundle(mesh=mesh, materials=materials, textures=list(textures.values()),
                         display_name=source.display_name, display_name_cn=source.display_name_cn)
    result.character_parts = [b.mesh.pak_path for b in bundles]
    result.display_name_cn = cnnames.character_name(path) or result.display_name_cn
    return result


def retarget_clip(mesh, clip):
    """Keep unmapped facial/hair bones local to their animated parent.

    This makes the full character exportable without dropping face influences.
    Bind-relative translations preserve each character's original proportions.
    """
    if clip.additive:
        raise ValueError('该动作需要游戏中的叠加基础姿势，暂不能独立播放。')
    lookup = {n.casefold(): i for i, n in enumerate(clip.bones)}
    required = ('hips', 'spine', 'head', 'leftarm', 'rightarm')
    if not all(n in lookup for n in required):
        raise ValueError('该片段是面部或道具动画，没有完整的角色动作骨骼。')
    target = {n.casefold() for n in mesh.lods[0].bones}
    if not all(n in target for n in required):
        raise ValueError('动作与角色骨架不兼容。')
    result = retarget_local_pose(mesh, clip)
    # Item transforms are authored in the animation skeleton's socket axes.
    # HD mesh rigs can use different bind axes even for the same bone name.
    target_world = world_matrices(result.reference, mesh.bone_parents)
    original_world = world_matrices(clip.reference, clip.parents)
    result.attachment_frames = {}
    for i, name in enumerate(mesh.lods[0].bones):
        j = lookup.get(name.casefold())
        if j is not None:
            correction = np.eye(4)
            a, b = target_world[i, :3, :3], original_world[j, :3, :3]
            a = a/np.maximum(np.linalg.norm(a, axis=0), 1e-9)
            b = b/np.maximum(np.linalg.norm(b, axis=0), 1e-9)
            correction[:3, :3] = np.linalg.solve(a, b)
            result.attachment_frames[name.casefold()] = correction
    SkinPlayer(mesh, result)
    return result


def character_actions():
    from core.game_text import read_cache
    from core.action_props import skill_action_paths
    official = read_cache().get('map', {})
    catalog = loader.catalog()
    idx = loader.index()
    paths = set(p for p, c in catalog.items() if c in ('AnimSequence', 'AnimMontage', 'AnimComposite')
                and '/commercialperformance/' in p.casefold())
    paths.update(p for p, rec in official.items() if p in idx and
                 (rec.get('prop', '').casefold().startswith('tpp') or
                  '/commercialperformance/' in p.casefold()))
    try:
        skills = set(skill_action_paths())
    except (OSError, RuntimeError, ValueError):
        skills = set()
    paths.update(skills & idx.keys())
    rows = []
    for path in paths:
        low = path.casefold()
        if any(p in low for p in ('/face/', '_face', '/1p/', '_1p.', '/props/', '/pro/', '/prop/', '/ui/', '_props.', '_pro.')):
            continue
        record = official.get(path, {})
        kind = catalog.get(path)
        if kind not in ('AnimSequence', 'AnimMontage', 'AnimComposite'):
            if not _animation_asset(loader.PAK_DIR, path):
                continue
            kind = 'AnimSequence'
        label = record.get('cn') or (cnnames.resolve_cn(path) if path in skills else '') or PurePosixPath(path).stem
        if path in skills:
            pose = PurePosixPath(path).stem.rsplit('_', 1)[-1].casefold()
            label += {'stand': ' · 站姿', 'prone': ' · 卧姿'}.get(pose, '')
        rows.append((path, label, kind, '', ''))
    # Prefer game-labelled sequences over duplicate montages.
    return sorted(rows, key=lambda r: (r[0] not in official, r[2] != 'AnimSequence', r[1], r[0]))


@lru_cache(maxsize=1024)
def _animation_asset(installation, path):
    from tools.mini_upk import Upk
    try:
        package = Upk(loader.read_entry(path))
        return any(e.outer_index == 0 and package.class_name_of(e) in
                   ('AnimSequence', 'AnimMontage', 'AnimComposite') for e in package.exports)
    except (ValueError, IndexError, OSError, RuntimeError):
        return False
