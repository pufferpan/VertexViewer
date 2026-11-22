# -*- coding: utf-8 -*-
"""改枪装配的几条硬规则：同族去重、悬空件贴回、官方包围盒不把件拽开。"""
import unittest
from unittest.mock import patch

import numpy as np

from core import gunsmith as gs
from core.mesh import MeshLOD


def lod_box(x0, x1, y0, y1, z0, z1) -> MeshLOD:
    corners = np.array([[x, y, z] for x in (x0, x1) for y in (y0, y1)
                        for z in (z0, z1)], np.float32)
    return MeshLOD(positions=corners)


def spec(name: str, slot: str = "", socket: str = "") -> gs.PartSpec:
    vpath = "../../../DeltaForce/Content/Models/Weapons/Parts/X/%s_3P.uasset" % name
    return gs.PartSpec(vpath=vpath, slot=slot or gs.mount_family(vpath), socket=socket)


class DedupeTest(unittest.TestCase):
    def test_keeps_first_of_major_family(self):
        picks = [spec("Sto_C_X", "stock"), spec("Sto_S_X", "stock"),
                 spec("Bar_X", "barrel")]
        keep = gs._dedupe_major(picks)
        self.assertEqual(len(keep), 2)
        self.assertTrue(keep[0].vpath.endswith("Sto_C_X_3P.uasset"))
        self.assertTrue(keep[1].vpath.endswith("Bar_X_3P.uasset"))

    def test_keeps_two_magazines(self):
        picks = [spec("Mag_A", "mag"), spec("Mag_B", "mag")]
        self.assertEqual(len(gs._dedupe_major(picks)), 2)

    def test_keeps_second_optic(self):
        picks = [spec("Sco_A", "optic"), spec("Sco_B", "optic")]
        self.assertEqual(len(gs._dedupe_major(picks)), 2)


class CloseGapTest(unittest.TestCase):
    def test_pushes_part_back_onto_receiver(self):
        base = lod_box(0.0, 0.30, -0.03, 0.05, -0.03, 0.03)
        stock = lod_box(-0.12, -0.045, 0.0, 0.05, -0.02, 0.02)
        picks = [spec("Sto_A", "stock")]
        plan = {id(picks[0]): np.eye(4, dtype=np.float32)}
        out = gs._close_mount_gaps(base, [(picks[0], stock)], plan)
        mat = out[id(picks[0])]
        self.assertGreater(float(mat[0, 3]), 0.005)      # 往机匣方向推了
        lo, hi = gs._lod_bounds_after(stock, mat)
        self.assertLessEqual(float(lo[0] - 0.0), 0.0 + 1e-4)   # 已经贴上机匣
        self.assertLessEqual(abs(float(hi[0]) - 0.0), 0.02)

    def test_leaves_big_gap_alone(self):
        base = lod_box(0.0, 0.30, -0.03, 0.05, -0.03, 0.03)
        far = lod_box(-0.60, -0.50, 0.0, 0.05, -0.02, 0.02)
        picks = [spec("Sto_B", "stock")]
        plan = {id(picks[0]): np.eye(4, dtype=np.float32)}
        out = gs._close_mount_gaps(base, [(picks[0], far)], plan)
        self.assertAlmostEqual(float(out[id(picks[0])][0, 3]), 0.0, places=6)


class BlueprintMountTest(unittest.TestCase):
    def test_manual_muzzle_uses_barrel_socket_once_when_receiver_has_none(self):
        barrel = spec("Bar_Example", "barrel", "Bar_point")
        muzzle = spec("Muz_Example", "muzzle")
        lod = lod_box(0, .2, 0, .02, -.01, .01)
        sockets = {"base": {"Bar_point": gs._trs(translate=[.14, .03, 0])},
                   barrel.vpath: {"muzzle_POINT": gs._trs(translate=[.21, 0, 0])}}
        with patch.object(gs._sockets, "socket_names", side_effect=lambda p: list(sockets.get(p, {}))), \
                patch.object(gs._sockets, "item_of_mesh", return_value=0), \
                patch.object(gs._sockets, "socket_matrix", side_effect=lambda p, n: sockets[p][n]), \
                patch.object(gs, "_push_barrel_out", side_effect=lambda base, parts, plan: plan):
            gs.auto_fit(muzzle, lod, lod, base_vpath="base")
            for _ in range(2):
                plan = gs.resolve_placements("base", lod, [(muzzle, lod), (barrel, lod)], adjusted=True)
                np.testing.assert_allclose(plan[id(muzzle)][:3, 3], [.35, .03, 0], atol=1e-6)

    def test_fallback_offset_rotates_with_parent(self):
        parent = gs._trs([90, 0, 0], [.2, .1, .1])
        lod = lod_box(0, .2, 0, .03, -.01, .01)
        child = spec("Muz_Example", "muzzle")
        local = gs._bbox_fallback(child, lod, lod, np.eye(4))
        np.testing.assert_allclose(gs._bbox_fallback(child, lod, lod, parent), parent @ local)

    def test_parent_adjustment_moves_nested_mount_with_same_socket_name(self):
        receiver = spec("Rec_Example")
        rail = spec("Mou_Example", "optic", "Sco_point")
        rail.node_id = 2
        rail.offset = [0.03, 0, 0]
        optic = spec("Sco_Example", "optic", "Sco_point")
        optic.node_id, optic.parent_node = 3, 2
        lod = lod_box(0, .1, 0, .02, -.01, .01)
        receiver_socket = gs._trs(translate=[.2, .1, 0])
        rail_socket = gs._trs(translate=[.01, .04, 0])
        socket_matrices = {receiver.vpath: receiver_socket, rail.vpath: rail_socket}
        with patch.object(gs._sockets, "socket_names", return_value=["Sco_point"]), \
                patch.object(gs._sockets, "item_of_mesh", return_value=0), \
                patch.object(gs._sockets, "socket_matrix", side_effect=lambda path, _: socket_matrices.get(path)), \
                patch.object(gs, "_seat_on_surface", side_effect=lambda _, lod, mat, *args: mat):
            plan = gs.resolve_placements(receiver.vpath, lod, [(optic, lod), (rail, lod)], adjusted=True)
        np.testing.assert_allclose(plan[id(optic)][:3, 3], [.24, .14, 0], atol=1e-6)

    def test_bone_offset_is_applied_only_to_a_relative_table_entry(self):
        from core import sockets
        relative = sockets.ue_matrix((0, 1, 3), (0, 0, 0))
        world = sockets.ue_matrix((0, 31, 12), (0, 0, 0))
        with patch.object(sockets, "_bone_sockets", return_value=(("Bar_point", relative, world),)):
            with patch.object(sockets, "sockets_of", return_value=(["Bar_point"], [(0, 1, 3)], [(0, 0, 0)])):
                np.testing.assert_allclose(sockets.socket_matrix("receiver", "Bar_point"), world)
            with patch.object(sockets, "sockets_of", return_value=(["Bar_point"], [(0, 31, 12)], [(0, 0, 0)])):
                np.testing.assert_allclose(sockets.socket_matrix("receiver", "Bar_point"), world)


if __name__ == "__main__":
    unittest.main()
