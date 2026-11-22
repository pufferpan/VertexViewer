"""Static glTF 2.0 (GLB) for a single model, keeping its skeleton and skin weights.

OBJ cannot carry bones; this writer emits the same reflected-metre rig that the
animation exporter uses, but with the bind pose only, so Blender/UE can pose the
asset afterwards instead of getting a frozen triangle soup.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import struct
import tempfile

import numpy as np

from core.inspection import world_matrices
from core.types import Material, Section
from exporters.animation_glb import _Document, gl_pose


def has_bone_hierarchy(mesh, lod_index=0) -> bool:
    if mesh is None or not mesh.lods:
        return False
    count = len(getattr(mesh.lods[lod_index], "bones", []))
    return (count > 0 and np.shape(getattr(mesh, "bone_parents", None)) == (count,)
            and np.shape(getattr(mesh, "reference_pose", None)) == (count, 10))


def skeleton_available(mesh, lod_index=0) -> bool:
    """True when this mesh can be exported as a skinned model."""
    if not has_bone_hierarchy(mesh, lod_index):
        return False
    lod = mesh.lods[lod_index]
    shape = np.shape(lod.bone_weights)
    return (len(shape) == 2 and shape[0] == lod.vertex_count and shape[1] > 0
            and np.shape(lod.bone_indices) == shape)


def export_static_glb(bundle, path, *, lod_index: int = 0, png_compression: int = 6,
                      include_skin: bool = True, skeleton_only: bool = False):
    """Write geometry + materials + skin into one .glb; returns a summary dict."""
    mesh = bundle.mesh
    if mesh is None or not mesh.lods:
        raise ValueError("模型没有可导出的网格")
    lod_index = max(0, min(lod_index, len(mesh.lods) - 1))
    lod = mesh.lods[lod_index]
    writer = _Document(png_compression=png_compression)
    doc = writer.doc
    basis = np.array([[0, .01, 0, 0], [0, 0, .01, 0], [-.01, 0, 0, 0], [0, 0, 0, 1]], float)
    inverse_basis = np.linalg.inv(basis)

    has_rig = (skeleton_only or include_skin) and has_bone_hierarchy(mesh, lod_index)
    if skeleton_only and not has_rig:
        raise ValueError("当前模型没有可导出的原始骨骼层级")
    skeleton = has_rig and not skeleton_only and skeleton_available(mesh, lod_index)
    skin_index = None
    if has_rig:
        armature = len(doc["nodes"])
        doc["nodes"].append(dict(name=mesh.name + "_Armature"))
        first = len(doc["nodes"])
        bones = list(lod.bones)
        parents = mesh.bone_parents
        poses = gl_pose(mesh.reference_pose)
        roots = []
        for index, name in enumerate(bones):
            pose = poses[index]
            doc["nodes"].append(dict(name=str(name), rotation=pose[:4].tolist(),
                                     translation=pose[4:7].tolist(), scale=pose[7:10].tolist()))
        for index, parent in enumerate(parents):
            if 0 <= parent < len(bones):
                doc["nodes"][first + parent].setdefault("children", []).append(first + index)
            else:
                roots.append(first + index)
        doc["nodes"][armature]["children"] = roots
        doc["scenes"][0]["nodes"].append(armature)
        world = world_matrices(mesh.reference_pose, mesh.bone_parents)
        inverse_bind = basis @ np.linalg.inv(world) @ inverse_basis
        doc["skins"].append(dict(name=mesh.name, skeleton=roots[0] if len(roots) == 1 else armature,
                                 joints=list(range(first, first + len(bones))),
                                 inverseBindMatrices=writer.accessor(
                                     inverse_bind.transpose(0, 2, 1).astype("<f4").reshape(-1, 16), "MAT4")))
        if skeleton:
            skin_index = len(doc["skins"]) - 1

    if not skeleton_only:
        _add_geometry(writer, bundle, lod, skin_index)
    path = _save(writer, path)
    return dict(path=str(path), bytes=path.stat().st_size,
                vertices=0 if skeleton_only else int(lod.vertex_count),
                triangles=0 if skeleton_only else int(lod.triangle_count),
                bones=len(lod.bones) if has_rig else 0,
                materials=len(doc.get("materials", [])), skinned=bool(skeleton))


def _add_geometry(writer, bundle, lod, skin_index):
    mesh = bundle.mesh
    doc = writer.doc

    attributes = dict(POSITION=writer.accessor(lod.positions.astype("<f4"), "VEC3", 34962, True),
                      NORMAL=writer.accessor(lod.normals.astype("<f4"), "VEC3", 34962))
    if lod.uvs is not None:
        attributes["TEXCOORD_0"] = writer.accessor(lod.uvs.astype("<f4"), "VEC2", 34962)
    if lod.tangents is not None:
        tangent = lod.tangents.astype("<f4").copy()
        tangent[:, :3] -= lod.normals * np.sum(tangent[:, :3] * lod.normals, axis=1, keepdims=True)
        length = np.linalg.norm(tangent[:, :3], axis=1, keepdims=True)
        if np.all(length > 1e-8):
            tangent[:, :3] /= length
            tangent[:, 3] = np.where(tangent[:, 3] < 0, -1, 1)
            attributes["TANGENT"] = writer.accessor(tangent, "VEC4", 34962)

    if skin_index is not None:
        weights = np.asarray(lod.bone_weights, np.float32)
        joints = np.asarray(lod.bone_indices, np.int32)
        valid = np.isfinite(weights) & (weights > 0) & (joints >= 0) & (joints < len(lod.bones))
        weights = np.where(valid, weights, 0)
        joints = np.where(valid, joints, 0)
        empty = ~weights.any(axis=1)
        weights[empty, 0] = 1.0
        joints[empty, 0] = 0
        weights /= weights.sum(axis=1, keepdims=True)
        for slot, start in enumerate(range(0, weights.shape[1], 4)):
            w = weights[:, start:start + 4]
            j = joints[:, start:start + 4]
            if w.shape[1] < 4:
                pad = 4 - w.shape[1]
                w = np.pad(w, ((0, 0), (0, pad)))
                j = np.pad(j, ((0, 0), (0, pad)))
            j = np.where(w > 0, j, 0)
            attributes["JOINTS_" + str(slot)] = writer.accessor(np.maximum(j, 0).astype("<u2"), "VEC4", 34962)
            attributes["WEIGHTS_" + str(slot)] = writer.accessor(w.astype("<f4"), "VEC4", 34962)

    by_path = {m.pak_path: m for m in bundle.materials}
    primitives = []
    sections = lod.sections or [Section(num_triangles=lod.triangle_count)]
    for index, section in enumerate(sections):
        indices = writer.triangles(lod, section)
        if indices is None:
            continue
        material = by_path.get(section.material_path) or (bundle.materials[min(index, len(bundle.materials) - 1)]
                                                          if bundle.materials else Material(name="Default"))
        primitives.append(writer.primitive(attributes, indices, material, bundle.textures, lod, section))
    if not primitives:
        raise ValueError("模型没有可导出的三角面")
    doc["meshes"].append(dict(name=mesh.name, primitives=primitives))
    node = dict(name=mesh.name, mesh=len(doc["meshes"]) - 1,
                extras=dict(source=mesh.pak_path, skeleton=skin_index is not None))
    if skin_index is not None:
        node["skin"] = skin_index
    doc["nodes"].append(node)
    doc["scenes"][0]["nodes"].append(len(doc["nodes"]) - 1)


def _save(writer, path):
    doc = writer.doc
    from exporters.surface_animation import animate
    animate(writer)
    doc["buffers"] = [dict(byteLength=len(writer.data))]
    for key in ("meshes", "materials", "images", "textures", "skins", "animations"):
        if not doc[key]:
            doc.pop(key)
    metadata = json.dumps(doc, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode("utf-8")
    metadata += b" " * (-len(metadata) % 4)
    writer.data.extend(b"\0" * (-len(writer.data) % 4))

    path = Path(path).resolve()
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(dir=path.parent, prefix=".static-", suffix=".tmp", delete=False) as handle:
            temporary = handle.name
            handle.write(struct.pack("<III", 0x46546C67, 2, 12 + 8 + len(metadata) + 8 + len(writer.data)))
            handle.write(struct.pack("<II", len(metadata), 0x4E4F534A))
            handle.write(metadata)
            handle.write(struct.pack("<II", len(writer.data), 0x004E4942))
            handle.write(writer.data)
        os.replace(temporary, path)
        temporary = None
    finally:
        if temporary:
            os.unlink(temporary)
    return path
