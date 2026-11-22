"""Regression coverage for game text, alpha masks and facial bone attachment."""
import struct
import unittest
from unittest.mock import patch

import numpy as np

from core.character_materials import bake_character_material, configure_character_material
from core.characters import retarget_clip, _additional_sections
from core.game_text import TextResolver, text_reference, row_asset_refs, character_variant
from core.inspection import Clip, SkinPlayer
from core.material import fill_slots, inherits_defaults
from core.types import Material, Mesh, MeshLOD, ModelBundle, Section, Texture


class CharacterSectionTests(unittest.TestCase):
    @staticmethod
    def bundle(parts):
        positions, sections = [], []
        for material, y in parts:
            start = len(positions)
            positions.extend(((0,y,0), (.01,y,0), (0,y+.01,0)))
            sections.append(Section(material_path=material, first_index=start, num_triangles=1,
                                    first_vertex=start, num_vertices=3))
        lod = MeshLOD(positions=np.asarray(positions, np.float32),
                      indices=np.arange(len(positions), dtype=np.uint32), sections=sections,
                      bone_indices=np.zeros((len(positions), 4), np.int32))
        return ModelBundle(mesh=Mesh(lods=[lod]))

    def test_body_adds_only_the_faces_missing_materials(self):
        face = self.bundle([('skin', 1.6), ('eye', 1.7), ('lashes', 1.7)])
        body = self.bundle([('skin', 1.6), ('eye', 1.7), ('clothes', 1.)])
        lod = _additional_sections(face, body, False).mesh.lods[0]
        self.assertEqual([sec.material_path for sec in lod.sections], ['lashes'])
        np.testing.assert_array_equal(lod.indices, [0, 1, 2])
        self.assertEqual(lod.bone_indices.shape, (3, 4))
        self.assertEqual(face.mesh.lods[0].triangle_count, 3)

    def test_selected_face_keeps_body_geometry_sharing_its_atlas(self):
        face = self.bundle([('skin', 1.6)])
        body = self.bundle([('skin', 1.6), ('skin', .8)])
        lod = _additional_sections(body, face, True).mesh.lods[0]
        self.assertEqual(lod.triangle_count, 1)
        np.testing.assert_allclose(lod.positions[:,1], [.8,.8,.81])


class GameTextTests(unittest.TestCase):
    def test_skin_label_includes_the_game_owned_hero_name(self):
        from core import cnnames
        with patch.object(cnnames, 'lookup', return_value={'hero': '乌鲁鲁', 'cn': '荒原猎手'}):
            self.assertEqual(cnnames.character_name('mesh'), '乌鲁鲁 · 荒原猎手')
        with patch.object(cnnames, 'lookup', return_value={'hero': '露娜', 'cn': '露娜-金发'}):
            self.assertEqual(cnnames.character_name('mesh'), '露娜-金发')

    def test_npc_identity_is_not_merged_into_a_similarly_named_operator(self):
        self.assertEqual(character_variant('/M_Dragon_008_Body_3P_HD.uasset'),
                         character_variant('/M_Dragon_008_Face_UI.uasset'))
        self.assertNotEqual(character_variant('/M_Dragon_DanielSOL_061_Body_3P_HD.uasset'),
                            character_variant('/M_Dragon_008_Body_3P_HD.uasset'))
    def test_string_table_ftext_keeps_the_original_text(self):
        key = '38030020001_Name'
        data = b'\0'*4+b'\x0b'+struct.pack('<ii', 0, 0)+struct.pack('<i', len(key)+1)+key.encode()+b'\0'
        ns, got, _ = text_reference(data, 0, len(data), ['/Game/ST/LOC_Emote.LOC_Emote'])
        resolver = TextResolver({'LOC_Emote': {key: '生日快乐'}})
        self.assertEqual(resolver.resolve(ns, got), '生日快乐')

    def test_ambiguous_keys_and_missing_terms_are_not_guessed(self):
        resolver = TextResolver({'A': {'x': '甲', 'y': '[Term#missing]'}, 'B': {'x': '乙'}})
        self.assertEqual(resolver.resolve('Missing', 'x'), '')
        self.assertEqual(resolver.resolve('A', 'y'), '')

    def test_float_vector_bits_are_not_an_asset_reference(self):
        data = b'\0'*64
        props = [('Rotation', 'StructProperty', 12, 0, 40, 12)]
        self.assertEqual(row_asset_refs(data, props, ['/Game/Wrong.Wrong']), [])

    def test_nested_character_array_keeps_elements_within_its_boundary(self):
        names = ['None', 'CoreParts', 'ArrayProperty', 'StructProperty', 'PartData',
                 'MeshPath', 'SoftObjectPath', '/Game/Hero/Body.Body', 'Outside']
        fname = lambda i: struct.pack('<ii', i, 0)
        def tag(name, typ, payload, extra):
            return fname(name)+fname(typ)+struct.pack('<ii', len(payload), 0)+extra+b'\0'+payload
        path = tag(5, 3, fname(7)+b'\0'*4, fname(6)+b'\0'*16)
        element = path+fname(0)
        wrapper = tag(1, 3, element+element, fname(4)+b'\0'*16)
        array = struct.pack('<i', 2)+wrapper
        prefix = b'\0'*32
        outside = tag(8, 3, fname(7)+b'\0'*4, fname(6)+b'\0'*16)+fname(0)
        data = prefix+array+outside
        props = [('CoreParts', 'ArrayProperty', len(array), 0, len(prefix), len(array))]
        refs = row_asset_refs(data, props, names)
        self.assertEqual(refs, [('MeshPath', '../../../DeltaForce/Content/Hero/Body.uasset')]*2)


