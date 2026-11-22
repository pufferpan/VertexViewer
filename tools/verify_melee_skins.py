"""Exercise melee filtering, the moving Polaris inlay and its actual inspection clip."""
import json
import sys
import time
from pathlib import Path

import numpy as np
from PySide6.QtGui import QImage
from PySide6.QtWidgets import QApplication


def run(output, *, operators=False):
    from app.main_window import VertexViewerWindow
    out = Path(output).resolve()
    out.mkdir(parents=True, exist_ok=True)
    app = QApplication.instance() or QApplication([])
    window = VertexViewerWindow(auto_build=True, viewer='gl')
    window.resize(1360, 860)
    window.show()
    browser = window.browser

    def wait(predicate, timeout=150):
        deadline = time.monotonic() + timeout
        while not predicate() and time.monotonic() < deadline:
            app.processEvents()
            time.sleep(.02)
        assert predicate(), browser.count_label.text()

    try:
        wait(lambda: browser.is_ready)
        browser.category_picker.setCurrentIndex(browser.category_picker.findData('刀皮'))
        assert browser.series_picker.isVisible()
        series = sorted({s.series for s in browser.melee.values()})
        assert '北极星' in series and '处刑者' in series
        browser.series_picker.setCurrentIndex(browser.series_picker.findData('北极星'))
        browser.search.setText('北极星')
        assert len(browser._card_items) == 1, browser._card_items
        card = browser._card_items[0]
        assert card['title'] == '北极星' and card['vpath'].endswith('_1P.uasset'), card
        browser.select_model(card['vpath'])
        wait(lambda: window.current_vpath == card['vpath'] and window.library_page.melee_button.isVisible())
        view = window.viewport.inner
        effect = window.bundle.materials[0].weapon_effect
        assert effect.mode == 4 and effect.animated and view._effect_timer.isActive()
        assert any(t.pak_path == effect.pattern_texture for t in window.bundle.textures)
        view._state.camera.yaw = 25
        view._state.camera.pitch = 10
        app.processEvents()
        view._effect_timer.stop()
        def frame(t, name):
            view._state.effect_time = t
            img = view.grabFramebuffer().convertToFormat(QImage.Format_RGBA8888)
            assert not img.isNull() and not view.gl_error, view.gl_error
            if name:
                img.save(str(out / name))
            return np.frombuffer(img.constBits(), np.uint8).reshape(img.height(), img.width(), 4)[:,:,:3].copy()
        a, b = frame(.25, 'polaris-1.png'), frame(2.0, 'polaris-2.png')
        repeat = frame(2.0, '')
        def changed(x, y):
            return int((np.abs(x.astype(int)-y).max(axis=2) > 6).sum())
        pixels = changed(a, b)
        noise = changed(b, repeat)
        assert pixels > max(60, 5*noise), (pixels, noise)
        window.grab().save(str(out / 'library.png'))
        window.library_page.melee_button.click()
        page = window.inspection_page
        wait(lambda: page.player is not None and page._worker is None)
        page._pause()
        clip = page.player.clip
        assert page.player.body is not None and page.player.camera_pose() is not None, page.status.text()
        assert page.view_mode.currentIndex() == 0
        assert 'polaris' in clip.name.casefold() and 'inspect' in clip.name.casefold()
        assert clip.duration > 1 and len(clip.poses) > 2
        if operators:
            from tools.verify_operator_workflow import check_hands
            operators_checked = check_hands(window, page, wait, out)
        page._seek(0.)
        window.grab().save(str(out / 'first-person.png'))
        from core.inspection_scene import InspectionScene
        cpu = InspectionScene(page.player.source, clip, page.player.hands_source, page.player.track)
        assert page.player.gpu_skinning
        matrices = []
        for t in (0., clip.duration*.25, clip.duration*.55):
            page._seek(t)
            matrices.append(np.asarray(page.player.item.world).copy())
            cpu.sample(t)
            lod = page.player.display.mesh.lods[0]
            stride = slice(None,None,17)
            positions = lod.positions[stride]
            palette = page.player.skin_matrices[lod.bone_indices[stride]]
            posed = np.einsum('nvij,nj->nvi',palette[:,:,:3,:3],positions)+palette[:,:,:3,3]
            weights = lod.bone_weights[stride]
            actual = np.sum(posed*weights[...,None],axis=1)/np.maximum(weights.sum(axis=1,keepdims=True),1e-9)
            np.testing.assert_allclose(actual,cpu.display.mesh.lods[0].positions[stride],atol=3e-5)
            np.testing.assert_allclose(page.player.camera_pose(), cpu.camera_pose(),atol=1e-6)
        assert any(not np.allclose(matrices[0], m) for m in matrices[1:])
        window.grab().save(str(out / 'inspection.png'))
        from app.model_drag import prepare_drop_file
        from exporters.animation_glb import export_animation
        still = prepare_drop_file(window.bundle, card['vpath'], out / 'drag')
        action = out / 'inspection.glb'
        export_animation(page.player.source, clip, action, hands=page.player.hands_source, track=page.player.track)
        import struct
        for path in (still, action):
            with open(path, 'rb') as glb:
                size = struct.unpack_from('<I', glb.read(20), 12)[0]
                doc = json.loads(glb.read(size))
            assert 'KHR_animation_pointer' in doc['extensionsUsed']
            assert any('emissiveTexture' in m for m in doc['materials'])
            if path == action:
                assert doc['cameras'] and len(doc['skins']) == 2
                if operators:
                    assert any(m['name'] == page.player.hands_source.mesh.name for m in doc['meshes'])
        window.switchTo(window.library_page)
        browser.search.clear()
        other = {}
        for name in ('暗星', '重塑', '黑鹰'):
            browser.series_picker.setCurrentIndex(browser.series_picker.findData(name))
            card = browser._card_items[0]
            assert card['title'] == name, card
            browser.select_model(card['vpath'])
            wait(lambda: window.current_vpath == card['vpath'])
            app.processEvents()
            view._effect_timer.stop()
            first, second = frame(.25, ''), frame(2.0, '')
            other[name] = changed(first, second)
            assert (other[name] > 30) if name != '黑鹰' else (other[name] < 10), (name, other)
        report = dict(frozen=bool(getattr(sys,'frozen',False)), series=series,
            mesh_views=len(browser.melee), clip=clip.name, seconds=clip.duration, frames=len(clip.poses),
            changed_pixels=pixels, repeated_frame_noise=noise, other_changed_pixels=other,
            gpu=view.gl_info['renderer'], first_person=True, glb_emission_animation=True)
        if operators:
            from tools.verify_operator_workflow import check_navigation
            check_navigation(window, wait, out)
            report['operators'] = operators_checked
        (out / 'verification.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),'utf-8')
        print('PASS',report,flush=True)
    finally:
        window.close()
    return 0


if __name__ == '__main__':
    import platform
    platform.machine=lambda:'AMD64'
    raise SystemExit(run(sys.argv[1]))
