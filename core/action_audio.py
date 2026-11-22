"""Resolve animation audio notifies to locally installed Wwise media."""
import io
import struct
import subprocess
import sys
import tempfile
import wave
from functools import lru_cache
from pathlib import Path

import numpy as np

from core import loader
from core.action_props import ScenePackage
from core.game_text import asset_path


def read_package(path):
    blobs = loader.load_blobs(path)
    return ScenePackage(blobs['uasset'], blobs.get('uexp'), blobs.get('ubulk'), path)


def objects(package):
    for export in package.exports:
        if export.serial_size:
            yield (package.object_path(export.index+1), package.export_class(export),
                   package.read_properties(package.export_reader(export)))


def notify_entries(path):
    package = read_package(path)
    entries = {}
    sequences = []
    for export in package.exports:
        kind = package.export_class(export)
        if 'Notify' in kind:
            entries[package.object_path(export.index+1)] = package.read_properties(package.export_reader(export))
        elif kind in ('AnimSequence', 'AnimComposite', 'AnimMontage'):
            sequences.append(package.read_properties(package.export_reader(export)))
    for sequence in sequences:
        for notify in sequence.get('Notifies', ()):
            entry = entries.get(notify.get('Notify')) or entries.get(notify.get('NotifyStateClass'))
            if entry:
                yield notify, entry


def decoder_path():
    base = Path(getattr(sys, '_MEIPASS', Path(__file__).resolve().parents[1]))
    return base/'assets'/'audio-decoder'/'vgmstream-cli.exe'


def _wem_bytes(path):
    blobs = loader.load_blobs(path)
    for kind in ('ubulk', 'uexp', 'uasset'):
        data = blobs.get(kind) or b''
        pos = data.find(b'RIFF')
        if pos >= 0 and data[pos+8:pos+12] == b'WAVE':
            end = pos+8+struct.unpack_from('<I', data, pos+4)[0]
            if pos+12 < end <= len(data):
                return data[pos:end]
    raise ValueError('本机资源缺少完整的 Wwise 音频数据')


@lru_cache(maxsize=12)
def _decode_media(installation, path):
    executable = decoder_path()
    if not executable.is_file():
        raise FileNotFoundError('缺少 Wwise 音频解码组件')
    with tempfile.TemporaryDirectory(prefix='vertexviewer-audio-') as temp:
        source = Path(temp)/'source.wem'
        output = Path(temp)/'decoded.wav'
        source.write_bytes(_wem_bytes(path))
        result = subprocess.run([str(executable), '-i', '-D', '2', '-o', str(output), str(source)],
                                capture_output=True, timeout=20,
                                creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        if result.returncode or not output.is_file():
            raise ValueError('无法解码该 Wwise 音频')
        with wave.open(str(output), 'rb') as wav:
            rate, channels = wav.getframerate(), wav.getnchannels()
            if wav.getsampwidth() != 2 or channels not in (1, 2) or not 8000 <= rate <= 192000:
                raise ValueError('不支持的音频格式')
            raw = wav.readframes(min(wav.getnframes(), 60*rate))
    pcm = np.frombuffer(raw, '<i2').reshape(-1, channels)
    if rate != 48000:
        positions = np.arange(round(len(pcm)*48000/rate))*rate/48000
        pcm = np.column_stack([np.interp(positions, np.arange(len(pcm)), col) for col in pcm.T])
    return pcm


def _event_media(ref):
    path = asset_path(ref)
    if not path:
        return []
    if '/WwiseAudio/GPEvents/' in path:
        objects_gp = list(objects(read_package(path)))
        short_id = next((v.get('ShortID') for _, k, v in objects_gp if k == 'GPAudioEventAsset'), None)
        candidate = path.replace('/WwiseAudio/GPEvents/', '/WwiseAudio/Events/', 1)
        records = list(objects(read_package(candidate)))
        if short_id is None or not any(k == 'AkAudioEvent' and v.get('ShortID') == short_id for _, k, v in records):
            raise ValueError('未找到与事件 ID 对应的音库')
    else:
        records = list(objects(read_package(path)))
    refs = list(dict.fromkeys(asset_path(ref) for _, kind, values in records if kind == 'AkAudioEventData'
                              for ref in values.get('MediaList', ()) if asset_path(ref)))
    if not refs:
        raise ValueError('音频事件缺少可播放媒体')
    return refs


def load_action_audio(entries, duration, cancel=None):
    duration = max(0, min(float(duration), 60))
    mixed = np.zeros((round(duration*48000), 2), np.float32)
    count, notes = 0, []
    for notify, entry in entries:
        if cancel and cancel.is_set():
            raise InterruptedError('已取消音效加载')
        if entry.get('bOnlyFPP') or entry.get('OnlyFPP'):
            continue
        ref = entry.get('BeginAudioEvent') or entry.get('Event') or entry.get('AudioEvent')
        if not ref or '/WwiseAudio/' not in str(ref):
            continue
        try:
            refs = _event_media(ref)
            if len(refs) != 1:
                raise ValueError('事件包含多个媒体，需由 Wwise 音库选择')
            pcm = _decode_media(loader.PAK_DIR, refs[0])
            start = max(0, round(float(notify.get('LinkValue', 0))*48000))
            length = min(len(pcm), len(mixed)-start)
            limit = float(notify.get('Duration', 0))
            if entry.get('EndAudioEvent') not in (None, 'None') and limit > 0:
                length = min(length, round(limit*48000))
            if length > 0:
                mixed[start:start+length] += pcm[:length]
                count += 1
        except (OSError, RuntimeError, ValueError, KeyError, EOFError, wave.Error, subprocess.SubprocessError) as exc:
            notes.append(f"{str(ref).rsplit('.', 1)[-1]}：{exc}")
    if not count:
        return b'', 0, notes
    destination = io.BytesIO()
    with wave.open(destination, 'wb') as wav:
        wav.setparams((2, 2, 48000, 0, 'NONE', 'not compressed'))
        wav.writeframes(np.clip(mixed, -32768, 32767).astype('<i2').tobytes())
    return destination.getvalue(), count, notes
