"""Resolve character surfaces from their material instances and parent assets."""
import hashlib
import struct
from functools import lru_cache
import numpy as np
from PIL import Image
from core.types import Texture


def kind(mat):
    parent = mat.parent.casefold()
    family = parent.rsplit('/', 1)[-1]
    if family in ('m_skin_vm', 'm_skinoutgame_vm', 'vm_hdskin', 'vm_skin_master'):
        return 'skin'
    if 'eye_occlusion_mike' in family:
        return 'eye_occlusion'
    if family == 'm_lacrimal_fluid':
        return 'tear'
    if 'hair' in parent and any('idra' in k.casefold() for k in mat.texture_params):
        return 'hair'
    if 'eyerefractive' in family or ('eye' in parent and ('IrisMap' in mat.texture_params or
                            ('IrisColor' in mat.texture_params and 'ScleraColor' in mat.texture_params))):
        return 'eye'
    return ''


_SURFACE_SCALARS = (
    'CavityIntensity', 'DiffuseCavity', 'AOIntensity', 'SpecularScale', 'SpecularPow',
    'Roughness', 'RoughnessLow', 'RoughnessHigh', 'MricoNormalStrength', 'MricoNormalTilling',
    'NormalStrength', 'SSSIntensity', 'bMircoData', 'bUsedRoughnessMap?', 'bUsedCavity?',
    'bUsedSpecular?', 'Iris UV Radius', 'IrisRoughness', 'IrisBRightness', 'ScleraRougness',
    'ScleraBrightness', 'SpecularityIris', 'SpecularityScelera', 'PupilScale', 'NormalUVScale',
    'FlattenNormal', 'ScaleByCenter', 'LimbusUVWidthColor', 'LimbusUVWidthShading',
    'LimbusDarkScale', 'LimbusPow', 'Opacity', 'Opacity power', 'Shadow amount',
    'Shadow top', 'Shadow top exponent', 'Shadow bottom', 'Shadow bottom exponent',
    'Shadow inner corner', 'Shadow inner corner exponent', 'Shadow outer corner',
    'Shadow outer corner exponent', 'Specular',
)


@lru_cache(maxsize=64)
def _character_parent(path, stamp):
    from core import loader
    from core.material import object_path
    from core.weapon_effects import _defaults
    from tools.mini_upk import Upk, parse_properties

    def properties(source):
        blobs = loader.load_blobs(source)
        upk = Upk(blobs['uasset'], blobs.get('uexp'))
        return upk, {p.name: p for p in parse_properties(upk, upk.export_data(upk.exports[0]))[0]}

    profile = ''
    try:
        seen = set()
        while path and path not in seen:
            seen.add(path)
            upk, props = properties(path)
            def reference(key):
                if key not in props:
                    return ''
                ref = object_path(upk, struct.unpack('<i', props[key].value)[0])
                return loader.resolve_asset(ref) if ref else ''
            override = props.get('bOverrideSubsurfaceProfile')
            if not profile and ('Parent' not in props or (override and override.extra.get('bool_value'))):
                profile = reference('SubsurfaceProfile')
            if 'Parent' not in props:
                break
            path = reference('Parent')
        defaults = _defaults(path) if path else {}
        if not profile:
            return defaults, {}
        profile_upk, properties_by_name = properties(profile)
        # Cooked structs omit members equal to their class defaults. These
        # are FSubsurfaceProfileStruct's defaults before applying tagged deltas.
        settings = dict(MeanFreePathColor=(1, .1983/2.229, .1607/2.229),
                        MeanFreePathDistance=1.2*2.229,
                        Roughness0=.75, Roughness1=1.3, LobeMix=.85)
        for prop in parse_properties(profile_upk, properties_by_name['Settings'].value)[0]:
            if prop.type == 'FloatProperty':
                settings[prop.name] = struct.unpack('<f', prop.value)[0]
            elif prop.extra.get('struct_name') == 'LinearColor':
                settings[prop.name] = struct.unpack('<4f', prop.value)
        return defaults, settings
    except (OSError, RuntimeError, ValueError, KeyError, IndexError, struct.error):
        return {}, {}


