"""Real item-array layout, socket motion, visibility and synchronized GLB actors."""
import json
from pathlib import Path
import struct
import tempfile
import unittest

import numpy as np
from core.action_props import ScenePackage
from core.character_scene import CharacterActionScene, visible_at
from core.inspection import Clip
from core.types import Mesh, MeshLOD, ModelBundle, Section
from core.uasset import Reader
from exporters.animation_glb import export_animation


def scene_fixture():
    ref = np.asarray([[0, 0, 0, 1, 0, 0, 0, 1, 1, 1],
                      [0, 0, 0, 1, 0, 0, 100, 1, 1, 1]], np.float32)
    positions = np.asarray([[0, 0, 0], [.1, 0, 0], [0, .1, 0]], np.float32)
    def mesh(bones, reference, parents):
        lod = MeshLOD(positions=positions.copy(), normals=np.tile([0, 1, 0], (3, 1)).astype(np.float32),
                      uvs=np.zeros((3, 2), np.float32), indices=np.array([0, 1, 2], np.uint32),
                      sections=[Section(num_triangles=1)], bones=bones,
                      bone_weights=np.ones((3, 1), np.float32), bone_indices=np.zeros((3, 1), np.uint16))
        return Mesh(name='test', lods=[lod], reference_pose=reference, bone_parents=parents)
    body = ModelBundle(mesh=mesh(['Root', 'Hand'], ref, [-1, 0]))
    poses = np.broadcast_to(ref, (3, 2, 10)).copy()
    poses[:, 0, 4] = [0, 50, 100]
    clip = Clip('body', 1, ['Root', 'Hand'], [-1, 0], ref, poses)
    prop = ModelBundle(mesh=mesh(['Root'], ref[:1], [-1]))
    prop_clip = Clip('prop', 1, ['Root'], [-1], ref[:1], ref[None, :1])
    config = dict(SocketNameTpp='Hand', TppVisibleTime=.5, TppHiddenTime=1.5,
                  RelativeTransform=dict(Translation=[0, 10, 0]))
    record = dict(bundle=prop, clip=prop_clip, config=config)
    return body, clip, [record]


