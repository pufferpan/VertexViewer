"""Exercise operator swaps, synchronized GLB export and real navigation consent."""
import numpy as np
from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication, QDialog


def check_hands(window, page, wait, out):
    picker = page.operator_picker
    assert picker.isEnabled()
    page._seek(2.)
    original = page.player.hands_source
    camera = np.array(page.player.camera_pose())
    selected = []
    for label in ('蜂医', '露娜', '动作原配手臂', '威龙'):
        index = picker.findText(label)
        assert index >= 0, label
        picker.setCurrentIndex(index)
        wait(lambda: page._operator_worker is None and page.player is not None)
        assert not page._playing and page.seconds == 2., (page._playing,page.seconds)
        assert picker.currentText() == label, page.status.text()
        np.testing.assert_allclose(camera, page.player.camera_pose(), atol=1e-6)
        mesh = page.player.hands_source.mesh
        if index:
            assert mesh.pak_path == picker.currentData()
            selected.append(mesh.name)
        else:
            assert page.player.hands_source is original
    assert len(set(selected)) == len(selected)
    window.grab().save(str(out/'operator-inspection.png'))
    return selected


def check_navigation(window, wait, out):
    from app.disclaimer import DisclaimerDialog
    page = window.gunsmith_page
    window.switchTo(window.materials_page)
    prompts = []
    for consent in (False, True, False):
        errors = []
        def answer():
            dialog = QApplication.activeModalWidget()
            if not isinstance(dialog, DisclaimerDialog):
                QTimer.singleShot(20, answer)
                return
            try:
                assert page.workspace.isHidden() and not dialog.proceed.isEnabled()
                dialog.entry.setText(dialog.code)
                dialog.accept()
                assert dialog.isVisible() and not dialog.proceed.isEnabled()
                bar = dialog.document.verticalScrollBar()
                assert bar.maximum() > 0
                bar.setValue(bar.maximum())
                dialog.entry.setText('XXXXXX')
                assert not dialog.proceed.isEnabled()
                dialog.entry.setText(dialog.code)
                assert dialog.proceed.isEnabled()
                prompts.append(dialog.code)
                if consent:
                    dialog.proceed.click()
                else:
                    dialog.reject()
            except BaseException as exc:
                errors.append(exc)
                dialog.reject()
        QTimer.singleShot(30, answer)
        window.switchTo(page)
        wait(lambda: bool(errors) or not window._gunsmith_prompt_open and (
            page.workspace.isVisible() if consent else window.current_page() is window.materials_page))
        if errors:
            raise errors[0]
        if consent:
            window.switchTo(window.materials_page)
    assert len(prompts) == 3 and len(set(prompts)) == 3