def _parent_inputs(mat):
    from core import loader
    if mat.parent_parameter_names is None or not mat.parent.startswith('/Game/'):
        return
    source = loader.resolve_asset(mat.pak_path) or loader.resolve_asset(mat.parent)
    if not source:
        return
    default, settings = _character_parent(source, (loader.PAK_DIR, loader._ACTIVE_PACK_STAMP))
    for name in _SURFACE_SCALARS:
        if name.casefold() in default:
            mat.scalar_params.setdefault(name, default[name.casefold()])
    for name in ('BaseColorTint', 'IrisColorTint', 'CloudyIris', 'Blur color'):
        if name.casefold() in default:
            mat.vector_params.setdefault(name, default[name.casefold()])
    for name in ('BaseColorMap', 'NormalMap', 'MricoNormal', 'CSARMap', 'IrisColor', 'ScleraColor'):
        if name.casefold() in default and isinstance(default[name.casefold()], str):
            mat.texture_params.setdefault(name, default[name.casefold()])
    if 'MeanFreePathColor' in settings and 'MeanFreePathDistance' in settings:
        mat.skin_profile = (*settings['MeanFreePathColor'][:3], settings['MeanFreePathDistance'])
    if all(k in settings for k in ('Roughness0', 'Roughness1', 'LobeMix')):
        mat.skin_lobes = tuple(settings[k] for k in ('Roughness0', 'Roughness1', 'LobeMix'))
    if mat.parent.rsplit('/', 1)[-1].casefold() == 'vm_skin_master':
        # This earlier skin family uses different names for the same detail
        # controls and may omit its normal atlas entirely on low-detail parts.
        for name, equivalent in (('NormalIntensity', 'NormalStrength'), ('bDetailNormal', 'bMircoData'),
                                 ('MicroNormalIntensity', 'MricoNormalStrength')):
            value = mat.scalar_params.get(name, default.get(name.casefold()))
            if value is not None:
                mat.scalar_params[equivalent] = value
        detail = mat.texture_params.get('MicroNormal') or default.get('micronormal')
        if detail:
            mat.texture_params['MricoNormal'] = detail


def configure_character_material(mat):
    shader = kind(mat)
    if shader and shader != 'hair':
        mat.surface_kind = shader
        _parent_inputs(mat)
    if shader == 'hair':
        mat.hair_shader = True
        mat.hair_brightness = float(mat.scalar_params.get('Brightness', 1))
        mat.blend_mode = 'Masked'
        mat.two_sided = True
        mat.metallic = 0.0
        mat.alpha_cutoff = float(mat.scalar_params.get('OpacityMaskClipValue', mat.alpha_cutoff))
        # VariationMin/Max are not the base roughness.
        mat.roughness = float(mat.scalar_params.get('Roughness', mat.roughness))
        mat.normal_texture = '' if mat.scalar_params.get('UseNormalMap') == 0 else mat.normal_texture
        mat.orm_texture = ''
    elif shader == 'eye':
        mat.blend_mode = 'Opaque'
        mat.base_color = (1, 1, 1, 1)
        mat.metallic = 0.0
        mat.roughness = float(mat.scalar_params.get('CorneaRoughness',
                              mat.scalar_params.get('ScleraRougness', .18)))
        mat.normal_texture = mat.texture_params.get('NormalMap', '')
        mat.orm_texture = ''
    elif shader == 'skin':
        mat.normal_texture = mat.texture_params.get('NormalMap', '')
        mat.base_color_texture = mat.texture_params.get('BaseColorMap', '')
        mat.base_color = tuple(mat.vector_params.get('BaseColorTint', (1, 1, 1, 1)))
        mat.metallic = 0.0
        mat.orm_texture = ''
        if not mat.scalar_params.get('EmissionMapEnable', 0):
            mat.emissive = (0, 0, 0)
            mat.emissive_texture = ''
    elif shader in ('eye_occlusion', 'tear'):
        mat.blend_mode = 'Translucent'
        mat.emissive = (0, 0, 0)
        mat.base_color = (1, 1, 1, 1)
        mat.roughness = float(mat.scalar_params.get('Roughness', .1))


def _srgb(linear):
    linear = np.clip(linear, 0, 1)
    return np.where(linear <= .0031308, linear * 12.92, 1.055 * linear ** (1/2.4) - .055)


def _linear(srgb):
    return np.where(srgb <= .04045, srgb/12.92, ((srgb+.055)/1.055)**2.4)


def _resize(tex, size):
    return np.asarray(Image.fromarray(tex.rgba).resize(size, Image.Resampling.BILINEAR)).astype(np.float32)/255


