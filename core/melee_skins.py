"""Melee skins and model views from the installed game's item tables."""
from collections import defaultdict
from dataclasses import dataclass
from functools import lru_cache
from pathlib import PurePosixPath
import re

from core import items, loader, weapon_appearance
from core.pak import PakError
from tools.ustbin import parse_ustbin


@dataclass(frozen=True)
class MeleeSkin:
    series: str
    levels: tuple
    views: tuple
    localized: bool

    @property
    def title(self):
        if self.levels:
            return f"{self.series} · {' / '.join(map(str, self.levels))} 级"
        return self.series


def _strings(index, filename):
    path = next((p for p in index if p.endswith('/' + filename)), '')
    if path:
        try:
            return dict(parse_ustbin(loader.read_entry(path))[1])
        except (OSError, ValueError, KeyError, PakError):
            pass
    return {}


@lru_cache(maxsize=1)
def library():
    _, rows, data, _ = weapon_appearance._rows('MeleeWeaponSkinDataTable.uasset')
    if not rows:
        return {}
    index = loader.index()
    demos = _strings(index, 'LOC_MeleeWeaponSkinDataTable.ustbin')
    names = _strings(index, 'LOC_CommonItemAssets_Weapon.ustbin')
    groups = defaultdict(set)
    labels = {}
    for row, props in rows:
        weapon = weapon_appearance._number(data, props, 'MeleeWeaponID')
        if not weapon:
            continue
        paths = []
        for view in ('1P', '3P', 'UI', 'Dropped'):
            ref = items.mesh_of(weapon, view)
            if not ref:
                continue
            path = ref + '.uasset'
            if path not in index:
                path = items.resolve(weapon, view)
            if path and path not in paths:
                paths.append(path)
        if not paths:
            continue
        series = re.sub(r'(?:\d+\s*级)?(?:动作|效果)演示$', '', demos.get(row+'_VideosName_Index0', '')).strip()
        if not series or '[Term#' in series:
            series = names.get(f'{weapon}_Name', '')
        localized = bool(series and '[Term#' not in series)
        if not localized:
            series = re.sub('_(1P|3P|UI)$', '', PurePosixPath(paths[0]).stem, flags=re.I)
        views = tuple(paths)
        labels[views] = (series, localized)
        level = weapon_appearance._number(data, props, 'LevelID')
        if level:
            groups[views].add(level)
    result = {}
    for views, (series, localized) in labels.items():
        skin = MeleeSkin(series, tuple(sorted(groups[views])), views, localized)
        for path in views:
            result.setdefault(path, skin)
    return result
