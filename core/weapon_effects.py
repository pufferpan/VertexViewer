"""Preview authored weapon-skin material parameters in the OpenGL renderer."""
from __future__ import annotations

from functools import lru_cache
import math
import os
import struct

from .types import WeaponSurfaceEffect


_FUNCTIONS = ("emissive", "flowmask", "screen", "texturedata", "diamond",
              "iridescence", "crystal", "pul", "digitalrain", "upgrades")
_MA1_TEXTURES = "/Game/MaterialLib/Materials/Weapon/Parent/Unique/Ma1/Textures/"
_EFFECT_KEYS = frozenset({
    "flowmaskspeed", "flowemissivecolor", "flowemissivecolor01",
    "panneemissivespeed", "panneremissivecolor", "flowcolor", "flowintensity",
    "starflashspeed", "gememissiveripplespeed", "pulseduration",
    "liquiddistortionintensity", "liquidcolor", "glassfresnelcolorhd",
    "modernknight_2b_emissiveflowspeed", "screenflowspeed", "screentexture",
    "emissivemap", "emissivemaskmap", "iridescencemap", "[iridescence]color",
})


@lru_cache(maxsize=256)
def _defaults(path: str) -> dict:
    from . import loader
    from .material import _fname_at, object_path
    from tools.mini_upk import Upk, parse_properties

    result = {}
    try:
        blobs = loader.load_blobs(path)
        upk = Upk(blobs["uasset"], blobs.get("uexp"))
    except (OSError, RuntimeError, KeyError, ValueError, struct.error):
        return result
    for export in upk.exports:
        cls = upk.class_name_of(export)
        if cls not in ("MaterialExpressionScalarParameter", "MaterialExpressionVectorParameter",
                       "MaterialExpressionTextureSampleParameter2D", "MaterialExpressionStaticSwitchParameter"):
            continue
        try:
            props = {p.name: p for p in parse_properties(upk, upk.export_data(export))[0]}
            name = _fname_at(upk, props["ParameterName"].value, 0)[0].casefold()
            value = props.get("DefaultValue")
            if cls == "MaterialExpressionScalarParameter":
                item = struct.unpack("<f", value.value)[0] if value else 0.0
            elif cls == "MaterialExpressionVectorParameter":
                item = struct.unpack("<4f", value.value) if value else (0, 0, 0, 1)
            elif cls == "MaterialExpressionStaticSwitchParameter":
                item = bool(value and value.extra.get("bool_value", False))
            else:
                item = object_path(upk, struct.unpack("<i", props["Texture"].value)[0])
            result.setdefault(name, item)
        except (AttributeError, IndexError, KeyError, ValueError, struct.error):
            continue
    return result


def clear_cache() -> None:
    _defaults.cache_clear()


def _parameters(material, authored: dict, parent: str) -> dict:
    from . import loader

    names = material.parent_parameter_names or ()
    functions = [
        ref for ref in names
        if ref.startswith("/Game/") and "/Weapon/Parent/Unique/" in ref
        and ref.rsplit("/", 1)[-1].casefold().startswith("mf_")
        and any(word in ref.rsplit("/", 1)[-1].casefold() for word in _FUNCTIONS)
    ]
    params = {}
    for ref in (parent, *functions):
        path = loader.resolve_asset(ref, os.path.dirname(material.pak_path))
        if path:
            for key, value in _defaults(path).items():
                params.setdefault(key, value)
    params.update(authored)
    return params


