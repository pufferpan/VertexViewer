"""Check the production artwork, automatic roll, member messages and return action."""
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


def run(output):
    from unittest.mock import patch
    from PySide6.QtCore import QElapsedTimer, QEvent, QEventLoop, QRect, Qt, QTimer
    from PySide6.QtGui import QDesktopServices, QKeyEvent
    from PySide6.QtWidgets import QApplication, QLabel, QPushButton
    from app.credits import CreditsWindow
    from app.fluent_api import apply_dark_palette, apply_fluent_theme
    from core.game_profiles import home
    from core.version import stamp

    app = QApplication.instance() or QApplication([])
    app.setQuitOnLastWindowClosed(False)
    apply_fluent_theme(True)
    apply_dark_palette(app, True)

    def wait(ms):
        loop = QEventLoop()
        QTimer.singleShot(ms, loop.quit)
        loop.exec()

    config = home() / "config.json"
    before = config.read_bytes() if config.exists() else None
    out = Path(output)
    out.mkdir(parents=True, exist_ok=True)
    expected = ['HL-Flame', '或记', 'LeaveN1ght', 'TF-注册表', 'William730', '夏初辰',
                '夕枫明月', '姓邓的小馒头', '尤里的喵卡雷龙', '圆润的比尔']
    window = CreditsWindow()
    window.setAttribute(Qt.WA_DontShowOnScreen)
    finished = []
    window.finished.connect(lambda: finished.append(True))
    window.start()
    native = QRect(window.geometry())
    assert window.scroll.verticalScrollBar().value() == 0
    wait(850)
    assert window._opened and window.geometry() == native and window.surfaceRect == window.rect()
    assert [e['name'] for e in window.entries] == expected
    assert all(not p.isNull() for p in (window.art.intro, window.art.team, window.art.banner))
    labels = window.members.findChildren(QLabel)
    assert all(l.textFormat() == Qt.PlainText for l in labels)
    assert all(any(l.text() == row['description'] for l in labels) for row in window.entries
               if not row['description'].startswith('https://'))
    links = window.members.findChildren(QPushButton, "memberLink")
    assert len(links) == 1
    with patch.object(QDesktopServices, 'openUrl', return_value=True) as opened:
        links[0].click()
        assert opened.call_args.args[0].toString() == 'https://github.com/XDDXMT'

    scroll = window.scroll.verticalScrollBar()
    view = window.scroll.viewport()

    def back_in_view():
        return view.rect().contains(window.back_button.mapTo(view, window.back_button.rect().center()))

    assert 0 < scroll.value() < scroll.maximum() and not back_in_view()
    window.grab().save(str(out / 'credits-top.png'))
    elapsed = QElapsedTimer()
    elapsed.start()
    middle = False
    while scroll.value() < scroll.maximum() and elapsed.elapsed() < 90000:
        wait(100)
        if not middle and scroll.value() >= scroll.maximum() / 2:
            window.grab().save(str(out / 'credits-middle.png'))
            middle = True
    assert middle and scroll.value() == scroll.maximum() and back_in_view()
    wait(160)
    assert scroll.value() == scroll.maximum() and window.isVisible()
    window.grab().save(str(out / 'credits-bottom.png'))
    for width, height in [(730, 580), (1400, 800)]:
        window.resize(width, height)
        wait(200)
        scroll.setValue(scroll.maximum())
        assert not window.scroll.horizontalScrollBar().maximum() and back_in_view()
        assert all(l.height() >= l.heightForWidth(l.width()) for _, l in window.rows if isinstance(l, QLabel))
    window.back_button.click()
    wait(420)
    assert not window.isVisible() and finished == [True]

    early = CreditsWindow()
    early.setAttribute(Qt.WA_DontShowOnScreen)
    early.start()
    wait(850)
    bar = early.scroll.verticalScrollBar()
    QApplication.sendEvent(early.scroll, QKeyEvent(QEvent.KeyPress, Qt.Key_Down, Qt.NoModifier))
    paused_at = bar.value()
    wait(400)
    assert bar.value() == paused_at
    wait(1500)
    assert bar.value() > paused_at
    QApplication.sendEvent(bar, QKeyEvent(QEvent.KeyPress, Qt.Key_End, Qt.NoModifier))
    wait(1800)
    assert bar.value() == bar.maximum() and early.roll.state() == early.roll.State.Stopped
    early.close()
    wait(420)
    assert not early.isVisible() and before == (config.read_bytes() if config.exists() else None)
    window.deleteLater()
    early.deleteLater()
    app.processEvents()
    report = dict(version=stamp(), entries=len(expected), names_in_order=expected, literal_messages=True,
                  github_link=True, automatic_scroll_to_bottom=True, bottom_return=True,
                  manual_scroll=True, auto_resume=True, responsive_layout=True, settings_unchanged=True)
    (out / 'credits-verification.json').write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
    print(json.dumps(report, ensure_ascii=False), flush=True)
    return 0


if __name__ == '__main__':
    raise SystemExit(run(sys.argv[1] if len(sys.argv) > 1 else 'work/credits-source'))