class ActionItemTests(unittest.TestCase):
    def test_struct_array_reads_every_item_after_one_shared_header(self):
        names = ['None', 'Items', 'StructProperty', 'ActionItem', 'SocketNameTpp', 'NameProperty', 'Hand']
        fname = lambda i: struct.pack('<ii', i, 0)
        row = fname(4)+fname(5)+struct.pack('<ii', 8, 0)+b'\0'+fname(6)+fname(0)
        payload = row+row
        raw = struct.pack('<i', 2)+fname(1)+fname(2)+struct.pack('<ii', len(payload), 0)+fname(3)+b'\0'*17+payload
        package = object.__new__(ScenePackage)
        result = package._read_value(Reader(raw, names=names), 'ArrayProperty', len(raw), {'inner_type': 'StructProperty'}, 0)
        self.assertEqual(result, [{'SocketNameTpp': 'Hand'}]*2)

    def test_item_follows_the_animated_socket_and_visibility_interval(self):
        body, clip, props = scene_fixture()
        scene = CharacterActionScene(body, clip, props)
        np.testing.assert_array_equal(scene.display.mesh.lods[0].positions[-3:], 0)
        scene.sample(1)
        np.testing.assert_allclose(scene.display.mesh.lods[0].positions[-3], [.1, 1, -.5], atol=1e-6)
        scene.sample(1.5)
        np.testing.assert_array_equal(scene.display.mesh.lods[0].positions[-3:], 0)

    def test_gpu_palette_matches_cpu_with_multiple_items(self):
        body, clip, props = scene_fixture()
        props.append(dict(props[0], config=dict(props[0]['config'], SocketNameTpp='Root')))
        scene = CharacterActionScene(body, clip, props)
        scene.sample(1)
        expected = scene.display.mesh.lods[0].positions.copy()
        self.assertTrue(scene.enable_gpu_skinning())
        scene.sample(1)
        lod = scene.display.mesh.lods[0]
        matrices = scene.skin_matrices[lod.bone_indices[:, 0]]
        result = np.einsum('nij,nj->ni', matrices[:, :3, :3], lod.positions)+matrices[:, :3, 3]
        np.testing.assert_allclose(result, expected, atol=1e-6)

    def test_retarget_preserves_authored_item_axes_on_a_different_bind_rig(self):
        from core.characters import retarget_clip
        body, original, props = scene_fixture()
        names = ['hips', 'spine', 'head', 'leftarm', 'rightarm']
        reference = np.repeat(original.reference[:1], 5, axis=0)
        reference[-1] = original.reference[-1]
        target = reference.copy()
        target[-1, :4] = [0, 0, np.sqrt(.5), np.sqrt(.5)]
        body.mesh.lods[0].bones = names
        body.mesh.reference_pose = target
        body.mesh.bone_parents = [-1, 0, 0, 0, 0]
        poses = np.broadcast_to(reference, (3, 5, 10)).copy()
        poses[:, 0, 4] = [0, 50, 100]
        clip = Clip('authored', 1, names, body.mesh.bone_parents, reference, poses)
        props[0]['config']['SocketNameTpp'] = 'rightarm'
        retargeted = retarget_clip(body.mesh, clip)
        scene = CharacterActionScene(body, retargeted, props)
        scene.sample(1)
        np.testing.assert_allclose(scene.display.mesh.lods[0].positions[-3], [.1, 1, -.5], atol=1e-6)

    def test_static_items_get_a_rigid_gpu_binding(self):
        body, clip, props = scene_fixture()
        props[0]['clip'] = None
        scene = CharacterActionScene(body, clip, props)
        self.assertEqual(len(scene.props), 1)
        self.assertTrue(scene.enable_gpu_skinning())
        scene.sample(1)
        self.assertEqual(scene.skin_matrices.shape, (3, 4, 4))

    def test_skill_attachment_inherits_base_motion_and_visibility(self):
        body, clip, props = scene_fixture()
        props[0]['config']['ItemUseOption'] = 'ECommercializationItemUseOption::SkillMesh'
        props.append(dict(props[0], config=dict(
            SocketNameTpp='Root', MeshToAttach='ECommercializationAttachableMesh::SkillMesh',
            TppVisibleTime=0, TppHiddenTime=2, RelativeTransform=dict(Translation=[0, 20, 0]))))
        scene = CharacterActionScene(body, clip, props)
        self.assertEqual(scene.props[1]['parent'], 0)
        scene.sample(1)
        np.testing.assert_allclose(scene.display.mesh.lods[0].positions[-3], [.3, 1, -.5], atol=1e-6)
        scene.sample(1.75)
        np.testing.assert_array_equal(scene.display.mesh.lods[0].positions[-3:], 0)

    def test_unknown_socket_is_reported_instead_of_guessed(self):
        body, clip, props = scene_fixture()
        # Empty package paths cannot provide additional native socket metadata.
        from unittest.mock import patch
        with patch('core.character_scene.resolve_socket', side_effect=ValueError('missing socket')):
            scene = CharacterActionScene(body, clip, props)
        self.assertFalse(scene.props)
        self.assertIn('missing socket', scene.notes[0])

    def test_glb_contains_the_item_rig_and_step_visibility(self):
        body, clip, props = scene_fixture()
        scene = CharacterActionScene(body, clip, props)
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder)/'action.glb'
            result = export_animation(body, clip, path, props=scene.props)
            raw = path.read_bytes()
            length, = struct.unpack_from('<I', raw, 12)
            doc = json.loads(raw[20:20+length])
        self.assertEqual(result['actors'], 2)
        self.assertEqual(len(doc['skins']), 2)
        self.assertTrue(any(s['interpolation'] == 'STEP' for s in doc['animations'][0]['samplers']))
        self.assertTrue(any(n.get('name') == 'ActionItemMount' for n in doc['nodes']))

    def test_visibility_uses_lifespan_when_no_hidden_time_is_authored(self):
        self.assertFalse(visible_at(dict(TppVisibleTime=1, LifeSpan=2), .5, 10))
        self.assertTrue(visible_at(dict(TppVisibleTime=1, LifeSpan=2), 2, 10))
        self.assertFalse(visible_at(dict(TppVisibleTime=1, LifeSpan=2), 3, 10))


if __name__ == '__main__':
    unittest.main()
