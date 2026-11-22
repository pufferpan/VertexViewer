"""Fast per-install animation eligibility, based on actual skeleton references."""
from bisect import bisect_left
import hashlib
import json
import os
from pathlib import Path
import re
import threading

from core.inspection import related_animations, belongs_to_model, _group_prefix


class InspectionCatalog:
    def __init__(self, catalog, game_dir):
        self.catalog = catalog
        self.game_dir = game_dir
        self._lock = threading.RLock()
        pairs = sorted((p.casefold(),p) for p,c in catalog.items() if c == 'SkeletalMesh')
        self._mesh_keys = [p[0] for p in pairs]
        self._mesh_paths = [p[1] for p in pairs]
        self._metadata = {}
        self._rows = {}
        digest=hashlib.sha256(b'inspection-eligibility-v2')
        digest.update(os.path.normcase(os.path.abspath(game_dir)).encode('utf-8'))
        from core import loader
        digest.update(loader.indexed_pack_stamp().encode('ascii'))
        digest.update(json.dumps(catalog,sort_keys=True).encode('utf-8'))
        root=Path(os.environ.get('LOCALAPPDATA',str(Path.home()))) / 'VertexViewer' / 'inspection-index'
        self.cache_path=root/(digest.hexdigest()+'.json')
        try:
            data=json.loads(self.cache_path.read_text(encoding='utf-8'))
            self._metadata=data.get('assets',{})
        except (OSError,ValueError,TypeError):
            pass

    def metadata(self, path):
        with self._lock:
            if path in self._metadata:
                cached=self._metadata[path]
                if cached.get('skeleton') or self.catalog.get(path) in ('SkeletalMesh','StaticMesh','AnimSequence','AnimMontage','AnimComposite'):
                    return cached
        from core import loader,uasset
        result=None
        try:
            ua=loader.read_entry(path)
            sibling=loader.siblings(path).get('uexp')
            ue=loader.read_entry(sibling) if sibling else None
            package=uasset.Package(ua,ue,None,path)
            # Legacy catalog can name an embedded animation notify class as the
            # package class. Always prefer the actual top-level animation/mesh.
            classes=('SkeletalMesh','StaticMesh','AnimSequence','AnimMontage','AnimComposite')
            exports=[e for e in package.exports if e.outer_index==0 and package.export_class(e) in classes]
            if not exports:exports=package.find_exports(self.catalog.get(path,'AnimSequence'))
            export=next((e for e in exports if e.outer_index==0),exports[0])
            props=package.read_properties(package.export_reader(export))
            additive=props.get('AdditiveAnimType',0)
            if isinstance(additive,dict): additive=additive.get('value',0)
            additive=str(additive).casefold().split('::')[-1] not in ('0','none','aat_none','')
            skeleton=str(props.get('Skeleton') or '').split('.')[0].casefold()
            result=dict(skeleton=skeleton,additive=additive,
                        kind=package.export_class(export),
                        frames=int(props.get('NumFrames',0)),duration=float(props.get('SequenceLength',0)))
            with self._lock: self._metadata[path]=result
        except Exception:
            # A missing/temporarily unreadable pak is not a durable negative.
            return None
        return result

    def mesh_skeletons(self,path):
        models=[path] if self.catalog.get(path)=='SkeletalMesh' else []
        if models:
            primary=self.metadata(path)
            if primary and primary['skeleton']: return {primary['skeleton']}
        prefix=_group_prefix(path)
        a,b=bisect_left(self._mesh_keys,prefix),bisect_left(self._mesh_keys,prefix+'\uffff')
        models.extend(p for p in self._mesh_paths[a:b] if p!=path and belongs_to_model(path,p))
        out=set()
        for model in models:
            meta=self.metadata(model)
            if meta and meta['skeleton']: out.add(meta['skeleton'])
        return out

    def animations(self,path):
        with self._lock:
            if path in self._rows: return self._rows[path]
        candidates=related_animations(path,self.catalog)
        from core.prop_inspection import for_model
        authored = {}
        for prop in sorted(for_model(path), key=lambda p: (p.action, p.mesh)):
            if not prop.action:
                continue
            rig = (self.metadata(prop.mesh) or {}).get('skeleton')
            if rig:
                authored.setdefault(prop.action, set()).add(rig)
        if authored:
            explicit = [(p, Path(p).stem, self.catalog.get(p, 'AnimSequence'), '', '') for p in authored]
            candidates = explicit + [row for row in candidates if row[0] not in authored]
        if not candidates: return []
        skeletons=self.mesh_skeletons(path)
        if not skeletons and not authored: return []
        rows=[]
        complete=True
        for row in candidates:
            meta=self.metadata(row[0])
            if meta is None:
                complete=False
                continue
            if not meta['skeleton'] or meta['skeleton'] not in authored.get(row[0], skeletons) or meta['additive']:
                continue
            if meta['duration']<=0 or (meta.get('kind', row[2])=='AnimSequence' and not 1<meta['frames']<=30000):
                continue
            rows.append(row)
        if complete:
            with self._lock: self._rows[path]=rows
        return rows

    def save(self):
        with self._lock:
            self.cache_path.parent.mkdir(parents=True,exist_ok=True)
            temporary=self.cache_path.with_suffix('.'+str(threading.get_ident())+'.tmp')
            temporary.write_text(json.dumps(dict(assets=self._metadata),ensure_ascii=False),encoding='utf-8')
            os.replace(temporary,self.cache_path)

    def weapon_actions(self, path, original):
        """Find installed clips for the current receiver and its exact original."""
        from core import loader

        installed = loader.index()
        result = []
        seen = set()
        native = set()
        selected_skeleton = (self.metadata(path) or {}).get('skeleton')
        for receiver in dict.fromkeys((path, original)):
            if not receiver:
                continue
            meta = self.metadata(receiver) or {}
            skeleton = meta.get('skeleton', '')
            if not skeleton.startswith('/game/'):
                continue
            folders = {receiver.rsplit('/', 1)[0].casefold() + '/'}
            folders.add('../../../deltaforce/content/' + skeleton[6:].rsplit('/', 1)[0] + '/')
            rows = {row[0]: row for row in self.animations(receiver) if row[0] in installed}
            for folder in folders:
                for candidate in self._weapon_action_candidates(folder):
                    if candidate in rows or candidate in seen:
                        continue
                    info = self.metadata(candidate)
                    if not info or info['skeleton'] != skeleton or info['additive']:
                        continue
                    kind = info.get('kind')
                    if kind not in ('AnimSequence', 'AnimMontage', 'AnimComposite') or info['duration'] <= 0:
                        continue
                    if kind == 'AnimSequence' and not 1 < info['frames'] <= 30000:
                        continue
                    name = candidate.rsplit('/', 1)[-1][:-7]
                    rows[candidate] = (candidate, name, kind, '', '')
            actions = [row for row in rows.values() if _INSPECT.search(row[1])]
            if not actions and result:
                continue
            for row in sorted(actions or rows.values(), key=_weapon_action_order):
                if row[0] not in seen:
                    seen.add(row[0])
                    result.append(row)
                    if receiver == path or skeleton == selected_skeleton:
                        native.add(row[0])
        return tuple(result), frozenset(native)

    def melee_actions(self, views):
        """Pair each blade track with its hand track or use a hand-driven rigid grip."""
        from core.inspection_scene import is_melee_hand, melee_action_key
        result = {}
        hands = {}
        for view in views:
            meta = self.metadata(view) or {}
            skeleton = meta.get('skeleton', '')
            if not skeleton.startswith('/game/'):
                continue
            folder = _group_prefix(view)
            for path in self._weapon_action_candidates(folder):
                if path in result or not belongs_to_model(view, path):
                    continue
                clip = self.metadata(path) or {}
                if clip.get('kind') not in ('AnimSequence', 'AnimComposite', 'AnimMontage'):
                    continue
                if is_melee_hand(clip) and clip['duration'] > 0 and 'knife' in path.rsplit('/',1)[-1].casefold():
                    hands[path] = (path, path.rsplit('/', 1)[1][:-7], clip['kind'], '', '')
                if clip['skeleton'] == skeleton and not clip['additive'] and clip['duration'] > 0:
                    result[path] = (path, path.rsplit('/', 1)[1][:-7], clip['kind'], '', '')
        blade_keys = {melee_action_key(path) for path in result}
        result.update((path, row) for path, row in hands.items() if melee_action_key(path) not in blade_keys)
        if not result:
            # Some reskins (Quenching_34) keep the named family's 1P hand
            # action under Models/Weapons, outside the commercial skin folder.
            for view in views:
                name = view.rsplit('/', 1)[-1]
                family = re.fullmatch(r'Knife_(\w+)_\d+_1P\.uasset', name, re.I)
                if not family or '/commerical/weaponappear/' not in view.casefold():
                    continue
                base = 'knife_' + family[1].casefold()
                folder = f'../../../deltaforce/content/models/weapons/melees/knife/{base}_001/'
                for path in self._weapon_action_candidates(folder):
                    stem = path.rsplit('/', 1)[-1][:-7]
                    if stem.casefold() != f'melee_m_{base}_1p_inspect':
                        continue
                    meta = self.metadata(path)
                    if is_melee_hand(meta) and meta['duration'] > 0:
                        result[path] = (path, stem, meta['kind'], '', '')
        return tuple(sorted(result.values(), key=_weapon_action_order))

    def _weapon_action_candidates(self, prefix):
        from core import loader
        with self._lock:
            pairs = getattr(self, '_weapon_actions_by_folder', None)
            if pairs is None:
                ordered = sorted((p.casefold(), p) for p in loader.index()
                                 if p.endswith('.uasset') and _INSPECT.search(p.rsplit('/', 1)[-1]))
                pairs = [key for key, _ in ordered], [p for _, p in ordered]
                self._weapon_actions_by_folder = pairs
        keys, paths = pairs
        start = bisect_left(keys, prefix)
        end = bisect_left(keys, prefix + '\uffff')
        return paths[start:end]


