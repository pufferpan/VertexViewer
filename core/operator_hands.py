"""First-person operator meshes from the current installation's character tables."""
from dataclasses import replace
from functools import lru_cache
from pathlib import PurePosixPath
import re

import numpy as np

from core import loader, characters, game_text


@lru_cache(maxsize=1)
def choices(game_dir):
    official = game_text.read_cache().get('map', {})
    catalog = loader.catalog()
    index = loader.index()
    best = {}
    for path, record in official.items():
        hero = record.get('hero')
        if not hero or path not in index or not characters.is_character(path):
            continue
        stem = PurePosixPath(path).stem
        if not re.search(r'_(Upper|Hand)_1P(?:_HD)?$', stem, re.I):
            continue
        # Prefer the base outfit in HD, then an installed outfit of the same operator.
        rank = ('/models/' not in path.casefold(), record.get('cn') != hero,
                not stem.endswith('_HD'), len(stem), path)
        if hero in best and rank >= best[hero][0]:
            continue
        if catalog.get(path) != 'SkeletalMesh' and (path in catalog or not characters._skeletal_asset(game_dir, path)):
            continue
        best[hero] = rank, path
    return tuple(sorted((hero, value[1]) for hero, value in best.items()))


def adapt_track(mesh, track):
    """Keep the native camera and mount joints; let extra glove bones follow their parent."""
    clip = track['clip']
    names = list(clip.bones)
    lookup = {name.casefold(): i for i, name in enumerate(names)}
    target = mesh.lods[0].bones
    if not {'lefthand','righthand'} <= (set(lookup) & {b.casefold() for b in target}):
        raise ValueError('该干员手臂与当前动作的骨架不兼容')
    parents = list(clip.parents)
    extra = []
    for i, name in enumerate(target):
        key = name.casefold()
        if key in lookup:
            continue
        parent = mesh.bone_parents[i]
        if parent < 0 or parent >= i or target[parent].casefold() not in lookup:
            raise ValueError('该干员手臂的附加骨骼无法匹配')
        parents.append(lookup[target[parent].casefold()])
        lookup[key] = len(names)
        names.append(name)
        extra.append(mesh.reference_pose[i])
    if not extra:
        return track
    rest = np.asarray(extra, np.float32)
    poses = np.broadcast_to(rest, (len(clip.poses), *rest.shape))
    return dict(track, clip=replace(clip, bones=names, parents=parents,
                reference=np.concatenate((clip.reference, rest)),
                poses=np.concatenate((clip.poses, poses), axis=1)))
