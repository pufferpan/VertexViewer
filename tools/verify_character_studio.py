"""Exercise a real character, game emote, GLB and the actual Qt studio page."""
import json
import os
from pathlib import Path
import platform
import sys
import time

# Windows WMI is unavailable in some headless hosts. Use Python's native fallback.
platform.machine = lambda: os.environ.get('PROCESSOR_ARCHITECTURE', 'AMD64')
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import numpy as np
from PySide6.QtWidgets import QApplication
from app.fluent_api import apply_dark_palette, apply_fluent_theme
from core import loader, cnnames
from core.characters import assemble, character_actions, retarget_clip
from core.inspection import decode_animation, SkinPlayer
from exporters.animation_glb import export_animation
from render import MeshViewer

def run(output=None):
    out = Path(output).resolve() if output else ROOT/'work'/'character-studio-20261117'
    out.mkdir(parents=True, exist_ok=True)
    app = QApplication.instance() or QApplication([])
    apply_dark_palette(app)
    apply_fluent_theme(True)
    from core.game_text import scan
    scan()
    cnnames.load(force=True)
    cat = loader.catalog()
    model = next(p for p in cat if p.endswith('F_Luna_014_Body_3P_HD.uasset'))
    action = next(p for p in cat if p.endswith('Emote_ALL_salute_D.uasset'))
    bundle = assemble(model)
    print('assembled',bundle.character_parts,len(bundle.mesh.lods[0].bones),flush=True)
    hair = [m for m in bundle.materials if 'hair' in m.name.casefold()]
    eyes = [m for m in bundle.materials if m.name.casefold().endswith('_eyes')]
    assert hair and all(m.base_color_texture for m in hair), 'Hair preview map missing'
    assert eyes and all(m.base_color_texture.startswith('vertexviewer://character/') for m in eyes), 'Eye preview map missing'
    clip = retarget_clip(bundle.mesh, decode_animation(action)[0])
    from copy import deepcopy
    mesh = deepcopy(bundle.mesh)
    player = SkinPlayer(mesh, clip)
    player.sample(0)
    before = mesh.lods[0].positions.copy()
    player.sample(2)
    movement = float(np.max(np.linalg.norm(before-mesh.lods[0].positions, axis=1)))
    assert movement > .01, movement
    print('motion',movement,clip.duration,flush=True)
    viewer = MeshViewer()
    viewer.resize(960, 960)
    viewer.set_mesh(mesh, bundle.materials, bundle.textures)
    viewer.frame_all()
    viewer.capture(str(out/'luna-salute.png'))
    player.sample(0)
    viewer.update_geometry()
    from core.inspection import world_matrices
    head_id = mesh.lods[0].bones.index('Head')
    head_pos = (player.basis @ world_matrices(mesh.reference_pose, mesh.bone_parents)[head_id])[:3, 3]
    viewer._state.camera.target = tuple(head_pos + [0, .04, 0])
    viewer._state.camera.distance = .5
    viewer._state.camera.pitch = 0
    viewer._state.camera.yaw = 90
    viewer.capture(str(out/'luna-face-materials.png'))
    print('rendered',flush=True)
    result = export_animation(bundle, clip, str(out/'Luna-salute.glb'))
    raw = (out/'Luna-salute.glb').read_bytes()
    assert raw[:4] == b'glTF'
    print('exported',result,flush=True)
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
    assert page.bundle is not None, page.status.text()
    assert page._rows, 'Empty game action list'
    page.search.setText('敬礼')
    app.processEvents()
    assert page._shown, 'Chinese action search failed'
    page._load_selected()
    deadline = time.monotonic()+120
    while page._worker is not None and time.monotonic()<deadline:
        app.processEvents()
        time.sleep(.01)
    assert page.player is not None, page.status.text()
    assert page.player.gpu_skinning, 'Real OpenGL character preview did not enable GPU skinning'
    page._pause()
    page._seek(2)
    for _ in range(10):app.processEvents()
    assert page.timeline.value() > 5000, 'Playback timeline did not follow pose'
    time.sleep(.2)
    app.processEvents()
    window.grab().save(str(out/'character-page.png'))
    window.resize(1080, 720)
    for _ in range(10):app.processEvents()
    window.grab().save(str(out/'character-page-compact.png'))
    from core.version import stamp
    page._refresh_device()
    gpu_info = page.viewport.inner.gl_info
    report = dict(frozen=bool(getattr(sys, 'frozen', False)), version=stamp(),
                  gpu=gpu_info, gpu_skinning=page.player.gpu_skinning,
                  model=model, action=action, parts=bundle.character_parts,
                  vertices=mesh.lods[0].vertex_count, bones=len(clip.bones),
                  motion_m=movement, actions=len(page._rows), glb=result,
                  names=cnnames.stats(), hair=[m.base_color_texture for m in hair],
                  eyes=[m.base_color_texture for m in eyes])
    (out/'verification.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
    window.switchTo(window.settings_page)
    app.processEvents()
    settings = window.settings_page
    settings.gpu_picker.setCurrentIndex(settings.gpu_picker.findData(2))
    assert settings.gpu_picker.currentData() == 2
    assert settings.gpu_picker.count() == 3
    settings._refresh_gpu()
    window.grab().save(str(out/'gpu-settings.png'))
    # The library must search the same official Chinese names as the character page.
    window.switchTo(window.library_page)
    assert window.library_page.graphicsEffect() is None, 'Opacity effect applied to OpenGL page'
    models = [p for p, kind in cat.items() if kind in ('StaticMesh', 'SkeletalMesh')]
    window.browser._on_index(models, '', set())
    window.browser.search.setText('露娜')
    window._requested_vpath = model
    window._on_loaded(model, bundle, '')
    settled = time.monotonic()+.6
    while time.monotonic()<settled:
        app.processEvents()
        time.sleep(.01)
    assert any('露娜' in m.get('search', '') for m in window.browser._meta.values())
    assert not window.library_page.inspector.isVisible(), 'Small-window inspector overlaps viewport'
    window.grab().save(str(out/'library-page.png'))
    window.library_page.parameters_button.click()
    deadline = time.monotonic()+3
    while not (window.library_page.inspector.isVisible() and not window.browser.isVisible()) and time.monotonic()<deadline:
        app.processEvents()
        time.sleep(.01)
    assert window.library_page.inspector.isVisible() and not window.browser.isVisible(), (window.library_page.width(), window.library_page.parameters_button.isChecked())
    window.library_page.parameters_button.click()
    window.resize(1500, 940)
    deadline = time.monotonic()+3
    while not (window.library_page.inspector.isVisible() and window.browser.isVisible()) and time.monotonic()<deadline:
        app.processEvents()
        time.sleep(.01)
    assert window.library_page.inspector.isVisible() and window.browser.isVisible()
    window.grab().save(str(out/'library-page-wide.png'))
    window.close()
    viewer.close()
    print('PASS real character, Chinese search, playback, GLB, desktop layout',flush=True)
    return 0


if __name__ == "__main__":
    try:
        run(sys.argv[1] if len(sys.argv)>1 else None)
    except BaseException:
        import traceback
        error = traceback.format_exc()
        print(error, flush=True)
        if len(sys.argv)>1:
            (Path(sys.argv[1])/'failure.txt').write_text(error, encoding='utf-8')
        raise
