"""Self-contained glTF 2.0 skeletal animation, including the animated hand socket."""
from io import BytesIO
import json
import os
from pathlib import Path
import struct
import tempfile

import numpy as np
from PIL import Image

from core.inspection import SkinPlayer, world_matrices
from core.inspection_scene import item_mount_offset
from core.surface_maps import normal_uses_xy, packed_layout, packed_nrm


def gl_pose(pose):
    """Conjugate UE local TRS into the same reflected metre basis as geometry."""
    p=np.asarray(pose,dtype=np.float32)
    out=p.copy()
    out[...,:4]=p[..., [1,2,0,3]]*[-1,-1,1,1]
    out[...,:4]/=np.maximum(np.linalg.norm(out[...,:4],axis=-1,keepdims=True),1e-12)
    out[...,4:7]=p[..., [5,6,4]]*[.01,.01,-.01]
    out[...,7:10]=p[..., [8,9,7]]
    return out


class _Document:
    def __init__(self, *, png_compression=6):
        self.png_compression = png_compression
        self.data=bytearray()
        self.doc=dict(asset=dict(version='2.0',generator='VertexViewer'),scene=0,
                      scenes=[dict(nodes=[])],nodes=[],meshes=[],skins=[],animations=[],
                      accessors=[],bufferViews=[],materials=[],images=[],textures=[])
        self.textures={}
        self.surface_tracks=[]
        self.material_indices={}
        self.atlas_uvs={}

    def blob(self,raw,target=None):
        self.data.extend(b'\0'*(-len(self.data)%4))
        view=dict(buffer=0,byteOffset=len(self.data),byteLength=len(raw))
        if target is not None: view['target']=target
        self.data.extend(raw);self.doc['bufferViews'].append(view)
        return len(self.doc['bufferViews'])-1

    def accessor(self,array,kind,target=None,bounds=False):
        a=np.ascontiguousarray(array)
        component={('f',4):5126,('u',2):5123,('u',4):5125}[(a.dtype.kind,a.dtype.itemsize)]
        item=dict(bufferView=self.blob(a.tobytes(),target),componentType=component,
                  count=len(a),type=kind)
        if bounds:
            item['min']=np.min(a,axis=0).reshape(-1).tolist()
            item['max']=np.max(a,axis=0).reshape(-1).tolist()
        self.doc['accessors'].append(item)
        return len(self.doc['accessors'])-1

    @staticmethod
    def _texture_asset(path, textures):
        if not path:
            return None
        exact = next((t for t in textures if t.pak_path == path and t.rgba is not None), None)
        if exact is not None:
            return exact
        # The loader gives generated roughness/AO maps a name but no pak path.
        matches = {id(t): t for t in textures if not t.pak_path and t.name == path and t.rgba is not None}
        return next(iter(matches.values())) if len(matches) == 1 else None

    def texture(self, path, textures, role='color', metallic=0.0):
        texture = self._texture_asset(path, textures)
        if texture is None:
            return None
        key = (id(texture), role, metallic)
        if key in self.textures: return self.textures[key]
        rgba=np.asarray(texture.rgba,np.uint8)
        if role == 'mra':
            rgba = rgba[:, :, [2, 1, 0]]
        elif role == 'rma':
            rgba = rgba[:, :, [2, 0, 1]]
        elif role == 'nrm_orm':
            packed = np.empty(rgba.shape[:2] + (3,), dtype=np.uint8)
            packed[..., 0] = rgba[..., 3]
            packed[..., 1] = rgba[..., 2]
            packed[..., 2] = round(255 * metallic)
            rgba = packed
        elif role in ('normal', 'normal_xy'):
            rgba = rgba[..., :3]
            if role == 'normal_xy' or normal_uses_xy(path, texture.source_format):
                rgba = rgba.copy()
                xy = rgba[..., :2].astype(np.float32) / 127.5 - 1
                rgba[..., 2] = np.rint((np.sqrt(np.maximum(1 - np.sum(xy * xy, axis=2), 0)) * .5 + .5) * 255)
        elif role in ('opaque_color', 'orm'):
            rgba = rgba[..., :3]
        if role in ('color', 'opaque_color') and not texture.srgb:
            # glTF samples color images as sRGB, including a linear UE source.
            levels = np.arange(256, dtype=np.float32) / 255
            encoded = np.where(levels <= .0031308, 12.92 * levels, 1.055 * levels ** (1 / 2.4) - .055)
            srgb = np.rint(np.clip(encoded, 0, 1) * 255).astype(np.uint8)
            rgba = rgba.copy()
            rgba[..., :3] = srgb[rgba[..., :3]]
        out=BytesIO();Image.fromarray(rgba).save(out,format='PNG',compress_level=self.png_compression)
        name = texture.name + '_ORM' if role == 'nrm_orm' else texture.name
        self.doc['images'].append(dict(name=name,bufferView=self.blob(out.getvalue()),mimeType='image/png'))
        self.doc['textures'].append(dict(source=len(self.doc['images'])-1))
        self.textures[key]=len(self.doc['textures'])-1
        return self.textures[key]

    def material(self,material,textures,lod=None,section=None):
        effect = material.weapon_effect
        # Projected scans depend on the geometry of this particular section.
        key = (id(material), id(textures), id(section) if effect and effect.mode == 6 else None)
        if key in self.material_indices:
            return self.material_indices[key]
        pbr=dict(baseColorFactor=list(material.base_color),metallicFactor=float(np.clip(material.metallic,0,1)),
                 roughnessFactor=float(np.clip(material.roughness,0,1)))
        blend=material.blend_mode.casefold()
        base_path = material.surface_base_texture or material.base_color_texture
        base=self.texture(base_path,textures,'opaque_color' if blend == 'opaque' else 'color')
        if base is not None:pbr['baseColorTexture']=dict(index=base)
        item=dict(name=material.name,pbrMetallicRoughness=pbr,doubleSided=material.two_sided,
                  extras=dict(source=material.pak_path))
        packed_normal = packed_nrm(material.normal_texture)
        normal_xy = normal_uses_xy(material.normal_texture)
        normal=self.texture(material.normal_texture,textures,'normal_xy' if normal_xy else 'normal')
        if normal is not None: item['normalTexture']=dict(index=normal)
        path = material.surface_mra_texture or material.orm_texture
        role = 'mra' if material.surface_mra_texture else packed_layout(material, path)
        orm=self.texture(path,textures,role)
        if orm is None and packed_normal and normal is not None:
            orm = self.texture(material.normal_texture, textures, 'nrm_orm', pbr['metallicFactor'])
        if orm is not None:
            pbr.update(metallicRoughnessTexture=dict(index=orm),metallicFactor=1.0,roughnessFactor=1.0)
            item['occlusionTexture']=dict(index=orm)
        emission_color = [max(float(c), 0.0) for c in material.emissive]
        strength = max(emission_color, default=0.0)
        if strength > 0.0:
            emission = self.texture(material.emissive_texture, textures)
            if emission is not None:
                item['emissiveTexture'] = dict(index=emission)
            item['emissiveFactor'] = [c / max(strength, 1.0) for c in emission_color]
            if strength > 1.0:
                item['extensions'] = {'KHR_materials_emissive_strength': {'emissiveStrength': strength}}
                used = self.doc.setdefault('extensionsUsed', [])
                if 'KHR_materials_emissive_strength' not in used:
                    used.append('KHR_materials_emissive_strength')
        if blend=='masked': item.update(alphaMode='MASK',alphaCutoff=float(material.alpha_cutoff))
        elif blend in ('translucent','additive','alpha','alphacomposite'): item['alphaMode']='BLEND'
        if material.weapon_effect is not None and lod is not None and section is not None:
            from exporters.surface_animation import bake
            bake(self, item, material, textures, lod, section)
        self.doc['materials'].append(item)
        self.material_indices[key] = len(self.doc['materials'])-1
        return len(self.doc['materials'])-1

    def primitive(self, attributes, indices, mat, textures, lod, section):
        material = self.material(mat, textures, lod, section)
        emission = self.doc['materials'][material].get('emissiveTexture', {})
        if emission.get('texCoord') == 1:
            # Opening-frame UVs also work in importers without texture transforms.
            transform = emission['extensions']['KHR_texture_transform']
            key = (id(lod), tuple(transform['scale']), tuple(transform['offset']))
            if key not in self.atlas_uvs:
                uv = lod.uvs * transform['scale'] + transform['offset']
                self.atlas_uvs[key] = self.accessor(uv.astype('<f4'), 'VEC2', 34962)
            attributes = dict(attributes, TEXCOORD_1=self.atlas_uvs[key])
        return dict(attributes=attributes, indices=indices, material=material)

    def triangles(self, lod, section):
        indices = np.asarray(lod.indices[section.first_index:
                             section.first_index + section.num_triangles * 3], '<u4')
        if not len(indices):
            return None
        if indices.max() >= lod.vertex_count:
            raise ValueError('模型包含越界三角面')
        if lod.normals is not None:
            # Some decoded meshes have clockwise faces in the exported basis.
            # Detect a reversed primitive from the authored vertex normals.
            triangles = indices.reshape(-1, 3)
            positions = lod.positions[triangles]
            face = np.cross(positions[:, 1] - positions[:, 0], positions[:, 2] - positions[:, 0])
            alignment = np.sum(face * lod.normals[triangles].mean(axis=1), axis=1)
            length = np.linalg.norm(face, axis=1)
            if not np.any(length > 0):
                return None
            reversed_faces = np.count_nonzero(alignment < -.25 * length)
            forward_faces = np.count_nonzero(alignment > .25 * length)
            if reversed_faces > 0 and reversed_faces >= 9 * forward_faces:
                indices = triangles[:, [0, 2, 1]].reshape(-1)
        return self.accessor(indices, 'SCALAR', 34963)

    def actor(self,bundle,clip,animation,parent=None):
        mesh=bundle.mesh;lod=mesh.lods[0]
        player=SkinPlayer(mesh,clip)  # Validate every weighted bone before writing.
        d=self.doc
        first=len(d['nodes'])
        refs=gl_pose(clip.reference)
        for i,name in enumerate(clip.bones):
            pose=refs[i]
            node=dict(name=name,rotation=pose[:4].tolist(),translation=pose[4:7].tolist(),scale=pose[7:10].tolist())
            d['nodes'].append(node)
        roots=[]
        for i,p in enumerate(clip.parents):
            if p>=0:d['nodes'][first+p].setdefault('children',[]).append(first+i)
            elif parent is None:roots.append(first+i)
            else:d['nodes'][parent].setdefault('children',[]).append(first+i)
        d['scenes'][0]['nodes'].extend(roots)
        basis=player.basis
        inv=np.linalg.inv(world_matrices(clip.reference,clip.parents))
        for i,mapping in enumerate(player.mapping):
            if mapping>=0: inv[mapping]=player.inverse_bind[i]
        inv=basis @ inv @ player.inverse_basis
        skin=dict(name=mesh.name,joints=list(range(first,first+len(clip.bones))),
                  inverseBindMatrices=self.accessor(inv.transpose(0,2,1).astype('<f4').reshape(-1,16),'MAT4'))
        d['skins'].append(skin)
        attributes=dict(POSITION=self.accessor(lod.positions.astype('<f4'),'VEC3',34962,True),
                        NORMAL=self.accessor(lod.normals.astype('<f4'),'VEC3',34962))
        if lod.uvs is not None:attributes['TEXCOORD_0']=self.accessor(lod.uvs.astype('<f4'),'VEC2',34962)
        if lod.tangents is not None:
            tangent=lod.tangents.astype('<f4').copy()
            tangent[:,:3]-=lod.normals*np.sum(tangent[:,:3]*lod.normals,axis=1,keepdims=True)
            length=np.linalg.norm(tangent[:,:3],axis=1,keepdims=True)
            if np.all(length>1e-8):
                tangent[:,:3]/=length
                tangent[:,3]=np.where(tangent[:,3]<0,-1,1)
                attributes['TANGENT']=self.accessor(tangent,'VEC4',34962)
        # Keep all influences, including meshes with eight weights per vertex.
        weights=np.asarray(lod.bone_weights,np.float32)
        weights=weights/np.maximum(weights.sum(axis=1,keepdims=True),1e-12)
        joints=player.mapping[lod.bone_indices]
        for slot,start in enumerate(range(0,weights.shape[1],4)):
            w=weights[:,start:start+4];j=joints[:,start:start+4]
            if w.shape[1]<4:
                w=np.pad(w,((0,0),(0,4-w.shape[1])))
                j=np.pad(j,((0,0),(0,4-j.shape[1])))
            j=np.where(w>0,j,0)
            attributes['JOINTS_'+str(slot)]=self.accessor(np.maximum(j,0).astype('<u2'),'VEC4',34962)
            attributes['WEIGHTS_'+str(slot)]=self.accessor(w.astype('<f4'),'VEC4',34962)
        from core.types import Material,Section
        materials=bundle.materials
        by_path={m.pak_path:m for m in materials}
        primitives=[]
        for i,section in enumerate(lod.sections or [Section(num_triangles=lod.triangle_count)]):
            indices = self.triangles(lod, section)
            if indices is None:
                continue
            mat=by_path.get(section.material_path) or (materials[min(i,len(materials)-1)] if materials else Material(name='Default'))
            primitives.append(self.primitive(attributes, indices, mat, bundle.textures, lod, section))
        if not primitives:raise ValueError('模型没有可导出的三角面')
        d['meshes'].append(dict(name=mesh.name,primitives=primitives))
        node=len(d['nodes']);d['nodes'].append(dict(name=mesh.name,mesh=len(d['meshes'])-1,skin=len(d['skins'])-1,
                                                  extras=dict(source=mesh.pak_path)))
        d['scenes'][0]['nodes'].append(node)
        poses=gl_pose(clip.poses)
        # Consistent signs prevent interpolation across opposite quaternion hemispheres.
        for i in range(1,len(poses)):
            flip=np.sum(poses[i,:,:4]*poses[i-1,:,:4],axis=1)<0
            poses[i,flip,:4]*=-1
        times=self.accessor((np.arange(len(poses),dtype='<f4')/clip.fps),'SCALAR',bounds=True)
        for bone in range(len(clip.bones)):
            for path,sl,kind in [('translation',slice(4,7),'VEC3'),('rotation',slice(0,4),'VEC4'),('scale',slice(7,10),'VEC3')]:
                values=poses[:,bone,sl]
                output=self.accessor(values.astype('<f4'),kind)
                sampler=len(animation['samplers'])
                animation['samplers'].append(dict(input=times,output=output,interpolation='LINEAR'))
                animation['channels'].append(dict(sampler=sampler,target=dict(node=first+bone,path=path)))
        return first


