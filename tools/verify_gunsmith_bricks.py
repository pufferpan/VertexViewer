"""Smoke-check the real gunsmith UI, authored skins and attachment transforms."""
import json
from pathlib import Path
import sys
import time

import numpy as np
from PySide6.QtWidgets import QApplication

from app.main_window import VertexViewerWindow
from core import gunsmith as gs, loader, sockets
from core import weapon_appearance, weapon_skins


SAMPLES = {
    'm250': ('Rec_LMG_XM250_056', 11673, '电玩高手S2'),
    'mp7': ('Rec_SMG_MP7_055', 11674, '电玩高手S2'),
    'scarh': ('Rec_AR_ScarH_045', 10844, '电玩高手'),
    'g3': ('Rec_AR_G3_054', 11995, '叠锋'),
    'm250-effects': ('Rec_LMG_XM250_056', 11743, '电玩高手S2 · 外观 2'),
    'mp7-effects': ('Rec_SMG_MP7_055', 11674, '电玩高手S2'),
    'mp7-prototype': ('Rec_SMG_MP7_055', 11095, '原型机'),
}


def run(output, weapon):
    app = QApplication.instance() or QApplication([])
    out = Path(output).resolve()
    out.mkdir(parents=True, exist_ok=True)
    stem, appearance, name = SAMPLES[weapon]
    base = next(path for path in loader.index() if path.endswith('/'+stem+'_3P.uasset'))
    skin = next(s for s in weapon_skins.list_skins(base) if s.appearance == appearance)
    assert skin.brick and skin.name == name

    window = VertexViewerWindow(auto_build=False, viewer='gl')
    window.resize(1450, 900)
    window.show()
    window.switchTo(window.gunsmith_page)
    page = window.gunsmith_page
    page._set_base(base)
    app.processEvents()
    selected = page.skin_combo.findData(skin.id)
    assert selected >= 0 and '砖皮' in page.skin_combo.itemText(selected)
    page.skin_combo.setCurrentIndex(selected)
    page.btn_skin.click()
    assert page.recipe.base == skin.base, page.status.text()

    pairs = [(p, gs._lod0(page._bundle_for(p.vpath))) for p in page.recipe.parts]
    assert all(lod is not None for _, lod in pairs)
    trace = {}
    placements = gs.resolve_placements(page.recipe.base, gs._lod0(page.base_bundle),
                                      pairs, trace=trace, adjusted=True)
    assert all(hit[2] for hit in trace.values()), [(p.name, trace[id(p)]) for p, _ in pairs if not trace[id(p)][2]]
    nodes = {part.node_id: part for part in page.recipe.parts if part.node_id}
    mesh_paths = weapon_appearance.meshes(appearance)
    for part, _ in pairs:
        if part.item_id in mesh_paths:
            assert part.vpath == mesh_paths[part.item_id]
        if part.parent_node:
            assert trace[id(part)][0] == nodes[part.parent_node].vpath
    if weapon == 'm250':
        barrel = next(p for p, _ in pairs if p.slot == 'barrel')
        muzzle = next(p for p, _ in pairs if p.slot == 'muzzle')
        stock = next(p for p, _ in pairs if p.item_id == 13040000183)
        matrix = placements[id(barrel)]
        np.testing.assert_allclose(matrix[:3, 3], [.318898, .123073, 0], atol=1e-4)
        np.testing.assert_allclose(placements[id(muzzle)], matrix@sockets.socket_matrix(barrel.vpath, 'Muzzle_point'), atol=1e-5)
        np.testing.assert_allclose(placements[id(stock)], sockets.socket_matrix(skin.base, 'Sto_point'), atol=1e-5)
        assert {12040000008, 12240000004}.issubset({p.item_id for p, _ in pairs})
    elif weapon == 'mp7':
        rail = next(p for p, _ in pairs if p.item_id == 13210000013)
        riser = next(p for p, _ in pairs if p.item_id == 13210000014)
        optic = next(p for p, _ in pairs if p.item_id == 13110000043)
        assert riser.parent_node == rail.node_id and optic.parent_node == riser.node_id
    elif weapon == 'g3':
        assert skin.id.startswith('appearance:') and page.recipe.base == base
        raw = page.base_bundle
        decorated = page._current_receiver()
        assert decorated is not raw
        assert any(a.material_path != b.material_path
                   for a, b in zip(raw.mesh.lods[0].sections, decorated.mesh.lods[0].sections))
        expected_materials = {binding[2] for binding in
                              weapon_appearance.part_appearances(appearance)[skin.weapon_item].materials}
        assert expected_materials.intersection(m.pak_path for m in decorated.materials)
        assert decorated.textures

    for _ in range(12):
        app.processEvents()
        time.sleep(.014)
    page.viewport.inner._state.camera.yaw = 0
    page.viewport.inner._state.camera.pitch = 6
    page.viewport.inner.update()
    app.processEvents()
    assert not page.viewport.inner.gl_error, page.viewport.inner.gl_error
    effect_pixels = 0
    effect_modes = []
    if weapon.endswith('-effects'):
        view = page.viewport.inner
        effects = [m.weapon_effect for m in view._state.materials if m.weapon_effect]
        assert any(effect.animated for effect in effects), [(m.name, m.parent) for m in view._state.materials]
        assert view._effect_timer.isActive()
        view._effect_timer.stop()
        effect_modes = sorted({effect.mode for effect in effects})
        frames = []
        for t in (.4, 1.7):
            view._state.effect_time = t
            pic = view.grabFramebuffer()
            assert not pic.isNull() and not view.gl_error, view.gl_error
            pic.save(str(out / f'effect-{len(frames) + 1}.png'))
            frames.append(np.frombuffer(pic.constBits(), dtype=np.uint8).copy())
        effect_pixels = int(np.count_nonzero(np.abs(frames[0].astype(np.int16)
                                                    - frames[1].astype(np.int16)) > 8))
        assert effect_pixels > 100, (effect_modes, effect_pixels)
        assert any(str(entry[0]).lower().endswith('.pak') and 'package_cache' in entry[0]
                   for entry in loader.index().values())
    window.grab().save(str(out/'preview.png'))
    (out/'verification.json').write_text(json.dumps(dict(
        frozen=bool(getattr(sys, 'frozen', False)), weapon=weapon, skin=skin.name,
        blueprint=skin.blueprint, items=len(pairs), linked_mounts=len(trace),
        effect_modes=effect_modes, changed_channels=effect_pixels,
        gpu=page.viewport.inner.gl_info['renderer'],
        status=page.status.text()), ensure_ascii=False, indent=2), encoding='utf-8')
    window.close()
    return 0