class MaterialTests(unittest.TestCase):
    def test_hd_hair_keeps_its_real_color_roughness_and_inherited_cutoff(self):
        tex = Texture(pak_path='idra', width=2, height=2,
                      rgba=np.full((2, 2, 4), 255, np.uint8))
        mat = Material(parent='/Game/M_HairSheet_Master2_VM', alpha_cutoff=.5333,
                       texture_params={'IDRAMap': 'idra'},
                       vector_params={'BaseColor': (.008681, .004909, .003539, 1)},
                       scalar_params={'Roughness': .4, 'RoughnessVariationMax': 3.7}, roughness=3.7)
        configure_character_material(mat)
        baked = bake_character_material(mat, lambda _: tex)
        self.assertAlmostEqual(mat.roughness, .4)
        self.assertAlmostEqual(mat.alpha_cutoff, .5333)
        # The real dark hair color is below the previous hard-coded brown.
        self.assertLess(int(baked.rgba[0, 0, 0]), 30)

    def test_hd_hair_retains_uv1_dye_and_diffuse_maps(self):
        maps = {key: Texture(pak_path=key, width=2, height=2,
                            rgba=np.full((2, 2, 4), 255, np.uint8)) for key in ('idra', 'mask', 'color')}
        mat = Material(parent='/Game/M_HairSheet_Master2_VM',
                       texture_params={'IDRAMap': 'idra', '2UMask': 'mask', 'BaseColorMap': 'color'},
                       scalar_params={'2UMaskEnable': 1, 'UseDiffuseBaseColor': 1,
                                      'Use2ndChannelUVForBaseColorTextures': 1, 'Brightness': 16})
        configure_character_material(mat)
        bake_character_material(mat, maps.get)
        self.assertEqual(mat.hair_mask_texture, 'mask')
        self.assertEqual(mat.hair_color_texture, 'color')
        self.assertEqual(mat.hair_data_texture, 'idra')
        self.assertEqual(mat.hair_brightness, 1)

    def test_authored_diffuse_on_strand_atlas_keeps_rgb_and_opacity_on_uv0(self):
        idra = np.zeros((8, 8, 4), np.uint8)
        idra[:, :4, 3] = 255
        diffuse = np.zeros_like(idra)
        diffuse[:, :4, :3] = [52, 27, 16]
        maps = {name: Texture(pak_path=name, width=8, height=8, rgba=values)
                for name, values in [('idra', idra), ('color', diffuse)]}
        mat = Material(parent='/Game/M_HairSheet_Master2_VM',
                       texture_params={'IDRAMap': 'idra', 'BaseColorMap': 'color'},
                       scalar_params={'BaseColor2UEnable': 0, 'UseDiffuseBaseColor': 1,
                                      'Use2ndChannelUVForBaseColorTextures': 1})
        configure_character_material(mat)
        baked = bake_character_material(mat, maps.get)
        self.assertFalse(mat.hair_color_texture)
        np.testing.assert_array_equal(baked.rgba[..., :3], diffuse[..., :3])
        np.testing.assert_array_equal(baked.rgba[..., 3], idra[..., 3])

    def test_skin_uses_head_normal_separately_from_tiled_pores_and_csar(self):
        params = {'MricoNormal': 'pores', 'NormalMap': 'face', 'CSARMap': 'data', 'BaseColorMap': 'base'}
        mat = Material(parent='M_Skin_VM', texture_params=params, normal_texture='pores',
                       scalar_params={'bMircoData': 1, 'Roughness': 1.5})
        maps = {name: Texture(pak_path=name, width=1, height=1,
                              rgba=np.array([[[50, 90, 32, 100]]], np.uint8))
                for name in params.values()}
        configure_character_material(mat)
        mra = bake_character_material(mat, maps.get)
        self.assertEqual((mat.surface_kind, mat.normal_texture, mat.skin_micro_texture,
                          mat.skin_data_texture), ('skin', 'face', 'pores', 'data'))
        np.testing.assert_array_equal(mra.rgba[0, 0], [0, 150, 32, 255])

    def test_eye_occlusion_strength_bounds_scene_color_attenuation(self):
        mat = Material(parent='M_Eye_Occlusion_Mike', scalar_params={'Opacity': 21.55, 'Shadow amount': .2})
        configure_character_material(mat)
        rgba = bake_character_material(mat, {}.get).rgba
        self.assertGreater(rgba[..., 3].max(), 0)
        self.assertLessEqual(rgba[..., 3].max(), 51)

    def test_hair_dye_uses_packed_coverage_and_preserves_root_gradient(self):
        idra = np.full((2, 2, 4), 255, np.uint8)
        idra[0, :, 2] = 0
        idra[:, 0, 3] = 96
        mask = np.full((2, 2, 4), [255, 119, 255, 255], np.uint8)
        maps = {name: Texture(pak_path=name, width=2, height=2, rgba=rgba)
                for name, rgba in (('idra', idra), ('mask', mask))}
        mat = Material(parent='/Game/M_HairSheet_Master2_VM',
                       texture_params={'IDRAMap': 'idra', '2UMask': 'mask'},
                       scalar_params={'2UMaskEnable': 1},
                       vector_params={'BaseColor': (.01, .01, .01, 1),
                                      'TipColor': (.04, .04, .04, 1),
                                      '2UDyeColor': (.24, .24, .24, 1)})
        configure_character_material(mat)
        baked = bake_character_material(mat, maps.get)
        self.assertEqual(mat.hair_dye_channel, 1)
        self.assertTrue(mat.hair_dye_baked)
        self.assertLess(baked.rgba[0, 0, 0], 110)
        self.assertLess(baked.rgba[1, 0, 0], baked.rgba[0, 0, 0] / 2)
        np.testing.assert_array_equal(baked.rgba[..., 3], idra[..., 3])

    def test_renderer_preserves_uv1_separately_and_does_not_mutate_mesh(self):
        from render.viewer import prepare_lod
        uv = np.array([[[.1, .2], [.7, .8]], [[.2, .3], [.8, .9]], [[.3, .4], [.9, .6]]], np.float32)
        original = uv.copy()
        lod = MeshLOD(positions=np.array([[0, 0, 0], [1, 0, 0], [0, 1, 0]], np.float32),
                      indices=np.array([0, 1, 2], np.uint32), uv_sets=uv)
        prepared = prepare_lod(lod)
        np.testing.assert_allclose(prepared.interleaved[:, 12], original[:, 1, 0])
        np.testing.assert_allclose(prepared.interleaved[:, 13], 1-original[:, 1, 1])
        np.testing.assert_array_equal(lod.uv_sets, original)
    def test_eye_highlight_intensity_does_not_become_base_color(self):
        m = Material(vector_params={'HighLightIntensity': (.2, .2, .2, 0)})
        fill_slots(m)
        self.assertEqual(m.base_color, (1, 1, 1, 1))

    def test_parent_blend_and_explicit_opaque_override(self):
        parent = Material(blend_mode='Masked', two_sided=True, alpha_cutoff=.42)
        child = inherits_defaults(Material(), parent)
        self.assertEqual((child.blend_mode, child.two_sided, child.alpha_cutoff), ('Masked', True, .42))
        child = inherits_defaults(Material(blend_mode_override=True), parent)
        self.assertEqual(child.blend_mode, 'Opaque')

    def test_hair_preserves_packed_alpha_and_linear_tint(self):
        rgba = np.full((2, 2, 4), 255, np.uint8)
        rgba[..., 3] = [[0, 128], [255, 20]]
        t = Texture(rgba=rgba, width=2, height=2)
        m = Material(parent='/Game/VM_Hair_Master', texture_params={'IDRAMap': 'idra'},
                     vector_params={'ColorTint': (.1, .05, .02, 1)})
        configure_character_material(m)
        baked = bake_character_material(m, lambda _: t)
        np.testing.assert_array_equal(baked.rgba[..., 3], rgba[..., 3])
        self.assertEqual(m.blend_mode, 'Masked')
        self.assertGreater(int(baked.rgba[0, 0, 0]), 25)

    def test_hd_eye_uses_sclera_and_iris_separately(self):
        tex = Texture(rgba=np.full((8, 8, 4), 255, np.uint8), width=8, height=8)
        m = Material(parent='/Game/Eye/M_EyeRefractive',
                     texture_params={'IrisColor': 'iris', 'ScleraColor': 'sclera'},
                     vector_params={'IrisColorTint': (.1, .02, .01, 0)},
                     scalar_params={'Iris UV Radius': .14})
        configure_character_material(m)
        baked = bake_character_material(m, lambda _: tex)
        self.assertEqual(m.base_color, (1, 1, 1, 1))
        self.assertGreater(int(baked.rgba[0, 0, 0]), int(baked.rgba[256, 256, 0]))
        self.assertEqual(int(baked.rgba[256, 256, 3]), 255)


