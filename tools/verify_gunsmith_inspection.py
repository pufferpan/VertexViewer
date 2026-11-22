"""Smoke-test applying real skins and playing their assemblies on the gunsmith page."""
import json
from pathlib import Path
import sys

import numpy as np
from PySide6.QtWidgets import QApplication

from app.main_window import VertexViewerWindow
from core import items, weapon_skins
from tools.verify_weapon_events import _wait


SAMPLES = {
    'm4a1': (18010000001, 11255),
    'mp7': (18020000010, 11095),
    'ak12': (18010000018, 11096),
    'm250': (18040000003, 11743),
    'scarh': (18010000021, 11384),
}


def run(output, sample):
    app = QApplication.instance() or QApplication([])
    out = Path(output).resolve()
    out.mkdir(parents=True, exist_ok=True)
    weapon, appearance = SAMPLES[sample]

    window = VertexViewerWindow(auto_build=False, viewer='gl')
    try:
        window.resize(1200, 720)
        window.show()
        page = window.gunsmith_page
        window.switchTo(page)
        app.processEvents()
        assert page.btn_events.isVisible() and page.btn_events.isEnabled()
        assert page.btn_events.mapToGlobal(page.btn_events.rect().center()).y() < page.preview_stack.mapToGlobal(
            page.preview_stack.rect().topLeft()).y()
        page.btn_events.click()
        assert '先选择主件' in page.status.text()

        base = items.resolve(weapon)
        skin = next(s for s in weapon_skins.list_skins(base) if s.appearance == appearance)
        page._set_base(base)
        page.skin_combo.setCurrentIndex(page.skin_combo.findData(skin.id))
        page.btn_skin.click()
        assert page.recipe.base == skin.base, page.status.text()
        rest = page._assembled_bundle
        original = np.array(rest.mesh.lods[0].positions, copy=True)

        page.btn_inspect.click()
        inspect = page.inspection
        loaded = _wait(app, lambda: inspect.player is not None or
                       (page._inspection_worker is None and inspect._worker is None), timeout=115)
        assert loaded and inspect.player is not None, (page.status.text(), inspect.status.text())
        assert page.btn_events.isVisible() and page._inspection_active
        assert inspect._source_bundle.mesh.pak_path == skin.base
        assert [p.vpath for p in page.recipe.parts] == [p['path'] for p in inspect._source_bundle.inspection_parts]
        np.testing.assert_allclose(inspect._source_bundle.mesh.lods[0].positions, original, atol=5e-6)
        assert {m.name for m in inspect._source_bundle.materials} == {m.name for m in rest.materials}
        assert not getattr(inspect.viewport.inner, 'gl_error', None)
        assert inspect._playing
        clip = inspect.player.clip
        player = inspect.player.item
        initial = player.matrices_at(0)
        assert any(not np.allclose(initial, player.matrices_at(clip.duration * x))
                   for x in (.2, .45, .75))
        page.grab().save(str(out / 'inspection.png'))
        animation = inspect._record['animation']
        data = dict(frozen=getattr(sys, 'frozen', False), sample=sample, skin=skin.name,
                    receiver=skin.base, animation=animation, frames=len(clip.poses),
                    parts=len(page.recipe.parts), actions=len(inspect._rows),
                    toolbar_visible=page.btn_events.isVisible())
        page.btn_inspect.click()
        app.processEvents()
        assert not page._inspection_active and page._assembled_bundle is rest
        (out / 'verification.json').write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding='utf-8')
        return 0
    finally:
        window.close()
