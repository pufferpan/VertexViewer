"""Bake masked game shader layers in material UVs and animate the emissive atlas in glTF."""
from io import BytesIO
import math

import numpy as np
from PIL import Image, ImageDraw


def _smooth(lo, hi, x):
    a = np.clip((x - lo) / max(.001, hi - lo), 0, 1)
    return a * a * (3 - 2 * a)


def _height_map(lod, section, size, u, v):
    """Interpolate bind-space height in UV space for the Reborn projection."""
    faces = lod.indices[section.first_index:section.first_index + 3*section.num_triangles].reshape(-1, 3)
    if not len(faces):
        return 0.
    uv = lod.uvs[faces]
    ids = Image.new('I', (size, size), -1)
    raster = ImageDraw.Draw(ids)
    for i, triangle in enumerate(uv):
        raster.polygon([tuple(p) for p in triangle * size - .5], fill=i)
    index = np.asarray(ids)
    a, b, c = np.moveaxis(uv[index], 2, 0)
    x, y = u - a[..., 0], v - a[..., 1]
    ab, ac = b - a, c - a
    det = ab[..., 0]*ac[..., 1] - ab[..., 1]*ac[..., 0]
    det = np.where(abs(det) > 1e-9, det, 1.)
    wb = (x*ac[..., 1] - y*ac[..., 0]) / det
    wc = (ab[..., 0]*y - ab[..., 1]*x) / det
    h = lod.positions[faces[index], 1]
    return np.where(index >= 0, h[...,0] + wb*(h[...,1]-h[...,0]) + wc*(h[...,2]-h[...,0]), 0.)


def _sample(texture, u, v):
    # Repeat addressing also applies to negative offsets.
    height, width = texture.shape[:2]
    x = (np.floor(u * width).astype(np.int32)) % width
    y = (np.floor(v * height).astype(np.int32)) % height
    return texture[y, x].astype(np.float32) / 255.