_INSPECT = re.compile('inspect|check|show', re.I)


def _weapon_action_order(row):
    name = row[1].casefold()
    phase = next((index for index, word in enumerate(('start', 'loop', 'end', 'empty'), 1)
                  if 'inspect' in name and word in name), 0)
    return (not bool(_INSPECT.search(name)), phase, row[0])


_INSTANCE=None
_INSTANCE_LOCK=threading.Lock()


def inspection_catalog():
    global _INSTANCE
    from core import loader
    catalog=loader.catalog()
    with _INSTANCE_LOCK:
        if _INSTANCE is None or _INSTANCE.catalog is not catalog or _INSTANCE.game_dir!=loader.PAK_DIR:
            _INSTANCE=InspectionCatalog(catalog,loader.PAK_DIR)
    return _INSTANCE


def playable_animations(path):
    return inspection_catalog().animations(path)


def reset_catalog():
    global _INSTANCE
    with _INSTANCE_LOCK: _INSTANCE=None


def inspectable_paths(paths=None,progress=None,cancel=None):
    index=inspection_catalog()
    candidates=paths if paths is not None else index.catalog
    paths=[p for p in candidates if index.catalog.get(p) in ('StaticMesh','SkeletalMesh')]
    result=set()
    for i,path in enumerate(paths):
        if cancel and cancel(): return result
        if index.animations(path): result.add(path)
        if progress and (i%100==0 or i+1==len(paths)): progress(i+1,len(paths))
    try:
        index.save()
    except OSError:
        # A read-only profile must not hide otherwise valid inspectable models.
        pass
    return result
