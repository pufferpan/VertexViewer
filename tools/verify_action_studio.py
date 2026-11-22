"""Exercise the real character page and its audio, particles and skill props."""
import json
import sys
import time
from pathlib import Path

import numpy as np
from PySide6.QtWidgets import QApplication
from PySide6.QtMultimedia import QAudioBufferOutput, QAudioFormat, QMediaPlayer

from app.main_window import VertexViewerWindow
from core import loader, cnnames
from core.game_text import scan
from exporters.animation_glb import export_animation


def wait(app, predicate, timeout=60):
    end = time.monotonic()+timeout
    while not predicate() and time.monotonic() < end:
        app.processEvents()
        time.sleep(.015)
    assert predicate(), 'Timed out waiting for action preview'


def run(output, case):
    app = QApplication.instance() or QApplication([])
    destination = Path(output).resolve()
    destination.mkdir(parents=True, exist_ok=True)
    scan()
    cnnames.load(force=True)
    samples = {
        'birthday': ('F_Luna_014_Body_3P_HD', '庆生', 'Emote_All_O8635_um_B', 5),
        'coffee': ('F_Luna_014_Body_3P_HD', '真的美式', 'Emote_Luna_Drink_coffee_B', 4.5),
        'repair': ('M_Terry_018_Body_3P_HD', '模型维修', 'M_3P_Terry_RepairModel_B_stand', 4),
        'repair-prone': ('M_Terry_018_Body_3P_HD', '模型维修', 'M_3P_Terry_RepairModel_B_Prone', 4),
        'football': ('M_Terry_018_Body_3P_HD', '橄榄球', 'Emote_Terry_USFootball_B', 4),
    }
    model_stem, title, action_stem, seconds = samples[case]
    model = next(path for path in loader.catalog() if path.endswith('/'+model_stem+'.uasset'))

    window = VertexViewerWindow(auto_build=False, viewer='gl')
    window.resize(1360, 870)
    window.show()
    page = window.character_page
    samples_received = {'frames': 0, 'peak': 0}
    fmt = QAudioFormat()
    fmt.setChannelCount(2)
    fmt.setSampleRate(48000)
    fmt.setSampleFormat(QAudioFormat.Int16)
    tap = QAudioBufferOutput(fmt, page)

    def measure(buffer):
        if buffer.isValid() and buffer.byteCount():
            pcm = np.frombuffer(buffer.constData(), dtype='<i2').astype(np.int32)
            samples_received['peak'] = max(samples_received['peak'], int(np.abs(pcm).max()))
            samples_received['frames'] += buffer.frameCount()

    tap.audioBufferReceived.connect(measure)
    page._sound.setAudioBufferOutput(tap)
    window.switchTo(page)
    page.begin_selection(model)
    page._start(model, True)
    wait(app, lambda: page._worker is None, 120)
    assert page._source_bundle, page.status.text()
    page.search.setText(title)
    app.processEvents()
    selected = next((i for i, row in enumerate(page._shown) if row[0].endswith('/'+action_stem+'.uasset')), None)
    if selected is None:
        page.search.setText(action_stem)
        selected = next(i for i, row in enumerate(page._shown) if row[0].endswith('/'+action_stem+'.uasset'))
    page.table.selectRow(selected)
    page._load_selected()
    wait(app, lambda: page._worker is None, 120)
    assert page.player, page.status.text()
    assert page.player.gpu_skinning, page.gpu_label.text()
    record = page._record
    report = dict(frozen=bool(getattr(sys, 'frozen', False)), case=case, selected=page.status.text(),
                  gpu=page.viewport.inner.gl_info['renderer'],
                  audio_tracks=record['audio_count'], emitters=len(record['effects']),
                  items=len(page.player.props), notes=page.status.toolTip())
    assert report['items'] >= 1, report

    if case in ('birthday', 'coffee'):
        assert record['audio_count'] == 1 and record['audio'].startswith(b'RIFF'), report
        # Let the decoded audio reach the physical output queue before testing seeks.
        wait(app, lambda: page._sound.isSeekable() and page._sound.position() > 2500
             and samples_received['peak'] > 32, 12)
        assert not page._audio_output.device().isNull() and not page._audio_output.isMuted()
        assert page._audio_output.volume() > 0
        report['output_device'] = page._audio_output.device().description()
        report['pcm_peak'] = samples_received['peak']
        report['pcm_frames'] = samples_received['frames']
        page.play_sound.setChecked(False)
        wait(app, lambda: page._sound.playbackState() == QMediaPlayer.PausedState, 3)
        page.play_sound.setChecked(True)
        wait(app, lambda: page._sound.playbackState() == QMediaPlayer.PlayingState, 3)
        page._seek(seconds)
        wait(app, lambda: abs(page._sound.position()/1000-page.seconds) < .35 and page._sound.position() > 3000, 6)
        page._pause()
        wait(app, lambda: page._sound.playbackState() == QMediaPlayer.PausedState, 5)
        report['audio_checked'] = True
    else:
        page._pause()
    page._seek(seconds)
    if case.startswith('repair'):
        nested = [item for item in page.player.props if item['parent'] is not None]
        assert len(nested) == 1, report
        assert nested[0]['visible'], report
        assert np.isfinite(nested[0]['anchor']).all()
        report['nested_items'] = len(nested)
        if case == 'repair':
            exported = export_animation(page.player.source, page.player.clip, destination/'repair.glb', props=page.player.props)
            assert exported['actors'] == report['items']+1
            report['export'] = exported['actors']
    if case == 'coffee':
        assert len(record['effects']) == 2, report
        state = page.viewport.inner._state
        assert state.particles, report
        report['visible_particles'] = sum(len(batch[3]) for batch in state.particles)
        page.show_effects.setChecked(False)
        assert not state.particles
        page.show_effects.setChecked(True)
        assert state.particles
    for _ in range(15):
        app.processEvents()
        time.sleep(.015)
    assert not page.viewport.inner.gl_error, page.viewport.inner.gl_error
    window.grab().save(str(destination/'preview.png'))
    page.options_button.click()
    app.processEvents()
    assert page.options.isVisible()
    window.grab().save(str(destination/'settings.png'))
    window.close()
    (destination/'verification.json').write_text(json.dumps(report, ensure_ascii=False, indent=2), 'utf-8')
    print('PASS', report, flush=True)
    return 0


if __name__ == '__main__':
    import platform
    platform.machine = lambda: 'AMD64'
    raise SystemExit(run(sys.argv[1], sys.argv[2]))
