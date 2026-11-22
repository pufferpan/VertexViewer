"""Exercise the packaged UI's manual event triggers on local game assets."""
import json
from pathlib import Path
import sys
import time

import numpy as np
from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication, QMenu

from app.main_window import VertexViewerWindow
from core import items, weapon_skins


SAMPLES = {
    "m250": (18040000003, 11743, ("kill", "combo", "inspect")),
    "mp7": (18020000010, 11726, ("kill", "combo", "fire")),
    "scarh": (18010000021, 10844, ("kill", "inspect")),
}


def _wait(app, test, timeout=25):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        app.processEvents()
        if test():
            return True
        time.sleep(.014)
    return False


def run(output, sample):
    app = QApplication.instance() or QApplication([])
    weapon, cfg, keys = SAMPLES[sample]
    out = Path(output).resolve()
    out.mkdir(parents=True, exist_ok=True)

    window = VertexViewerWindow(auto_build=False, viewer="gl")
    try:
        window.resize(1450, 900)
        window.show()
        page = window.gunsmith_page
        window.switchTo(page)
        base = items.resolve(weapon)
        skin = next(s for s in weapon_skins.list_skins(base) if s.appearance == cfg)
        page._set_base(base)
        page.skin_combo.setCurrentIndex(page.skin_combo.findData(skin.id))
        page.btn_skin.click()
        view = page.viewport.inner
        assert page.btn_events.isEnabled(), page.status.text()
        assert _wait(app, lambda: view._renderer is not None), view.gl_error
        view._state.camera.yaw = 0
        view._state.camera.pitch = 8
        page.viewport.inner.update()
        app.processEvents()
        page.grab().save(str(out / "gunsmith.png"))
        controller = page.event_preview
        events = {event.key: event for event in controller.options()}
        assert set(keys).issubset(events), list(events)
        reports = {}
        for key in keys:
            event = events[key]
            rest = page._assembled_bundle
            # Exercise the visible menu and its QAction signal.
            def select():
                menu = QApplication.activePopupWidget()
                if isinstance(menu, QMenu):
                    action = next(a for a in menu.actions() if a.text() == event.title)
                    action.trigger()
                    menu.close()
            QTimer.singleShot(200, select)
            page.btn_events.click()
            assert _wait(app, lambda: controller._prepared is not None or controller._worker is None), page.status.text()
            prepared = controller._prepared
            assert prepared is not None, page.status.text()
            controller._timer.stop()
            view._effect_timer.stop()
            controller._frame(.04)
            first = view.grabFramebuffer()
            a = np.frombuffer(first.constBits(), dtype=np.uint8).copy()
            controller._frame(min(.45, event.duration * .75))
            pic = view.grabFramebuffer()
            b = np.frombuffer(pic.constBits(), dtype=np.uint8).copy()
            pic.save(str(out / f"{key}.png"))
            assert not view.gl_error, view.gl_error
            changed = int(np.count_nonzero(np.abs(a.astype(np.int16)-b.astype(np.int16)) > 5))
            reports[key] = dict(title=event.title, screens=len(controller._screen_targets),
                                flow=len(controller._flow_targets), emitters=len(prepared.emitters),
                                muzzle=controller._anchor is not None, audio=bool(prepared.audio),
                                glitch=any(prepared.glitch), changed_channels=changed,
                                missing=list(prepared.missing))
            if key == "fire":
                assert prepared.emitters and controller._anchor is not None, reports[key]
            elif key == "inspect" and sample == "m250":
                assert any(prepared.glitch) and changed > 20, reports[key]
            else:
                assert controller._screen_targets, reports[key]
                if key == "combo":
                    assert controller._flow_targets and event.count == 5, reports[key]
            controller.stop()
            assert page._assembled_bundle is rest and view._state.mesh is rest.mesh
            assert not view._state.event_effects and not view._state.particles and not any(view._state.event_glitch)
        (out / "verification.json").write_text(json.dumps(
            dict(frozen=getattr(sys, "frozen", False), sample=sample, skin=skin.name,
                 options=list(events), events=reports, gpu=view.gl_info["renderer"]),
            ensure_ascii=False, indent=2), encoding="utf-8")
        return 0
    finally:
        window.close()
