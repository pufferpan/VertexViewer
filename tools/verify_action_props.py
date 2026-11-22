"""Validate real emote items: socket/GPU motion, GLB actors, and character UI."""
from copy import deepcopy
import gc
import json
import os
from pathlib import Path
import platform
import struct
import sys
import time

platform.machine = lambda: os.environ.get('PROCESSOR_ARCHITECTURE', 'AMD64')
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import numpy as np
from PySide6.QtWidgets import QApplication
from core import loader, cnnames
from core.action_props import load_action_props
from core.characters import assemble, retarget_clip
from core.character_scene import CharacterActionScene
from core.game_text import scan
from core.inspection import decode_animation
from exporters.animation_glb import export_animation
from render.viewer import OffscreenViewer, SceneState, mesh_bounds, save_png


def run(output, coffee=False):
    out = Path(output).resolve()
    out.mkdir(parents=True, exist_ok=True)
    app = QApplication.instance() or QApplication([])
    scan()
    cnnames.load(force=True)
    model = next(p for p in loader.catalog() if p.endswith('F_Luna_014_Body_3P_HD.uasset'))
    suffix = '/Emote_Luna_Drink_coffee_B.uasset' if coffee else '/Body/Emote_All_O8635_um_B.uasset'
    action = next(p for p in loader.index() if p.endswith(suffix))
    bundle = assemble(model)
    clip = retarget_clip(bundle.mesh, decode_animation(action)[0])
    props, notes = load_action_props(action, model)
    assert props and not notes, notes
    scene = CharacterActionScene(bundle, clip, props)
    assert scene.props and not scene.notes, scene.notes
    seconds = min(5, clip.duration*.4)
    scene.sample(seconds)
    expected = scene.display.mesh.lods[0].positions.copy()
    scene.enable_gpu_skinning()
    scene.sample(seconds)
    lod = scene.display.mesh.lods[0]
    reconstructed = np.zeros_like(expected)
    for column in range(lod.bone_weights.shape[1]):
        mats = scene.skin_matrices[lod.bone_indices[:, column]]
        reconstructed += (np.einsum('nij,nj->ni', mats[:, :3, :3], lod.positions)+mats[:, :3, 3])*lod.bone_weights[:, column, None]
    np.testing.assert_allclose(reconstructed, expected, atol=2e-5)
    result = export_animation(bundle, clip, out/'action-with-items.glb', props=scene.props)
    assert result['actors'] == 1+len(scene.props)
    with (out/'action-with-items.glb').open('rb') as file:
        header = file.read(20)
        length, = struct.unpack_from('<I', header, 12)
        gltf = json.loads(file.read(length))
    assert len(gltf['skins']) == result['actors']
    state = SceneState(mesh=scene.display.mesh, materials=scene.display.materials,
                       textures=scene.display.textures, skin_matrices=scene.skin_matrices)
    state.camera.frame(*mesh_bounds(bundle.mesh))
    state.camera.yaw, state.camera.pitch = 90, 5
    viewer = OffscreenViewer(state, 960, 720)
    pixels = viewer.render(960, 720)
    save_png(str(out/'action-with-items.png'), pixels)
    info = viewer.gl_info
    viewer.release()
    del viewer, pixels, expected, reconstructed, gltf, scene, state
    gc.collect()
    if not coffee:
        from app.main_window import VertexViewerWindow
        window = VertexViewerWindow(auto_build=False, viewer='gl')
        window.resize(1500, 940)
        window.show()
        window.switchTo(window.character_page)
        page = window.character_page
        page.set_bundle(bundle, model)
        deadline = time.monotonic()+120
        while page._worker is not None and time.monotonic()<deadline:
            app.processEvents()
            time.sleep(.01)
        page.search.setText('庆生')
        app.processEvents()
        assert len(page._shown) == 1, [(r[0], r[1]) for r in page._shown]
        page._load_selected()
        deadline = time.monotonic()+120
        while page._worker is not None and time.monotonic()<deadline:
            app.processEvents()
            time.sleep(.01)
        assert page.player is not None, page.status.text()
        assert len(page.player.props) == len(props)
        assert page.player.gpu_skinning
        page._pause()
        page._seek(seconds)
        for _ in range(8):
            app.processEvents()
        window.grab().save(str(out/'character-page-items.png'))
        page.show_props.setChecked(False)
        app.processEvents()
        assert not getattr(page.player, 'props', None)
        page.show_props.setChecked(True)
        app.processEvents()
        assert len(page.player.props) == len(props)
        assert abs(page.seconds-seconds) < .01
        page._pause()
        window.close()
    report = dict(frozen=bool(getattr(sys, 'frozen', False)), action=action, name=cnnames.resolve_cn(action),
                  gpu=info, props=[dict(mesh=p['bundle'].mesh.pak_path, animation=p['animation'],
                                        config=p['config']) for p in props], export=result, notes=notes)
    (out/'verification.json').write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
    print('PASS action items, GPU/CPU deformation, visibility GLB and UI', flush=True)
    return 0


if __name__ == '__main__':
    raise SystemExit(run(sys.argv[1], '--coffee' in sys.argv))
