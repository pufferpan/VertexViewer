import unittest
from unittest.mock import patch

import numpy as np

from core.inspection import Clip
from core.inspection_scene import hand_mount, item_mount_offset
from core.prop_screens import configure
from core.types import Material


class PropInspectionTests(unittest.TestCase):
    def test_explicit_hand_and_ik_keep_their_attachment_spaces(self):
        class Rig:
            bones = ["b_IK_Gun", "Weapon_LeftHand_Joint"]
        mesh = type("Mesh", (), {"reference_pose": np.array([[0, 1, 0, 0, 0, 0, 0, 1, 1, 1]]),
                                  "bone_parents": [-1]})()
        left = hand_mount("", Rig, "weapon_lefthand_joint")
        self.assertEqual(left["socket"], 1)
        np.testing.assert_array_equal(item_mount_offset(mesh, left), np.eye(4))
        ik = hand_mount("", Rig, "b_IK_Gun")
        self.assertEqual(ik["socket"], 0)
        self.assertEqual(item_mount_offset(mesh, ik)[0, 0], -1.)

    def test_clip_seeking_interpolates_material_curves(self):
        clip = Clip("screen", 2., [], [], np.empty(0), np.empty((3,0,10)),
                    curves={"screenzoom": np.array([1., 2., 4.])})
        self.assertEqual([clip.curve_values(t)["screenzoom"] for t in (.75, -1., 5., .75)], [3.,1.,4.,3.])

    def test_radio_uses_its_atlas_uv_and_authored_rate(self):
        mat = Material(pak_path="/Game/Models/Props/Test/Mat", texture_params={"MainTex_FlipBook":"radio"},
                       scalar_params={"MainTex_FlipBook_Colums":11, "MainTex_FlipBook_Row":7,
                                      "MainTex_FlipBook_LoopSpeed":.25, "MainTex_TexcoordIndexSwitch":1.})
        with patch("core.loader.resolve_asset", return_value=None), patch("core.loader.resolve_texture_ref", side_effect=lambda ref, _: ref):
            self.assertTrue(configure(mat))
        self.assertEqual(mat.weapon_effect.screen, (11,7,19.25))
        self.assertEqual(mat.prop_screen.kind, "radio")
        self.assertEqual(mat.prop_screen.parameters["maintex_texcoordindexswitch"], 1.)
        self.assertEqual(mat.base_color_texture, "radio")
        self.assertFalse(configure(Material(pak_path="/Game/Models/Props/Ordinary")))

    def test_pda_material_curves_override_resting_controls(self):
        mat = Material(pak_path="/Game/Models/Props/PDA/Mat",texture_params={"ScreenTex":"map"},
                       scalar_params={"ScreenZoom":1., "GlobalBrightness":.7})
        with patch("core.loader.resolve_asset",return_value=None), patch("core.loader.resolve_texture_ref",return_value="map"):
            self.assertTrue(configure(mat))
        self.assertEqual(mat.prop_screen.controls({}), (1.,0.,0.,.7))
        self.assertEqual(mat.prop_screen.controls({"globalbrightness":0., "screenzoom":2.}), (2.,0.,0.,0.))