def configure(material) -> None:
    """Resolve only weapon effects with explicit parameters and usable textures."""
    from . import loader

    parent = material.parent
    lineage = (parent + "/" + material.pak_path).casefold()
    melee = "/weapons/melees/" in lineage or ("/weaponappear/" in lineage and "/knife_" in lineage)
    if not melee and "/weaponappear/" not in lineage and "/weapon/parent/unique/" not in lineage:
        return
    authored = {key.casefold(): val for group in (material.scalar_params, material.vector_params,
                                                 material.texture_params) for key, val in group.items()}
    parent_name = parent.rsplit("/", 1)[-1].casefold()
    declared = {key.casefold() for key in material.parent_parameter_names or ()}
    if not (melee or _EFFECT_KEYS.intersection(authored.keys() | declared)
            or "_gameboys2_2x_" in parent_name or "modernknight_2b" in parent_name):
        return
    params = _parameters(material, authored, parent)
    if params.get("noemissive"):
        return
    if melee:
        from .melee_effects import surface
        material.weapon_effect = surface(material, params)
        if material.weapon_effect is not None:
            return

    def scalar(key, default=0.0):
        value = params.get(key, default)
        return float(value) if isinstance(value, (int, float)) and math.isfinite(value) else default

    def color(*keys, gain=1.0):
        for key in keys:
            value = params.get(key)
            if isinstance(value, (list, tuple)) and len(value) >= 3 and all(map(math.isfinite, value[:4])):
                strength = value[3] if len(value) >= 4 else 1.0
                return tuple(min(32.0, max(0.0, c * strength * gain)) for c in value[:3])
        return (0.0, 0.0, 0.0)

    def texture(*keys, fallback=""):
        for value in (*(params.get(key) for key in keys), fallback):
            if not isinstance(value, str) or not value:
                continue
            if value.rsplit("/", 1)[-1].casefold().startswith("t_default"):
                continue
            path = loader.resolve_texture_ref(value, os.path.dirname(material.pak_path))
            if path:
                return path
        return ""

    if "gameboys2_2x_liquid" in parent_name:
        bubbles = texture(fallback=_MA1_TEXTURES + "T_Com_LiquidBubbles")
        if bubbles:
            tint = color("emissivecolor")
            if not any(tint):
                tint = color("liquidcolor", gain=scalar("liquidcolorbightness", .25))
            sizes = (scalar("large_bubblenoiseuvscale", 1.05),
                     scalar("small_bubblenoiseuvscale", 10))
            material.weapon_effect = WeaponSurfaceEffect(
                mode=1, pattern_texture=bubbles, emission=tint,
                motion=(.12, -.35, 0, scalar("liquiddistortionintensity", .25)),
                shape=(*sizes, scalar("large_bubblenoiseintensity", 1.5),
                       scalar("small_bubblenoiseintensity", .06)))
            return

    screen = texture("screentexture", "sequenceframe", "sequencetexture")
    if screen and not scalar("screenoff"):
        cols = min(64, max(1, int(scalar("xframes", 1))))
        rows = min(64, max(1, int(scalar("yframes", 1))))
        fps = scalar("framespersecond", scalar("framerate", scalar("fps", 8)))
        material.weapon_effect = WeaponSurfaceEffect(
            mode=2, pattern_texture=screen, emission=color("emissivecolor",
                                                         gain=scalar("emissiveintensity", 1)),
            screen=(cols, rows, max(1, min(60, fps)) if cols * rows > 1 else 0))
        return

    if "gameboys2_2x_glass" in parent_name:
        material.weapon_effect = WeaponSurfaceEffect(
            mode=3, mask_texture=texture("maskmap"),
            edge_color=color("glassfresnelcolorhd"), emission=color("emissivecolor"))
        return

    mask = texture("emissivemaskmap", "emissionmaskmap", "glowmask", "emissivemap")
    mask_channel = 0
    if not mask and ("/unique/" in lineage or "gameboys2" in lineage):
        mask = texture("maskmap")
        mask_channel = 3
    if not mask:
        return
    pattern = texture("flowmask", "flowmap", "pannermask",
                      fallback=_MA1_TEXTURES + "T_GameboyS2_2x_FlowMask"
                      if "gameboys2_2x_mp7" in parent_name else "")
    flow = color("flowemissivecolor", "flowemissivecolor01", "panneremissivecolor",
                 "flowcolor", "gememissivecolor", gain=scalar("flowintensity", 1))
    emit_gain = scalar("modernknight_2b_emissivescale", scalar("emissiveintensity", 1))
    emit = color("emissivecolor", "presetsemissivecolor", gain=max(0, emit_gain))
    if params.get("useemissivecolor") == 0:
        emit = (0.0, 0.0, 0.0)
    edge = color("[iridescence]color", "[iridescence]color01", "gem_[iridescence]_color",
                 gain=scalar("[iridescence]opacity", 1))
    if not (any(emit) or any(flow) or any(edge)):
        return
    speed = scalar("flowmaskspeed", scalar("panneemissivespeed", scalar(
        "modernknight_2b_emissiveflowspeed", scalar("flowspeed"))))
    if scalar("modernknight_2b_stopflow") or not any(flow):
        speed = 0.0
    pulse = scalar("starflashspeed", scalar("gememissiveripplespeed"))
    if not pulse and scalar("pulseduration") > 0:
        pulse = 1 / scalar("pulseduration")
    material.weapon_effect = WeaponSurfaceEffect(
        mask_texture=mask, pattern_texture=pattern, mask_channel=mask_channel,
        emission=emit, flow_color=flow, edge_color=edge,
        motion=(speed, 0, max(0, pulse), 0),
        shape=(max(.1, scalar("flowtilling", 1)), max(.1, scalar("noiseuvscale", 1)),
               scalar("flowmaskclipmin", .5), scalar("flowmaskclipmax", 1)))