def _dye_channel(rgba):
    # The packed 2UV masks use green when red is filled with white.
    # Single-channel and grayscale masks still work through red.
    red, green = rgba[..., 0], rgba[..., 1]
    return 1 if red.min() == 255 and green.min() < 255 else 0


def _uses_strand_atlas(idra, diffuse):
    """Check whether authored diffuse islands follow the UV0 strand coverage.

    Some instances keep Use2ndChannelUVForBaseColorTextures set on the inactive
    secondary-color branch. An actual UV1 diffuse/lightmap has unrelated islands.
    """
    size = (192, 192)
    alpha = np.asarray(Image.fromarray(idra.rgba[..., 3]).resize(size, Image.Resampling.BOX))
    rgb = np.asarray(Image.fromarray(diffuse.rgba).convert('RGB').resize(size, Image.Resampling.BOX))
    opaque, clear = alpha > 160, alpha < 10
    if min(opaque.mean(), clear.mean()) < .05:
        return False
    colored = rgb.max(axis=2) > 4
    # Hair atlases have some padding outside the visible strands, so require
    # coverage inside them and substantial empty space elsewhere.
    return colored[opaque].mean() > .98 and colored[clear].mean() < .78


def _generated(mat, rgba, role, srgb=True):
    identity = ('character-material-v4', role, mat.pak_path, mat.texture_params,
                mat.vector_params, mat.scalar_params)
    digest = hashlib.sha256(repr(identity).encode()).hexdigest()[:20]
    return Texture(name=mat.name+'_'+role, pak_path='vertexviewer://character/'+digest,
                   width=rgba.shape[1], height=rgba.shape[0], rgba=rgba,
                   srgb=srgb, source_format='R8G8B8A8')


def _skin_maps(mat, load):
    # Keep the pore normal independent from the head atlas, even when its
    # parameter was serialized before NormalMap in the UMaterialInstance.
    params, scalars = mat.texture_params, mat.scalar_params
    mat.skin_micro_texture = ''
    if scalars.get('bMircoData', 0) and params.get('MricoNormal'):
        detail = load(params['MricoNormal'])
        if detail is not None:
            mat.skin_micro_texture = detail.pak_path or params['MricoNormal']
    data = load(params['CSARMap']) if params.get('CSARMap') else None
    if data is None or data.rgba is None:
        mat.skin_data_texture = ''
        return None
    mat.skin_data_texture = data.pak_path or params['CSARMap']
    # glTF has separate metallic/roughness and AO semantics. Supply the same
    # resolved dielectric data to static/animated export as to the viewport.
    packed = np.empty_like(data.rgba)
    packed[..., 0] = 0
    rough = data.rgba[..., 3].astype(np.float32) / 255
    if not scalars.get('bUsedRoughnessMap?', 1):
        rough.fill(1)
    rough = np.clip(rough * scalars.get('Roughness', 1), 0, 1)
    rough = np.clip(rough, scalars.get('RoughnessLow', 0), scalars.get('RoughnessHigh', 1))
    packed[..., 1] = np.rint(255 * rough)
    ao = 1 + (data.rgba[..., 2].astype(np.float32)/255-1) * scalars.get('AOIntensity', 1)
    packed[..., 2] = np.rint(255 * np.clip(ao, 0, 1))
    packed[..., 3] = 255
    texture = _generated(mat, packed, 'SkinMRA', srgb=False)
    mat.orm_texture = texture.pak_path
    return texture


