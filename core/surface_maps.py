"""Resolve the game's packed surface maps once for preview and interchange."""
from hashlib import sha256
from pathlib import PurePosixPath

import numpy as np
from PIL import Image

from .types import Texture


def _tokens(path):
    return PurePosixPath(str(path).replace('\\', '/')).stem.casefold().replace('-', '_').split('_')


def normal_uses_xy(path, source_format=''):
    tokens = _tokens(path)
    return (source_format.upper() in ('BC5', 'PF_BC5', 'R8G8') or
            any(token in ('nrmmap', 'nce', 'ncemap') for token in tokens))


def packed_nrm(path):
    return 'nrmmap' in _tokens(path)


def packed_layout(material, path):
    """Channel order in the source image. An explicit slot beats a filename."""
    stem = PurePosixPath(path).stem.casefold()
    keys = {str(k).casefold().replace('_', '').replace(' ', '') for k, v in material.texture_params.items()
            if PurePosixPath(v).stem.casefold() == stem}
    for layout, aliases in (('orm', ('orm', 'ormmap', 'arm', 'armmap')),
                            ('rma', ('rma', 'rmamap')), ('mra', ('mra', 'mramap'))):
        if keys.intersection(aliases):
            return layout
    tokens = _tokens(path)
    if any(token in ('ormmap', 'orm', 'armmap', 'arm') for token in tokens):
        return 'orm'
    return 'rma' if 'rma' in tokens or 'rmamap' in tokens else 'mra'


def _image(texture, size):
    pixels = texture.rgba
    if pixels.shape[:2] == (size[1], size[0]):
        return pixels
    return np.asarray(Image.fromarray(pixels).resize(size, Image.Resampling.BILINEAR))


def _layers(mat):
    scalars = mat.scalar_params
    vectors = mat.vector_params
    switches = vectors.get('[Mask]BasicSwitch', (1, 1, 1, 1))
    result = []
    for index, enabled in enumerate(switches[:4]):
        if not enabled:
            continue
        source = 1 if index == 3 and scalars.get('Mask3UseMask1Parameter', 0) else index
        prefix = f'[Mask{source}]'
        tint = vectors.get(prefix + 'TintColor')
        metallic = scalars.get(prefix + 'Metallic')
        roughness = scalars.get(prefix + 'Roughness')
        if tint is not None or metallic is not None or roughness is not None:
            result.append((index, tint, metallic, roughness))
    return result


def _weight(mask, index):
    if index:
        return mask[..., index - 1].astype(np.float32) / 255
    return np.maximum(0, 1 - mask[..., :3].sum(axis=2, dtype=np.float32) / 255)


def _bake_layers(pixels, mask, layers, *, color=False, srgb=True):
    # Tile the float math so full-resolution HD textures can be retained.
    for start in range(0, len(pixels), 128):
        rows = slice(start, start + 128)
        rgb = pixels[rows, :, :3].astype(np.float32) / 255
        if color:
            if srgb:
                rgb = np.where(rgb <= .04045, rgb / 12.92, ((rgb + .055) / 1.055) ** 2.4)
            tint = np.ones_like(rgb)
        for index, value, metallic, roughness in layers:
            weight = _weight(mask[rows], index)
            if color and value is not None:
                tint += weight[..., None] * (np.asarray(value[:3], np.float32) - tint)
            elif not color:
                for plane, target in ((0, metallic), (1, roughness)):
                    if target is not None:
                        rgb[..., plane] += weight * (target - rgb[..., plane])
        if color:
            rgb = np.clip(rgb * tint, 0, 1)
            rgb = np.where(rgb <= .0031308, 12.92 * rgb, 1.055 * rgb ** (1 / 2.4) - .055)
        pixels[rows, :, :3] = np.rint(np.clip(rgb, 0, 1) * 255).astype(np.uint8)


def surface_textures(mat, loaded, load_ref):
    """Keep original slots intact and attach only the necessary derived images."""
    mat.surface_base_texture = mat.surface_mra_texture = ''
    packed = loaded.get('orm_texture')
    normal = loaded.get('normal_texture')
    base = loaded.get('base_color_texture')
    rough = loaded.get('roughness_texture')
    metal = loaded.get('metallic_texture')
    layers = _layers(mat)
    mask_ref = mat.texture_params.get('MaskMap')
    mask = load_ref(mask_ref) if layers and mask_ref else None
    if mask is None or mask.rgba is None:
        layers = []
    use_tint = base is not None and any(layer[1] is not None for layer in layers)
    use_controls = any(layer[2] is not None or layer[3] is not None for layer in layers)
    layout = packed_layout(mat, mat.orm_texture) if packed is not None else 'mra'
    nrm = (normal if packed is None and packed_nrm(mat.normal_texture) else None)
    if not (use_tint or use_controls or nrm or rough or metal or layout != 'mra'):
        return []

    identity = (mat.pak_path, mat.name, mat.metallic, mat.roughness, layers, layout,
                tuple((k, t.pak_path or t.name) for k, t in sorted(loaded.items())), mask_ref)
    uri = 'vertexviewer://surface/' + sha256(repr(identity).encode()).hexdigest()[:24]
    result = []
    def add(pixels, role, is_color):
        path = f'{uri}/{role}'
        result.append(Texture(mat.name + '_' + role, path, pixels.shape[1], pixels.shape[0],
                              pixels, srgb=is_color, source_format='R8G8B8A8'))
        return path

    if use_tint:
        pixels = base.rgba.copy()
        _bake_layers(pixels, _image(mask, (pixels.shape[1], pixels.shape[0])), layers,
                     color=True, srgb=base.srgb)
        mat.surface_base_texture = add(pixels, 'BaseColor', True)
    if use_controls or nrm or rough or metal or layout != 'mra':
        source = packed or nrm or rough or metal or mask
        height, width = source.rgba.shape[:2]
        pixels = np.full((height, width, 4), 255, np.uint8)
        if packed:
            order = {'mra': (0, 1, 2), 'orm': (2, 1, 0), 'rma': (1, 0, 2)}[layout]
            pixels[..., :3] = packed.rgba[..., list(order)]
        else:
            pixels[..., 0] = round(255 * np.clip(mat.metallic, 0, 1))
            pixels[..., 1] = round(255 * np.clip(mat.roughness, 0, 1))
            if nrm:
                pixels[..., 1] = nrm.rgba[..., 2]
                if mat.texture_params.get('NRMMap'):
                    # Collection/BANRM stores normal XY, roughness, and metal.
                    # On opaque assets the base-color alpha carries baked AO.
                    pixels[..., 0] = nrm.rgba[..., 3]
                    if base and mat.blend_mode.casefold() == 'opaque':
                        pixels[..., 2] = _image(base, (width, height))[..., 3]
                else:
                    # Older imported bundles have only a filename, with no UE
                    # material layout. Retain their serialized packing.
                    pixels[..., 2] = nrm.rgba[..., 3]
        if rough:
            pixels[..., 1] = _image(rough, (width, height))[..., 0]
        if metal:
            pixels[..., 0] = _image(metal, (width, height))[..., 0]
        if use_controls:
            _bake_layers(pixels, _image(mask, (width, height)), layers)
        mat.surface_mra_texture = add(pixels, 'MRA', False)
    return result
