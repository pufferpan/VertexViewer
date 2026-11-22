"""Resolve display materials from their own game textures, UVs and timing."""
from dataclasses import dataclass
import os

from .types import WeaponSurfaceEffect
from .weapon_effects import _defaults

IDENTITY = (1., 1., 0., 0.)


@dataclass(frozen=True)
class PropScreen:
    kind: str
    parameters: dict

    def controls(self, curves):
        p = self.parameters
        def value(name, default):
            return curves.get(name, p.get(name, default))
        return (value("screenzoom", 1.), value("screenxpan", 0.), value("screenypan", 0.),
                value("globalbrightness", value("emissiveintensity", value("screenintensity", 1.))))


def configure(mat):
    from . import loader
    if "/props/" not in mat.pak_path.casefold():
        return False
    textures = {k.casefold(): v for k, v in mat.texture_params.items()}
    parent = mat.parent.casefold()
    if "maintex_flipbook" in textures:
        kind, primary = "radio", "maintex_flipbook"
    elif "screenmap" in textures:
        kind, primary = "atlas", "screenmap"
    elif "screentex" in textures:
        kind, primary = ("monitor" if "medical_screen" in parent else "map"), "screentex"
    elif "flipbook_02_tex" in textures and "flipbook_01_tex" in textures:
        kind, primary = "geiger", "flipbook_02_tex"
    elif "ventilator" in parent and "texture01" in textures:
        kind, primary = "ventilator", "texture02"
    elif "defusekit" in parent and "backgroundtex" in textures:
        kind, primary = "keypad", "numbertex"
    else:
        return False
    directory = os.path.dirname(mat.pak_path)
    path = loader.resolve_asset(mat.parent, directory)
    params = dict(_defaults(path)) if path else {}
    params.update(textures)
    for group in (mat.scalar_params, mat.vector_params):
        params.update((k.casefold(), v) for k, v in group.items())

    def texture(name):
        ref = params.get(name)
        return loader.resolve_texture_ref(ref, directory) if isinstance(ref, str) and ref else ""

    pattern = texture(primary)
    if not pattern or (kind == "radio" and not params.get("switcher_maintex_flipbook", 1)):
        return False
    base = texture({"ventilator": "texture01", "keypad": "backgroundtex"}.get(kind, primary))
    if not base:
        return False
    columns = rows = 1
    speed = 0.
    uv = params.get("screenuvtransform", IDENTITY)
    motion = (0., 0., 0., 0.)
    second = ""
    if kind in ("atlas", "radio", "geiger"):
        x, y, s = {"atlas": ("xframes", "yframes", "speed"),
                   "radio": ("maintex_flipbook_colums", "maintex_flipbook_row", "maintex_flipbook_loopspeed"),
                   "geiger": ("flipbook_02_x", "flipbook_02_y", "flipbook_02_loop_speed")}[kind]
        columns, rows = (max(1, min(1024, round(params.get(key, 1)))) for key in (x,y))
        speed = params.get(s, 0.) * columns * rows
        if kind == "geiger":
            second, uv = texture("flipbook_01_tex"), params.get("flipbook_02_uv", IDENTITY)
        elif kind == "atlas":
            second = texture("poweronmap")
    elif kind == "monitor":
        motion = tuple(params.get(k, 0.) for k in ("y_speed","z_speed","w_speed")) + (0.,)
    elif kind == "ventilator":
        second = texture("texture03")
        motion = (params.get("breathspeed", 0.), params.get("numberspeed", 0.), 0., 0.)
    mat.prop_screen = PropScreen(kind, params)
    mat.base_color_texture = mat.emissive_texture = base
    mat.base_color = (1., 1., 1., 1.)
    mat.metallic = params.get("screenmetallic", params.get("metallic", 0.))
    mat.roughness = params.get("screenroughness", params.get("roughness", .25))
    mat.emissive = (1., 1., 1.)
    mat.weapon_effect = WeaponSurfaceEffect(mode=9, pattern_texture=pattern, mask_texture=second or "",
        pattern_srgb=kind != "monitor", screen=(columns, rows, speed), shape=uv,
        motion=motion, emission=tuple(params.get("color", params.get("tintcolor", (1.,1.,1.)))[:3]))
    return True
