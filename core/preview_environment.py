"""Linear HDR reflection probes and diffuse lighting from the game's display rooms."""
from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache
import struct

import numpy as np

from . import loader
from .texture import _find_pixel_format
from tools.mini_upk import Upk, parse_properties


_DIRECTORY = "../../../DeltaForce/Content/Environment/MiniWorld/HDRI/"
_STUDIO = _DIRECTORY + "HDRI_Studio_01_HD.uasset"
_GUNSMITH = _DIRECTORY + "HDRI_Gunsmith_01_HD.uasset"
_AN252G = _DIRECTORY + "Operator/HDRI_Operator_AN252G_xl_HD.uasset"


@dataclass(frozen=True, eq=False)
class PreviewEnvironment:
    path: str
    size: int
    # Unsigned BC6H. Each level has six DDS/GL-ordered faces with no row flip.
    mips: tuple[tuple[bytes, ...], ...]
    # Evaluated in UE world axes with basis [1,y,z,x,xy,yz,3zz-1,xz,xx-yy].
    # Includes the SH constants and cosine convolution divided by pi.
    diffuse_sh: np.ndarray
    # Import metadata. The cooked SH and BC6H radiance already share one frame.
    rotation_degrees: float


def key_for_model(path: str) -> str:
    value = (path or "").replace("\\", "/").casefold()
    if "/deltaforce/content/" not in value and not value.startswith("/game/"):
        return ""
    if "an252g" in value and ("/charappear/" in value or "/characters" in value):
        return _AN252G
    if any(segment in value for segment in (
            "/weapons/", "/weapons_hd/", "/weaponappear/", "/weaponassemble/")):
        return _GUNSMITH
    # The general HD hero display and studio item lighting rigs reference this cube.
    return _STUDIO


def _parse(path: str, header: bytes, body: bytes) -> PreviewEnvironment:
    upk = Upk(header, body)
    export, = upk.exports_of_class("TextureCube")
    data = upk.export_data(export)
    props = {p.name: p for p in parse_properties(upk, data)[0]}
    if "bImportAsIBL" not in props or not props["bImportAsIBL"].extra.get("bool_value"):
        raise ValueError("TextureCube does not contain a cooked lighting probe")
    pixel_format, pos = _find_pixel_format(data)
    if pixel_format != "PF_BC6H" or pos is None or pos < 12:
        raise ValueError("Unsupported environment texture format")
    size, height, slices = struct.unpack_from("<3I", data, pos - 12)
    if size < 4 or size > 2048 or size != height or size & (size - 1) or slices & 0xffff != 6:
        raise ValueError("Invalid BC6H cube dimensions")
    cursor = pos + 4 + len(pixel_format) + 1
    first, count = struct.unpack_from("<2I", data, cursor)
    if first != 0 or not 1 <= count <= size.bit_length():
        raise ValueError("Invalid cube mip chain")
    cursor += 8
    mips = []
    for level in range(count):
        side = max(size >> level, 1)
        face_bytes = ((side + 3) // 4)**2 * 16
        cooked, flags, elements, length = struct.unpack_from("<4I", data, cursor)
        if cooked != 1 or not flags & 0x40 or length != elements or length != face_bytes * 6:
            raise ValueError("Invalid inline cube mip")
        cursor += 24  # Cooked flag and 32-bit bulk header including the 64-bit offset.
        end = cursor + length
        # BC texture headers record a minimum of one full 4x4 block for the final mips.
        sx, sy, depth = struct.unpack_from("<3I", data, end)
        if sx != sy or sx not in (side, max(4, side)) or depth != 1:
            raise ValueError("Cube mip size does not match its level")
        mips.append(tuple(data[i:i+face_bytes] for i in range(cursor, end, face_bytes)))
        cursor = end + 12

    _, has_sh, brightness = struct.unpack_from("<IIf", data, cursor)
    if has_sh != 1 or not np.isfinite(brightness):
        raise ValueError("Missing diffuse lighting coefficients")
    # FSHVectorRGB3 stores nine real SH coefficients for each channel.
    raw = np.frombuffer(data, dtype="<f4", count=27, offset=cursor + 12).reshape(3, 9).T
    if not np.isfinite(raw).all():
        raise ValueError("Invalid diffuse lighting coefficients")
    scale = np.array([.28209479, -.48860251 * 2/3, .48860251 * 2/3, -.48860251 * 2/3,
                      1.09254843/4, -1.09254843/4, .31539157/4, -1.09254843/4,
                      .54627422/4], dtype=np.float32)
    diffuse_sh = np.ascontiguousarray(raw * scale[:, None])
    diffuse_sh.flags.writeable = False
    rotation = struct.unpack("<f", props["IBLRotation"].value)[0] if "IBLRotation" in props else 0.0
    return PreviewEnvironment(path, size, tuple(mips), diffuse_sh, rotation)


@lru_cache(maxsize=6)
def _load(installation: str, path: str) -> PreviewEnvironment | None:
    try:
        return _parse(path, loader.read_entry(path), loader.read_entry(path[:-7] + ".uexp"))
    except (KeyError, IndexError, OSError, UnicodeError, RuntimeError, ValueError, struct.error):
        return None


def load_for_model(path: str) -> PreviewEnvironment | None:
    key = key_for_model(path)
    return _load(loader.PAK_DIR, key) if key else None


def clear_cache() -> None:
    _load.cache_clear()
