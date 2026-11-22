"""GPU settings remain scoped to this executable; animation keeps bind data."""
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import MagicMock, patch

import numpy as np
from core import gpu
from core.inspection import Clip
from core.inspection_scene import InspectionScene
from core.types import Mesh, MeshLOD, ModelBundle
from render.viewer import prepare_lod, update_prepared_geometry


class GpuPreferenceTests(unittest.TestCase):
    def test_merge_preserves_unrelated_windows_graphics_options(self):
        self.assertEqual(gpu.merge_preference('AutoHDREnable=1;GpuPreference=1;SwapEffectUpgradeEnable=0;', 2),
                         'AutoHDREnable=1;SwapEffectUpgradeEnable=0;GpuPreference=2;')
        self.assertEqual(gpu.merge_preference('GpuPreference=2;', 0), 'GpuPreference=0;')
        with self.assertRaises(ValueError):
            gpu.merge_preference('', True)

    def test_registry_write_only_targets_the_requested_executable(self):
        registry = MagicMock()
        registry.HKEY_CURRENT_USER = 1
        registry.KEY_QUERY_VALUE = 1
        registry.KEY_SET_VALUE = 2
        registry.REG_SZ = 1
        registry.QueryValueEx.return_value = ('AutoHDREnable=1;', 1)
        target = str(Path('VertexViewer-test.exe').resolve())
        with patch.dict('sys.modules', {'winreg': registry}), patch.object(gpu.sys, 'platform', 'win32'):
            gpu.write_windows_preference(2, target)
        key = registry.CreateKeyEx.return_value.__enter__.return_value
        registry.SetValueEx.assert_called_once_with(key, target, 0, 1, 'AutoHDREnable=1;GpuPreference=2;')

    def test_saving_does_not_drop_existing_application_settings(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder)/'config.json'
            path.write_text(json.dumps({'strict_dirs': True, 'tutorial_seen': True}), encoding='utf8')
            with patch.object(gpu, 'config_path', return_value=path), patch.object(gpu, 'write_windows_preference', return_value='test.exe'):
                gpu.save_preference(2)
                self.assertEqual(gpu.preference(), 2)
            self.assertTrue(json.loads(path.read_text())['strict_dirs'])

    def test_device_labels_follow_windows_preference_order(self):
        devices = [dict(name='Integrated', vram=9999, power_saving=True),
                   dict(name='Discrete', vram=1, high_performance=True)]
        options = dict((value, label) for label, value in gpu.choices(devices))
        self.assertIn('Discrete', options[2])
        self.assertIn('Integrated', options[1])


class AnimationUploadTests(unittest.TestCase):
    def test_dynamic_upload_preserves_static_uv_weights_and_indices(self):
        lod = MeshLOD(positions=np.array([[0, 0, 0], [1, 0, 0], [0, 1, 0]], np.float32),
                      normals=np.tile([0, 0, 1], (3, 1)).astype(np.float32),
                      indices=np.array([0, 1, 2], np.uint32),
                      uvs=np.array([[0, 0], [1, 0], [0, 1]], np.float32),
                      bone_indices=np.zeros((3, 8), np.uint16),
                      bone_weights=np.tile([1, 0, 0, 0, 0, 0, 0, 0], (3, 1)).astype(np.float32))
        prepared = prepare_lod(lod)
        static = prepared.interleaved[:, 6:].copy()
        lod.positions = lod.positions+[0, 0, 2]
        update_prepared_geometry(prepared, lod)
        np.testing.assert_allclose(prepared.interleaved[:, 2], 2)
        np.testing.assert_array_equal(prepared.interleaved[:, 6:], static)
        np.testing.assert_array_equal(prepared.indices, [0, 1, 2])

    def test_gpu_scene_updates_palette_without_deforming_bind_vertices(self):
        bones = ['Root', 'Hips', 'Spine', 'Head', 'LeftArm', 'RightArm', 'Face']
        parents = [-1, 0, 1, 2, 2, 2, 3]
        ref = np.tile([0, 0, 0, 1, 0, 0, 0, 1, 1, 1], (7, 1)).astype(np.float32)
        poses = np.broadcast_to(ref, (2, 7, 10)).copy()
        poses[1, 3, 4] = 50
        lod = MeshLOD(positions=np.array([[0, .2, 0]], np.float32),
                      normals=np.array([[0, 1, 0]], np.float32), bones=bones,
                      bone_indices=np.array([[6]], np.uint16), bone_weights=np.ones((1, 1), np.float32))
        mesh = Mesh(lods=[lod], reference_pose=ref, bone_parents=parents)
        scene = InspectionScene(ModelBundle(mesh=mesh), Clip('move', 1, bones, parents, ref, poses))
        self.assertTrue(scene.enable_gpu_skinning())
        original = scene.display.mesh.lods[0].positions.copy()
        scene.sample(1)
        np.testing.assert_array_equal(scene.display.mesh.lods[0].positions, original)
        self.assertAlmostEqual(float(scene.skin_matrices[6, 2, 3]), -.5)


if __name__ == '__main__':
    unittest.main()
