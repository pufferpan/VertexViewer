"""Check GPU skinning against CPU pixels and time the real vertex-shader path."""
import json
import os
from pathlib import Path
import platform
import sys
import time
from copy import deepcopy

platform.machine = lambda: os.environ.get('PROCESSOR_ARCHITECTURE', 'AMD64')
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import numpy as np
from PySide6.QtWidgets import QApplication
from core import loader, gpu
from core.characters import assemble, retarget_clip
from core.inspection import decode_animation, SkinPlayer
from render.viewer import OffscreenViewer, SceneState, mesh_bounds, save_png, update_prepared_geometry, prepare_lod


def run(output):
    out = Path(output).resolve()
    out.mkdir(parents=True, exist_ok=True)
    app = QApplication.instance() or QApplication([])
    cat = loader.catalog()
    bundle = assemble(next(p for p in cat if p.endswith('F_Luna_014_Body_3P_HD.uasset')))
    clip = retarget_clip(bundle.mesh, decode_animation(next(p for p in cat if p.endswith('Emote_ALL_salute_D.uasset')))[0])
    cpu_mesh = deepcopy(bundle.mesh)
    player = SkinPlayer(cpu_mesh, clip)
    player.sample(2)
    state = SceneState(mesh=cpu_mesh, materials=bundle.materials, textures=bundle.textures)
    center, radius = mesh_bounds(bundle.mesh)
    state.camera.frame(center, radius)
    viewer = OffscreenViewer(state, 960, 720)
    cpu = viewer.render(960, 720)
    state.mesh = bundle.mesh
    state.mesh_version += 1
    state.skin_matrices = player.matrices_at(2)
    state.skin_version += 1
    rendered = viewer.render(960, 720)
    difference = float(np.abs(cpu.astype(np.float32)-rendered).mean())
    assert difference < 1, f'GPU deformation differs from CPU: {difference}'
    save_png(str(out/'cpu-reference.png'), cpu)
    save_png(str(out/'gpu-salute.png'), rendered)
    state.skin_matrices = player.matrices_at(0)
    state.skin_version += 1
    other = viewer.render(960, 720)
    assert float(np.abs(other.astype(np.float32)-rendered).mean()) > .1, 'GPU animation remained static'
    start = time.perf_counter()
    for i in range(100):
        player.matrices_at(i/30)
    palette_ms = (time.perf_counter()-start)*10
    prepared = prepare_lod(cpu_mesh.lods[0])
    start = time.perf_counter()
    for _ in range(100):
        update_prepared_geometry(prepared, cpu_mesh.lods[0])
    update_ms = (time.perf_counter()-start)*10
    times = []
    for i in range(15):
        started = time.perf_counter()
        state.skin_matrices = player.matrices_at(i/30)
        state.skin_version += 1
        viewer.render(960, 720)
        times.append((time.perf_counter()-started)*1000)
    report = dict(gpu=viewer.gl_info, adapters=gpu.adapters(), vertices=bundle.mesh.lods[0].vertex_count,
                  cpu_gpu_pixel_error=difference, palette_ms=palette_ms, geometry_update_ms=update_ms,
                  gpu_frame_ms=float(np.median(times)), resolution=[960, 720])
    (out/'gpu-verification.json').write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
    viewer.release()
    print(json.dumps(report, ensure_ascii=False), flush=True)
    return 0


if __name__ == '__main__':
    raise SystemExit(run(sys.argv[1]))