def _eye_overlay(mat, shader):
    scalars = mat.scalar_params
    if shader == 'eye_occlusion':
        y, x = (np.arange(256, dtype=np.float32)+.5)/256, (np.arange(256, dtype=np.float32)+.5)/256
        # The game uses four directional UV gradients on a separate eyelid
        # mesh. Approximate its scene-color darkening with alpha compositing.
        shadows = np.zeros((256,256), np.float32)
        for side, coord in (('top', 1-y[:, None]), ('bottom', y[:, None]),
                            ('inner corner', 1-x), ('outer corner', x)):
            amount = max(0, scalars.get('Shadow '+side, 1))
            exponent = max(.01, scalars.get('Shadow '+side+' exponent', 4))
            shadows += amount * coord**exponent
        opacity = np.clip(shadows, 0, 1)**max(.01, scalars.get('Opacity power', 1))
        # The original blends a darkened copy of scene color. Its opacity
        # controls the extent of the gradient; Shadow amount limits attenuation
        # even for instances such as Luna with Opacity > 20.
        opacity = np.clip(opacity * max(0, scalars.get('Opacity', 1)), 0, 1)
        opacity *= np.clip(scalars.get('Shadow amount', 1), 0, 1)
        rgba = np.zeros((256,256,4), np.uint8)
        rgba[..., 3] = np.rint(255 * np.clip(opacity, 0, 1))
        mat.metallic, mat.roughness = 0, 1
    else:
        # A thin film of tears has virtually no diffuse contribution. The GPU
        # adds its grazing reflection; keep straight-alpha glTF fallback subtle.
        rgba = np.array([[[0, 0, 0, 16]]], np.uint8)
    mat.normal_texture = mat.orm_texture = mat.emissive_texture = ''
    mat.base_color = (1, 1, 1, 1)
    return rgba


def _pupil_scale(color, x, y, r, scale):
    if abs(scale-1) < 1e-5:
        return color
    size = color.shape[0]
    factor = 1 / np.maximum(np.clip(scale, .05, 4) * (1-np.minimum(r,1)) + np.minimum(r,1), .05)
    cx = np.clip((x+.5-size/2)*factor+size/2-.5, 0, size-1)
    cy = np.clip((y+.5-size/2)*factor+size/2-.5, 0, size-1)
    x0, y0 = cx.astype(int), cy.astype(int)
    x1, y1 = np.minimum(x0+1,size-1), np.minimum(y0+1,size-1)
    tx, ty = (cx-x0)[...,None], (cy-y0)[...,None]
    return ((color[y0,x0]*(1-tx) + color[y0,x1]*tx)*(1-ty)
            + (color[y1,x0]*(1-tx) + color[y1,x1]*tx)*ty)