def export_animation(bundle,clip,path,*,hands=None,track=None,props=None):
    """Atomically write current action, rest geometry, textures and both animated rigs."""
    writer=_Document();animation=dict(name=clip.name,samplers=[],channels=[])
    parent=None
    if hands is not None and track is not None:
        first=writer.actor(hands,track['clip'],animation)
        socket=first+track['socket']
        basis=np.array([[0,.01,0,0],[0,0,.01,0],[-.01,0,0,0],[0,0,0,1]],float)
        mount=basis @ item_mount_offset(bundle.mesh, track) @ np.linalg.inv(basis)
        parent=len(writer.doc['nodes'])
        writer.doc['nodes'].append(dict(name='ItemMount',matrix=mount.T.reshape(-1).tolist()))
        writer.doc['nodes'][socket].setdefault('children',[]).append(parent)
        camera=track.get('camera')
        if camera is not None:
            local=basis @ camera['local'] @ np.linalg.inv(basis)
            writer.doc['cameras']=[dict(name='第一人称检视相机',type='perspective',
                                        perspective=dict(yfov=float(np.deg2rad(60)),znear=.003))]
            node=len(writer.doc['nodes'])
            writer.doc['nodes'].append(dict(name='FPPCamera',camera=0,matrix=local.T.reshape(-1).tolist()))
            writer.doc['nodes'][first+camera['bone']].setdefault('children',[]).append(node)
    body_first = writer.actor(bundle,clip,animation,parent)
    actor_count = 2 if parent is not None else 1
    exported_items = []
    for prop in props or []:
        from core.character_scene import visible_at
        basis = np.array([[0,.01,0,0],[0,0,.01,0],[-.01,0,0,0],[0,0,0,1]], float)
        local = basis @ prop['local'] @ np.linalg.inv(basis)
        mount = len(writer.doc['nodes'])
        writer.doc['nodes'].append(dict(name='ActionItemMount', matrix=local.T.reshape(-1).tolist(),
                                       extras=dict(resourceId=prop['config'].get('resource_id', ''),
                                                   socket=prop['config'].get('SocketNameTpp', ''))))
        parent_item = prop.get('parent')
        owner, owner_clip, first, root = ((bundle, clip, body_first, None) if parent_item is None
                                          else exported_items[parent_item])
        if prop['joint'] is not None:
            name = owner.mesh.lods[0].bones[prop['joint']]
            bone = next(i for i, n in enumerate(owner_clip.bones) if n.casefold() == name.casefold())
            root = first+bone
        if root is None:
            writer.doc['scenes'][0]['nodes'].append(mount)
        else:
            writer.doc['nodes'][root].setdefault('children', []).append(mount)
        visibility = len(writer.doc['nodes'])
        writer.doc['nodes'].append(dict(name='ActionItemVisibility', scale=[1, 1, 1]))
        writer.doc['nodes'][mount]['children'] = [visibility]
        config = prop['config']
        start = max(0, float(config.get('TppVisibleTime', 0)))
        end = float(config.get('TppHiddenTime', 0))
        if end <= start:
            end = start+float(config.get('LifeSpan', 0)) if config.get('LifeSpan', 0) > 0 else clip.duration+1
        events = sorted({0.0, clip.duration, *[x for x in (start, end) if 0 <= x <= clip.duration]})
        values = np.asarray([[float(visible_at(config, t, clip.duration))]*3 for t in events], '<f4')
        sampler = len(animation['samplers'])
        animation['samplers'].append(dict(input=writer.accessor(np.asarray(events, '<f4'), 'SCALAR', bounds=True),
                                          output=writer.accessor(values, 'VEC3'), interpolation='STEP'))
        animation['channels'].append(dict(sampler=sampler, target=dict(node=visibility, path='scale')))
        item_clip = prop['clip']
        if len(item_clip.poses) > 1 and abs(item_clip.duration-clip.duration) > .001:
            from core.inspection import Clip, sample_pose
            poses = np.asarray([sample_pose(item_clip, i/clip.fps) for i in range(len(clip.poses))], np.float32)
            item_clip = Clip(item_clip.name, clip.fps, item_clip.bones, item_clip.parents,
                             item_clip.reference, poses)
        first = writer.actor(prop['source'], item_clip, animation, visibility)
        exported_items.append((prop['source'], item_clip, first, visibility))
        actor_count += 1
    d=writer.doc;d['animations'].append(animation)
    from exporters.surface_animation import animate
    animate(writer, animation, clip.duration)
    d['buffers']=[dict(byteLength=len(writer.data))]
    for key in ('materials','images','textures'):
        if not d[key]:d.pop(key)
    metadata=json.dumps(d,ensure_ascii=False,separators=(',',':'),allow_nan=False).encode('utf-8')
    metadata+=b' '*(-len(metadata)%4)
    writer.data.extend(b'\0'*(-len(writer.data)%4))
    path=Path(path).resolve();path.parent.mkdir(parents=True,exist_ok=True)
    tmp=None
    try:
        with tempfile.NamedTemporaryFile(dir=path.parent,prefix='.animation-',suffix='.tmp',delete=False) as f:
            tmp=f.name
            f.write(struct.pack('<III',0x46546c67,2,12+8+len(metadata)+8+len(writer.data)))
            f.write(struct.pack('<II',len(metadata),0x4e4f534a));f.write(metadata)
            f.write(struct.pack('<II',len(writer.data),0x004e4942));f.write(writer.data)
        os.replace(tmp,path);tmp=None
    finally:
        if tmp:os.unlink(tmp)
    return dict(path=str(path),bytes=path.stat().st_size,frames=len(clip.poses),duration=clip.duration,
                actors=actor_count)