class CharacterAnimationTests(unittest.TestCase):
    def test_unanimated_face_bone_follows_head_and_preserves_bind_position(self):
        bones = ['Root', 'Hips', 'Spine', 'Head', 'LeftArm', 'RightArm', 'Face']
        parents = [-1, 0, 1, 2, 2, 2, 3]
        ref = np.tile([0, 0, 0, 1, 0, 0, 0, 1, 1, 1], (7, 1)).astype(np.float32)
        ref[6, 6] = 20
        poses = np.broadcast_to(ref[:6], (2, 6, 10)).copy()
        poses[1, 3, 4] = 50
        mesh = Mesh(reference_pose=ref, bone_parents=parents, lods=[MeshLOD(
            positions=np.array([[0, .2, 0]], np.float32), normals=np.array([[0, 1, 0]], np.float32),
            bones=bones, bone_indices=np.array([[6]], np.uint16), bone_weights=np.ones((1, 1), np.float32))])
        source = Clip('salute', 1, bones[:6], parents[:6], ref[:6], poses)
        clip = retarget_clip(mesh, source)
        player = SkinPlayer(mesh, clip)
        player.sample(0)
        np.testing.assert_allclose(mesh.lods[0].positions, [[0, .2, 0]], atol=1e-6)
        player.sample(1)
        np.testing.assert_allclose(mesh.lods[0].positions, [[0, .2, -.5]], atol=1e-6)

    def test_face_only_clip_is_rejected(self):
        ref = np.tile([0, 0, 0, 1, 0, 0, 0, 1, 1, 1], (1, 1)).astype(np.float32)
        clip = Clip('blink', 30, ['Face'], [-1], ref, ref[None])
        with self.assertRaises(ValueError):
            retarget_clip(Mesh(), clip)


if __name__ == '__main__':
    unittest.main()