def bake_character_material(mat, load):
    shader = kind(mat)
    if not shader:
        return None
    params = mat.texture_params
    if shader == 'skin':
        return _skin_maps(mat, load)
    if shader in ('eye_occlusion', 'tear'):
        rgba = _eye_overlay(mat, shader)
    elif shader == 'hair':
        ref = next(v for k, v in params.items() if 'idra' in k.casefold())
        source = load(ref)
        if source is None or source.rgba is None:
            return None
        mat.hair_data_texture = source.pak_path or ref
        tint = np.asarray(mat.vector_params.get('BaseColor',
                          mat.vector_params.get('ColorTint', (.05, .035, .025, 1)))[:3], np.float32)
        root_color = np.asarray(mat.vector_params.get('RootColor', (1, 1, 1))[:3], np.float32)
        tip_color = np.asarray(mat.vector_params.get('TipColor', (1, 1, 1))[:3], np.float32)
        if np.array_equal(root_color, tip_color):
            gradient = root_color
        else:
            root = source.rgba[..., 2:3].astype(np.float32)/255
            gradient = root_color*(1-root) + tip_color*root
        color = tint
        diffuse = params.get('BaseColorMap')
        if diffuse and mat.scalar_params.get('UseDiffuseBaseColor', 0):
            texture = load(diffuse)
            if texture is not None and texture.rgba is not None:
                # Diffuse mode supplies the authored color directly. Procedural
                # color controls retained by the instance are inactive here.
                mat.hair_brightness = 1.0
                use_uv1 = mat.scalar_params.get('Use2ndChannelUVForBaseColorTextures', 0)
                if (use_uv1 and mat.scalar_params.get('BaseColor2UEnable') == 0
                        and _uses_strand_atlas(source, texture)):
                    use_uv1 = False
                mat.hair_color_texture = ''
                if use_uv1:
                    mat.hair_color_texture = texture.pak_path or diffuse
                elif np.all(gradient == 1) and not mat.scalar_params.get('2UMaskEnable', 0):
                    # No linear-space tint is needed. Keep the exact authored
                    # RGB bytes and avoid allocating several floats per texel.
                    rgba = texture.rgba.copy() if texture.rgba.shape == source.rgba.shape else np.array(
                        Image.fromarray(texture.rgba).resize((source.width, source.height), Image.Resampling.BILINEAR))
                    rgba[..., 3] = source.rgba[..., 3]
                    mat.base_color = (1, 1, 1, 1)
                    result = _generated(mat, rgba, 'PreviewColor')
                    mat.base_color_texture = result.pak_path
                    return result
                else:
                    color = _linear(_resize(texture, (source.width, source.height))[..., :3])
        if mat.scalar_params.get('2UMaskEnable', 0) and params.get('2UMask'):
            mask = load(params['2UMask'])
            if mask is not None and mask.rgba is not None:
                mat.hair_mask_texture = mask.pak_path or params['2UMask']
                mat.hair_dye_channel = _dye_channel(mask.rgba)
                coverage = mask.rgba[..., mat.hair_dye_channel]
                if not mat.hair_color_texture and coverage.min() == coverage.max():
                    # Constant UV1 masks can also be represented exactly in the
                    # exported UV0 base map; detailed UV1 masks stay on the GPU.
                    level = max(mat.scalar_params.get('2UDyeMaskLevel', 1), .001)
                    weight = np.clip((float(coverage.flat[0])/255)**level
                                     * mat.scalar_params.get('2UDyeMaskIntensity', 1), 0, 1)
                    dye = np.asarray(mat.vector_params.get('2UDyeColor', (1, 1, 1))[:3], np.float32)
                    color = color*(1-weight)+dye*weight
                    mat.hair_dye_baked = True
        # Apply the strand gradient after tinting so a UV1 dye doesn't flatten
        # the root and tip colors defined by the IDRA atlas.
        color = color * gradient
        rgba = np.empty_like(source.rgba)
        if color.ndim == 1:
            rgba[..., :3] = np.rint(_srgb(color)*255).astype(np.uint8)
        else:
            for start in range(0, len(color), 128):
                rgba[start:start+128, :, :3] = np.rint(_srgb(color[start:start+128])*255).astype(np.uint8)
        rgba[..., 3] = source.rgba[..., 3]
        mat.base_color = (1, 1, 1, 1)
    else:
        iris = load(params.get('IrisMap') or params.get('IrisColor', ''))
        sclera = load(params.get('ScleraMap') or params.get('ScleraColor', ''))
        if iris is None or iris.rgba is None or sclera is None or sclera.rgba is None:
            return None
        size = min(2048, max(512, sclera.width))
        white = _linear(_resize(sclera, (size, size))[..., :3])
        white *= np.asarray(mat.vector_params.get('ScleraColor', (1, 1, 1))[:3])
        white *= mat.scalar_params.get('ScleraBrightness', 1.0)
        radius = np.clip(mat.scalar_params.get('irisUVRadius',
                         mat.scalar_params.get('Iris UV Radius', .15)), .03, .49)
        diameter = max(2, round(size * radius * 2))
        color = _linear(_resize(iris, (diameter, diameter))[..., :3])
        color *= np.asarray(mat.vector_params.get('IrisColor',
                            mat.vector_params.get('IrisColorTint', (1, 1, 1)))[:3])
        color *= mat.scalar_params.get('IrisBRightness', 1.0)
        y, x = np.mgrid[:diameter, :diameter]
        r = np.sqrt(((x+.5)/diameter*2-1)**2+((y+.5)/diameter*2-1)**2)
        color = _pupil_scale(color, x, y, r, mat.scalar_params.get('PupilScale', 1.0))
        limbus = max(mat.scalar_params.get('LimbusUVWidthColor', 0), 0) / radius
        if limbus > 0:
            ring = np.clip((r-1+limbus)/limbus, 0, 1)**max(.01, mat.scalar_params.get('LimbusPow', 1))
            color *= np.exp(-ring*max(0, mat.scalar_params.get('LimbusDarkScale', 1)))[..., None]
        weight = np.clip((1-r)*diameter/2, 0, 1)[..., None]
        start = (size-diameter)//2
        patch = white[start:start+diameter, start:start+diameter]
        patch[:] = patch*(1-weight) + color*weight
        rgba = np.full((size, size, 4), 255, np.uint8)
        rgba[..., :3] = np.rint(_srgb(white)*255).astype(np.uint8)
        mat.base_color = (1, 1, 1, 1)
        mat.roughness = float(mat.scalar_params.get('CorneaRoughness', mat.scalar_params.get('ScleraRougness', .18)))
    result = _generated(mat, rgba, 'PreviewColor')
    mat.base_color_texture = result.pak_path
    return result