def _radiance(e, mask, pattern, u, v, t, height):
    mx, my, mz, mw = e.motion
    sx, sy, sz, sw = e.shape
    emit, flow, edge = (np.asarray(c, np.float32) for c in (e.emission, e.flow_color, e.edge_color))
    region = mask[..., e.mask_channel, None]
    if e.mode == 0:
        x, y = u*sx - t*mx, v*sy - t*my
        band = (x + y*.4) % 1.
        moving = _sample(pattern, x, y)[..., 0] if pattern is not None else 1 - abs(2*band - 1)
        flash = (.48 + .52*(.5+.5*np.sin(2*np.pi*t*mz + u*7))**3)[...,None] if mz > 0 else 1.
        return region * (emit*flash + flow*_smooth(sz, sw, moving)[...,None] + edge*.15)
    if e.mode == 6:
        dist = abs((mask[...,0] + (sw-height)*sz - (t*mx+mw) + .5) % 1 - .5)
        return emit * region**max(.01, sy) * (1-_smooth(0., sx, dist))[...,None]
    if e.mode == 7:
        radius = np.hypot(u-sy, v-sz)
        ring = .5+.5*np.cos(2*np.pi*(radius*sx-t*mx))
        grain = _sample(pattern,u*sw,v*sw)[...,0] if pattern is not None else 1.
        return emit * region * (ring*(.5+.5*grain))[...,None]
    if e.mode == 3:
        return emit * mask[...,0,None] + edge*.09
    if e.mode == 1:
        x = u + np.sin(v*19+t*2.1)*mw
        y = v + np.sin(u*19+t*1.6)*mw
        large = _sample(pattern,x*sx-t*mx,y*sx-t*my)[...,0]
        small = _sample(pattern,x*sy+t*my,y*sy+t*mx)[...,1]
        return emit * (.17+np.clip(large*sz+small*sw,0,1.5))[...,None]
    if e.mode == 2:
        cols, rows, fps = e.screen
        count = e.screen_count or int(cols*rows)
        frame = int(t*fps)
        frame = e.screen_first + (frame % count if e.screen_loop else min(frame, count-1))
        if e.screen_frame >= 0:
            frame = e.screen_frame
        if e.screen_digits > 1:
            frame = np.where(np.floor(u*e.screen_digits) == e.screen_digits-1, frame, 0)
            u = (u*e.screen_digits) % 1.
        return np.maximum(emit,.25) * _sample(pattern,(u+frame%cols)/cols,(v+frame//cols)/rows)[...,:3]
    if e.mode == 4:
        x,y = u*sx+t*mx, v*sx+t*my
        sky = _sample(pattern,x,y)
        rgb = sky[...,:3]
        if e.pattern_srgb:
            rgb = np.where(rgb<=.04045,rgb/12.92,((rgb+.055)/1.055)**2.4)
        stars = _sample(pattern,x*sy,y*sy)[...,3]
        light = np.clip((sky[...,3]-.5)*(1+sz)+.5,0,1)
        return region * rgb * (1+sw*(stars+light))[...,None]
    if e.mode == 5:
        lo, hi, turns, power = e.crystal
        theta=2*np.pi*turns
        x,y=(u-.5)*sx,(v-.5)*sx
        detail=_sample(pattern,np.cos(theta)*x-np.sin(theta)*y+.5+t*mx,
                       np.sin(theta)*x+np.cos(theta)*y+.5+t*my)[...,2]
        scan=.5+.5*np.cos(2*np.pi*(v-t*mz))
        return region*(emit*(lo+(hi-lo)*detail)[...,None] +
                       flow*(detail**max(.01,power)*(sy+(sz-sy)*scan))[...,None])
    if e.mode == 8:
        facet=_sample(pattern,u*sx+t*mx,v*sx+t*my)[...,int(sy)]
        return region*(emit+(edge-emit)*_smooth(sz,sw,facet)[...,None])
    return None


def bake(writer, item, material, textures, lod, section):
    e = material.weapon_effect
    mask = writer._texture_asset(e.mask_texture, textures)
    pat = writer._texture_asset(e.pattern_texture, textures)
    if (e.mask_texture and mask is None) or (e.mode in (1,2,4,5,8) and pat is None):
        return
    if lod.uvs is None:
        return
    # An optional transform lets static readers display the opening frame.
    animated = e.animated and e.screen_frame < 0
    grid = 8 if animated else 1
    period = (e.screen_count or e.screen[0]*e.screen[1])/e.screen[2] if e.mode==2 and e.screen[2]>0 else (
        1/max(abs(s) for s in e.motion[:3]) if any(e.motion[:3]) else 1.)
    pad = 2 if animated else 0
    tile = 512 if animated else 1024
    size = tile-2*pad
    coord = (np.arange(size, dtype=np.float32)+.5)/size
    u, v = np.meshgrid(coord,coord)
    samples = _sample(mask.rgba,u,v) if mask is not None else np.zeros((size,size,4),np.float32)
    height = _height_map(lod,section,size,u,v) if e.mode == 6 else 0.
    atlas = Image.new('RGB',(grid*tile,grid*tile))
    peak = 0.
    for i in range(grid**2):
        # The viewport reverses the uploaded image rows and the input V axis.
        rgb = _radiance(e,samples,pat.rgba[::-1] if pat is not None else None,
                        u,1-v,period*i/(grid**2),height)
        if rgb is None:
            return
        rgb = np.maximum(rgb,0)
        rgb /= 1+.22*np.maximum(0.,rgb.max(axis=2,keepdims=True)-1)
        peak = max(peak,float(rgb.max()))
        # The viewport highlight compressor asymptotes below 5 in linear light.
        rgb = np.clip(rgb/5,0,1)
        srgb = np.where(rgb<=.0031308,12.92*rgb,1.055*rgb**(1/2.4)-.055)
        pixels = np.rint(255*srgb).astype(np.uint8)
        if pad:
            pixels = np.pad(pixels,((pad,pad),(pad,pad),(0,0)),mode='wrap')
        atlas.paste(Image.fromarray(pixels),(i%grid*tile,i//grid*tile))
    if peak < 1e-5:
        return
    png=BytesIO()
    atlas.save(png,format='PNG',compress_level=writer.png_compression)
    d=writer.doc
    d['images'].append(dict(name=material.name+'_Emission',bufferView=writer.blob(png.getvalue()),mimeType='image/png'))
    d['textures'].append(dict(source=len(d['images'])-1))
    texture=item['emissiveTexture']=dict(index=len(d['textures'])-1)
    item['emissiveFactor']=[1.,1.,1.]
    item.setdefault('extensions',{})['KHR_materials_emissive_strength']=dict(emissiveStrength=5.)
    extensions=d.setdefault('extensionsUsed',[])
    if 'KHR_materials_emissive_strength' not in extensions:
        extensions.append('KHR_materials_emissive_strength')
    if animated:
        extent=tile*grid
        offset=pad/extent
        texture['texCoord']=1
        texture['extensions']={'KHR_texture_transform':dict(offset=[offset,offset],scale=[size/extent]*2,texCoord=0)}
        for ext in ('KHR_texture_transform','KHR_animation_pointer'):
            if ext not in extensions:
                extensions.append(ext)
        writer.surface_tracks.append((len(d['materials']),period,grid,offset,e.mode!=2 or e.screen_loop))


def animate(writer, animation=None, duration=None):
    if not writer.surface_tracks:
        return
    if animation is None:
        animation=dict(name='材质流光',samplers=[],channels=[])
        writer.doc['animations'].append(animation)
    for index,period,grid,pad,loop in writer.surface_tracks:
        count=grid**2
        end=period if duration is None else duration
        step=period/count
        total=int(math.ceil((end if loop else min(end,period))/step))
        times=np.arange(total,dtype=np.float64)*step
        times=times[times < end-1e-6]
        times=np.append(times,end)
        frame=np.floor(times/step+1e-6).astype(np.int64)
        frame=frame%count if loop else np.minimum(frame,count-1)
        offsets=np.column_stack((frame%grid,frame//grid))/grid+pad
        sampler=len(animation['samplers'])
        animation['samplers'].append(dict(input=writer.accessor(times.astype('<f4'),'SCALAR',bounds=True),
            output=writer.accessor(offsets.astype('<f4'),'VEC2'),interpolation='STEP'))
        pointer=f'/materials/{index}/emissiveTexture/extensions/KHR_texture_transform/offset'
        animation['channels'].append(dict(sampler=sampler,target=dict(path='pointer',
                            extensions={'KHR_animation_pointer':dict(pointer=pointer)})))
