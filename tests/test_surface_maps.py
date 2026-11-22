import unittest
from unittest.mock import patch

import numpy as np

from core import loader
from core.material import fill_slots
from core.surface_maps import normal_uses_xy, surface_textures
from core.types import Material, Mesh, MeshLOD, Texture


class SurfaceTests(unittest.TestCase):
    def test_region_values_do_not_replace_global_material(self):
        m = fill_slots(Material(scalar_params={'NonmetalSpecularIntensity': .9,
                                               '[Mask2]Metallic': 1, '[Mask3]Roughness': .01},
                                vector_params={'IrisColorTint': (.1, .2, .3, 0)}))
        self.assertEqual((m.metallic, m.roughness, m.base_color), (0., .5, (1, 1, 1, 1)))
        m.scalar_params.update(Metallic=.3, Glossiness=.8)
        fill_slots(m)
        self.assertEqual(m.metallic, .3)
        self.assertAlmostEqual(m.roughness, .2)

    def test_orm_uses_declared_mask_and_preserves_source_and_alpha(self):
        m = Material(orm_texture='paint_ORM', texture_params={'MaskMap': 'paint_mask'},
                     scalar_params={'[Mask1]Metallic': 1, '[Mask2]Roughness': .2},
                     vector_params={'[Mask2]TintColor': (0, .5, 1, 1)})
        packed = Texture(pak_path='paint_ORM', rgba=np.array([[[120, 90, 12, 255]] * 3], np.uint8))
        base = Texture(pak_path='paint_C', rgba=np.array([[[255, 255, 255, 66]] * 3], np.uint8))
        mask = Texture(rgba=np.array([[[255, 0, 0, 255], [0, 255, 0, 255], [0, 0, 0, 255]]], np.uint8))
        def load(ref):
            self.assertEqual(ref, 'paint_mask')
            return mask
        images = surface_textures(m, {'base_color_texture': base, 'orm_texture': packed}, load)
        by_path = {tex.pak_path: tex for tex in images}
        rgb = by_path[m.surface_base_texture].rgba
        np.testing.assert_array_equal(rgb, [[[255, 255, 255, 66], [0, 188, 255, 66], [255, 255, 255, 66]]])
        np.testing.assert_array_equal(by_path[m.surface_mra_texture].rgba[..., :3],
                                      [[[255, 90, 120], [12, 51, 120], [12, 90, 120]]])
        np.testing.assert_array_equal(packed.rgba[0, 0], [120, 90, 12, 255])
        self.assertEqual(m.orm_texture, 'paint_ORM')
        self.assertTrue(normal_uses_xy('tex_gun_NCE_HD.uasset'))
        self.assertFalse(normal_uses_xy('T_NormalMap_c6f2.uasset'))

    def test_duplicate_native_slots_keep_the_following_slots_aligned(self):
        mesh = Mesh(material_paths=['A', 'A', 'B'], lods=[MeshLOD()])
        with patch.object(loader, 'resolve_asset', side_effect=lambda ref, base: ref), \
             patch.object(loader, '_load_material_asset', side_effect=lambda p: Material(name=p)) as load, \
             patch.object(loader, '_apply_material_slots'):
            mats = loader.load_materials_for(mesh)
        self.assertEqual([m.pak_path for m in mats], ['A', 'A', 'B'])
        self.assertEqual(load.call_count, 2)
        self.assertIsNot(mats[0], mats[1])

    def test_collection_nrm_uses_base_alpha_for_occlusion(self):
        mat = Material(normal_texture='T_VMGen_NRMMap_01',
                       texture_params={'NRMMap': 'T_VMGen_NRMMap_01', 'BaseColorMap': 'BA'})
        tex = lambda pixel: Texture(rgba=np.array([[pixel]], np.uint8))
        maps = {'normal_texture': tex((128, 128, 75, 160)), 'base_color_texture': tex((50, 52, 54, 230))}
        mra, = surface_textures(mat, maps, lambda _: None)
        np.testing.assert_array_equal(mra.rgba[0, 0], [160, 75, 230, 255])
