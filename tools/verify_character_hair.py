"""Capture actual HD hair materials and audit game-owned character names."""
import json
import os
from pathlib import Path
import platform
import sys

platform.machine = lambda: os.environ.get('PROCESSOR_ARCHITECTURE', 'AMD64')
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import numpy as np
from PySide6.QtWidgets import QApplication
from core import loader, cnnames
from core.characters import assemble, character_models
from core.game_text import scan
from core.inspection import world_matrices
from render import MeshViewer


def run(output):
    out = Path(output).resolve()
    out.mkdir(parents=True, exist_ok=True)
    app = QApplication.instance() or QApplication([])
    scan()
    cnnames.load(force=True)
    paths = character_models()
    names = [dict(path=p, name=cnnames.character_name(p)) for p in paths]
    captures = []
    viewer = MeshViewer()
    for stem in ('F_Luna_014', 'F_Luna_Black_S_044', 'F_Claire_062'):
        path = next(p for p in paths if p.endswith('/'+stem+'_Body_3P_HD.uasset'))
        bundle = assemble(path)
        hair = [m for m in bundle.materials if m.hair_shader]
        assert hair, stem+' has no hair material'
        for mat in hair:
            assert mat.base_color_texture.startswith('vertexviewer://character/')
            assert mat.hair_data_texture
            assert .02 <= mat.roughness <= 1
        viewer.set_mesh(bundle.mesh, bundle.materials, bundle.textures)
        viewer.frame_all()
        head = bundle.mesh.lods[0].bones.index('Head')
        point = world_matrices(bundle.mesh.reference_pose, bundle.mesh.bone_parents)[head][:3, 3]
        viewer.state.camera.target = tuple(np.array([point[1], point[2], -point[0]])*.01+[0, .04, 0])
        viewer.state.camera.distance = .55
        viewer.state.camera.pitch = 0
        for angle in (90, 135):
            viewer.state.camera.yaw = angle
            viewer.capture(str(out/f'{stem}-{angle}.png'))
        captures.append(dict(path=path, name=cnnames.character_name(path),
                             hair=[dict(name=m.name, roughness=m.roughness,
                                        cutoff=m.alpha_cutoff, color=m.vector_params.get('BaseColor'),
                                        dye=m.hair_mask_texture, diffuse=m.hair_color_texture)
                                   for m in hair]))
        print('captured', stem, cnnames.character_name(path), flush=True)
    viewer.close()
    report = dict(models=len(paths), named=sum(bool(r['name']) for r in names),
                  names=names, captures=captures,
                  limitation='Desktop hair lighting approximation; not a pixel match to UE rendering.')
    (out/'hair-verification.json').write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
    print('PASS hair captures and name audit', flush=True)
    return 0


if __name__ == '__main__':
    raise SystemExit(run(sys.argv[1] if len(sys.argv) > 1 else 'work/character-hair-v2-20261117/hair'))
