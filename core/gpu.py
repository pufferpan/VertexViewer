"""Windows per-application GPU preference and DXGI adapter inventory.

An OpenGL context reports the device actually chosen by the driver. Windows
preferences are requests for the next process, not an in-place adapter switch.
"""
import ctypes
import json
import os
from pathlib import Path
import sys
import uuid

REGISTRY_PATH = r'Software\Microsoft\DirectX\UserGpuPreferences'


def config_path():
    return Path(os.environ.get('LOCALAPPDATA', str(Path.home()))) / 'VertexViewer' / 'config.json'


def read_config():
    try:
        return json.loads(config_path().read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return {}


def preference():
    value = read_config().get('gpu_preference', 0)
    return value if type(value) is int and value in (0, 1, 2) else 0


def merge_preference(value, selected):
    if type(selected) is not int or selected not in (0, 1, 2):
        raise ValueError('无效的显卡偏好')
    parts = [p for p in str(value).split(';') if p and p.split('=', 1)[0].strip().casefold() != 'gpupreference']
    return ';'.join(parts+[f'GpuPreference={selected}'])+';'


def write_windows_preference(selected, executable=None):
    if sys.platform != 'win32':
        raise OSError('显卡偏好设置仅支持 Windows')
    if executable is None and not getattr(sys, 'frozen', False):
        raise OSError('源码运行共用 Python 进程，请使用打包版设置显卡偏好。')
    import winreg
    target = str(Path(executable or sys.executable).resolve())
    with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, REGISTRY_PATH, 0,
                           winreg.KEY_QUERY_VALUE | winreg.KEY_SET_VALUE) as key:
        try:
            old, _ = winreg.QueryValueEx(key, target)
        except FileNotFoundError:
            old = ''
        winreg.SetValueEx(key, target, 0, winreg.REG_SZ, merge_preference(old, selected))
    return target


def save_preference(selected):
    target = write_windows_preference(selected)
    cfg = read_config()
    cfg['gpu_preference'] = selected
    path = config_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix('.'+uuid.uuid4().hex+'.tmp')
    tmp.write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding='utf-8')
    os.replace(tmp, path)
    return target


def apply_saved_preference():
    if sys.platform == 'win32' and getattr(sys, 'frozen', False) and 'gpu_preference' in read_config():
        write_windows_preference(preference())


def adapters():
    """DXGI's actual preference order; no vendor-name or VRAM ranking guesses."""
    if sys.platform != 'win32':
        return []

    class Guid(ctypes.Structure):
        _fields_ = [('bytes', ctypes.c_ubyte*16)]

    class Luid(ctypes.Structure):
        _fields_ = [('low', ctypes.c_uint32), ('high', ctypes.c_int32)]

    class Desc(ctypes.Structure):
        _fields_ = [('name', ctypes.c_wchar*128), ('vendor', ctypes.c_uint32),
                    ('device', ctypes.c_uint32), ('subsystem', ctypes.c_uint32),
                    ('revision', ctypes.c_uint32), ('vram', ctypes.c_size_t),
                    ('system', ctypes.c_size_t), ('shared', ctypes.c_size_t),
                    ('luid', Luid), ('flags', ctypes.c_uint32)]

    def guid(value):
        return Guid((ctypes.c_ubyte*16).from_buffer_copy(uuid.UUID(value).bytes_le))

    def method(obj, slot, result, *args):
        table = ctypes.cast(obj, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p))).contents
        return ctypes.WINFUNCTYPE(result, ctypes.c_void_p, *args)(table[slot])

    factory = ctypes.c_void_p()
    result = {}
    try:
        create = ctypes.WinDLL('dxgi').CreateDXGIFactory1
        create.argtypes = [ctypes.POINTER(Guid), ctypes.POINTER(ctypes.c_void_p)]
        create.restype = ctypes.c_long
        iid = guid('c1b6694f-ff09-44a9-b03c-77900a0a1d17')
        if create(ctypes.byref(iid), ctypes.byref(factory)) < 0:
            return []
        adapter_iid = guid('29038f61-3839-4626-91fd-086879011a05')
        enumerate_ = method(factory, 29, ctypes.c_long, ctypes.c_uint, ctypes.c_uint,
                            ctypes.POINTER(Guid), ctypes.POINTER(ctypes.c_void_p))
        for pref in (2, 1):
            for index in range(32):
                adapter = ctypes.c_void_p()
                if enumerate_(factory, index, pref, ctypes.byref(adapter_iid), ctypes.byref(adapter)) < 0:
                    break
                try:
                    desc = Desc()
                    if method(adapter, 10, ctypes.c_long, ctypes.POINTER(Desc))(adapter, ctypes.byref(desc)) < 0 or desc.flags & 2:
                        continue
                    key = f'{desc.luid.high & 0xffffffff:08x}:{desc.luid.low:08x}'
                    rec = result.setdefault(key, dict(name=desc.name, luid=key, vram=int(desc.vram)))
                    rec['high_performance' if pref == 2 else 'power_saving'] = index == 0
                finally:
                    method(adapter, 2, ctypes.c_ulong)(adapter)
    except (OSError, AttributeError, ValueError):
        return []
    finally:
        if factory:
            method(factory, 2, ctypes.c_ulong)(factory)
    return list(result.values())


def choices(devices):
    def name(key):
        return next((d['name'] for d in devices if d.get(key)), '由 Windows 选择')
    return [('系统默认', 0), ('高性能 · '+name('high_performance'), 2),
            ('节能 · '+name('power_saving'), 1)]
