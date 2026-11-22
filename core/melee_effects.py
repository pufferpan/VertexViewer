"""Preview supported layers of the game's melee materials using their packed masks."""
import math
import os
from core import loader
from core.types import WeaponSurfaceEffect


def surface(mat, params):
    def value(key, default=0.0):
        x = params.get(key, default)
        return float(x) if isinstance(x, (float, int)) and math.isfinite(x) else default

    def color(key, gain=1.0):
        rgb = params.get(key)
        if not isinstance(rgb, (list, tuple)) or len(rgb) < 3 or not all(map(math.isfinite, rgb[:4])):
            return (0., 0., 0.)
        scale = gain * (rgb[3] if len(rgb) > 3 else 1.)
        return tuple(max(0., min(32., x * scale)) for x in rgb[:3])

    def texture(key):
        ref = params.get(key, '')
        if not isinstance(ref, str) or not ref or '/t_default' in ref.lower():
            return ''
        return loader.resolve_texture_ref(ref, os.path.dirname(mat.pak_path)) or ''

    def parent_texture(name):
        ref = next((s for s in mat.parent_parameter_names or ()
                    if s.startswith('/Game/') and s.rsplit('/', 1)[-1].casefold() == name), '')
        return loader.resolve_texture_ref(ref) if ref else ''

    # Polaris packs the luminous engraving into the albedo alpha channel. The
    # authored space atlas has color in RGB and star / nebula height in alpha.
    if 'starryskymap' in params:
        space, inlay = texture('starryskymap'), texture('basecolormap')
        if space and inlay:
            return WeaponSurfaceEffect(mode=4, mask_texture=inlay, mask_channel=3,
                pattern_texture=space, pattern_srgb=True,
                motion=(value('flowspeed'), 0., 0., value('heightratio')),
                shape=(value('starryuvscale', 1), value('detailalbedouvscale', 1),
                       value('starryskyheightcontrast'), value('starryskyheightemissivescale', 1)))
    if 'scattercolor' in params and 'depthtiling' in params:
        mask = texture('maskmap')
        if mask:
            return WeaponSurfaceEffect(mode=5, mask_texture=mask, pattern_texture=mask,
                emission=color('innercolor'), flow_color=color('scattercolor', value('scatterintensity', 1)),
                motion=(value('scanspeedx'), value('scanspeedy'), value('scanspeed'), value('depth')),
                shape=(value('depthtiling', 1), value('depthmin'), value('depthmax', 1), 0),
                crystal=(value('innermin'), value('innermax', 1), value('innertexrotator'), value('scatterpower', 1)))
    if 'energyintensity_pattern' in params:
        mask = texture('uniquemap')
        if mask:
            manual = value('scanmanualon')
            pivot = params.get('projectpivotoffset', (0., 0., 0., 0.))
            pivot_height = pivot[2] * .01 if isinstance(pivot, (list, tuple)) and len(pivot) >= 3 else 0.
            return WeaponSurfaceEffect(mode=6, mask_texture=mask, mask_channel=1,
                emission=color('energycolor', value('energyintensity_all', 1) * value('energyintensity_pattern', 1)),
                motion=(0. if manual else value('scanspeed'), 0., 0., value('scanmanualprogress')),
                shape=(value('scanwidth', .1), value('energymaskpow_pattern', 1),
                       value('localposmult') * 100., pivot_height))
    if 'ringcount' in params and value('uselasermask'):
        mask = texture('uniquemap')
        if mask:
            return WeaponSurfaceEffect(mode=7, mask_texture=mask,
                pattern_texture=parent_texture('t_observer_5_z9_noise'),
                emission=color('emissivecolor', value('pannerintensity', 1)),
                motion=(value('ringspeed') if value('ispanner') else 0., 0., 0., 0.),
                shape=(value('ringcount', 1), value('ringoffestx', .5),
                       value('ringoffesty', .5), value('lasernoiseuvscale', 1)))
    if 'breathspeed' in params and value('useemissive'):
        mask = texture('uniquemap')
        if mask:
            return WeaponSurfaceEffect(mask_texture=mask, mask_channel=1,
                pattern_texture=parent_texture('t_portalflow'), flow_color=color('scancolor'),
                emission=color('lightcolor'), motion=(value('scanspeed'), 0.,
                    value('breathspeed') if value('breath') else 0., 0.),
                shape=(value('bloodtiling', 1), value('bloodtiling', 1), 0., 1.))
    if 'causticscolor' in params or 'gem0color' in params:
        caustics = 'causticscolor' in params
        mask = texture('maskmap' if caustics else 'uniquemap')
        pattern = mask if caustics else parent_texture('t_greedy_gem')
        if mask and pattern:
            return WeaponSurfaceEffect(mode=8, mask_texture=mask, mask_channel=2 if caustics else 0,
                pattern_texture=pattern, emission=color('gemcolor' if caustics else 'gem0color'),
                edge_color=color('causticscolor' if caustics else 'gem1color'),
                motion=(value('speed') if value('usepannercaustics') else 0., 0., 0.,
                        value('gemdepth' if caustics else 'gem0depth')),
                shape=(value('gemtilling' if caustics else 'gem0tiling', 1), 3 if caustics else 0,
                       value('heightmaskmin', 0), value('heightmaskmax', 1)))
    if 'fritillariacolor' in params and texture('maskmap'):
        return WeaponSurfaceEffect(mask_texture=texture('maskmap'), mask_channel=1,
                edge_color=color('fritillariacolor', value('fritillaria_color_inrnsity', 1)))
    if 'fresnelcolor' in params and '[flow]speed' in params and texture('ncemap'):
        return WeaponSurfaceEffect(mask_texture=texture('ncemap'), mask_channel=3,
                flow_color=color('color02', value('[flow]intensity', 1)), edge_color=color('fresnelcolor'),
                motion=(value('[flow]speed'), 0., 0., 0.))
    if '[iridescence]color' in params and texture('ncemap'):
        return WeaponSurfaceEffect(mask_texture=texture('ncemap'), mask_channel=3,
                                  edge_color=color('[iridescence]color'))
    if 'emissivecolor' in params and texture('ncemap'):
        return WeaponSurfaceEffect(mask_texture=texture('ncemap'), mask_channel=3,
                                  emission=color('emissivecolor'))
    return None
