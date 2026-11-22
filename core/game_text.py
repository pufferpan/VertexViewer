"""Game-owned display names, joined through FText keys and DataTable references.

Caches are isolated by installation and pak fingerprint. No generated translations
or directory-neighbour guesses are promoted to game names.
"""
from __future__ import annotations

from collections import defaultdict
import hashlib
import json
import os
from pathlib import Path
import re
import struct
import threading

_LOCK = threading.RLock()
_FORMAT = 5
CHARACTER_NAMES_VERSION = 3
_NAME_FIELDS = ('name', 'displayname', 'itemname', 'weaponname', 'skinname',
                'resourcename', 'heroname', 'avatarname', 'showname', 'title',
                'animshowname', 'heroitemname', 'fashionname')
_TERM = re.compile(r'\[Term#([^\]]+)\]')


def installation_stamp():
    from core import loader
    stamp = loader.indexed_pack_stamp()
    return hashlib.sha256(f"{_FORMAT}:{stamp}".encode()).hexdigest()[:24]


def cache_path():
    root = Path(os.environ.get('LOCALAPPDATA', str(Path.home()))) / 'VertexViewer' / 'game-text'
    return root / (installation_stamp() + '.json')


def read_cache():
    try:
        return json.loads(cache_path().read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return {}


def asset_path(ref):
    ref = str(ref).replace('\\', '/').strip().split("'")[-2] if "'" in str(ref) else str(ref).replace('\\', '/').strip()
    if not ref.startswith('/Game/'):
        return ''
    return '../../../DeltaForce/Content/' + ref[6:].split('.')[0] + '.uasset'


def _fstring(data, offset, end=None):
    end = len(data) if end is None else end
    if offset + 4 > end:
        raise ValueError('Truncated string')
    n, = struct.unpack_from('<i', data, offset)
    size = abs(n) * (2 if n < 0 else 1)
    start = offset + 4
    if size > 1024 * 1024 or start + size > end:
        raise ValueError('Invalid string length')
    text = data[start:start+size].decode('utf-16-le' if n < 0 else 'utf-8').rstrip('\0')
    return text, start + size


def text_reference(data, offset, size, names):
    """FText flags + history: StringTableEntry(11), Base(0), invariant(-1)."""
    end = offset + size
    if size < 5:
        return '', '', ''
    history, = struct.unpack_from('<b', data, offset+4)
    try:
        if history == 11 and size >= 17:
            i, number = struct.unpack_from('<ii', data, offset+5)
            if not 0 <= i < len(names):
                return '', '', ''
            table = names[i].rsplit('/', 1)[-1].rsplit('.', 1)[-1]
            key, _ = _fstring(data, offset+13, end)
            return table, key, ''
        if history == 0:
            ns, pos = _fstring(data, offset+5, end)
            key, pos = _fstring(data, pos, end)
            source, _ = _fstring(data, pos, end)
            return ns, key, source
    except (ValueError, UnicodeError, struct.error):
        pass
    return '', '', ''


class TextResolver:
    def __init__(self, tables):
        self.tables = tables
        self.keys = defaultdict(set)
        for rows in tables.values():
            for key, text in rows.items():
                if text:
                    self.keys[key].add(text)

    def resolve(self, namespace, key, source=''):
        text = self.tables.get(namespace, {}).get(key, '')
        if not text and len(self.keys.get(key, ())) == 1:
            text = next(iter(self.keys[key]))
        if not text and re.search(r'[\u4e00-\u9fff]', source):
            text = source
        for _ in range(8):
            terms = _TERM.findall(text)
            if not terms:
                break
            for term in terms:
                item_text = self.tables.get('LOC_GameItem', {}).get(term)
                values = {item_text} if item_text else self.keys.get(term, set())
                if len(values) != 1:
                    return ''
                text = text.replace('[Term#' + term + ']', next(iter(values)))
        return '' if _TERM.search(text) else text.strip()


def row_asset_refs(data, props, names, depth=0):
    """Read tagged nested character FPP/TPP/UI structs without scanning raw bytes."""
    from core.sockets import _Rd, _read_props, _name
    refs = []
    if depth > 6:
        return refs
    for field, typ, _, _, offset, size in props:
        if typ in ('SoftObjectProperty', 'StructProperty') and size in (12, 16):
            if typ == 'StructProperty':
                # The serialized tag carries its struct name before GUID/flag.
                # Float vectors also occupy 12 bytes; their bits are not paths.
                type_index = struct.unpack_from('<i', data, offset-25)[0] if offset >= 25 else -1
                if not 0 <= type_index < len(names) or names[type_index] not in ('SoftObjectPath', 'SoftClassPath'):
                    continue
            n, number = struct.unpack_from('<ii', data, offset)
            ref = asset_path(_name(names, n, number))
            if ref:
                refs.append((field, ref))
        elif typ in ('StructProperty', 'ArrayProperty') and size > 16:
            reader = _Rd(data, offset + (4 if typ == 'ArrayProperty' else 0))
            end = offset+size
            try:
                while reader.o+8 <= end:
                    before = reader.o
                    nested = _read_props(reader, names)
                    if reader.o <= before:
                        break
                    bounded = [p for p in nested if offset <= p[4] and p[4]+p[5] <= end]
                    refs.extend(row_asset_refs(data, bounded, names, depth+1))
                    if reader.o >= end:
                        break
            except (ValueError, IndexError, struct.error):
                pass
    return refs


def character_family(path):
    """Asset identity shared by the game's HD/3P/UI representations."""
    match = re.search(r'/(?:Hero|Hero_HD)/([^/]+)', path, re.I)
    return re.sub(r'_HD$', '', match[1], flags=re.I).casefold() if match else ''


def character_variant(path):
    """Keep skin identity; remove only the mesh part/view suffix."""
    stem = path.rsplit('/', 1)[-1].rsplit('.', 1)[0]
    return re.split(r'_(?:Body|Face|Upper|Lower|Hair)(?:_|$)', stem, maxsplit=1, flags=re.I)[0].casefold()


def enrich_character_names(result):
    """Resolve shared character meshes through Hero/Fashion/Avatar ownership.

    Several skins reuse one body or face. Their common hero name is the only
    unambiguous display name for that shared mesh; skin-specific names remain
    available when every referencing row agrees.
    """
    from core import loader
    from core.sockets import _export_rows, _name
    from tools.ustbin import parse_ustbin
    idx = loader.index()
    tables = {}
    for path in idx:
        if path.endswith(('/LOC_HeroData.ustbin', '/LOC_HeroFashionData.ustbin')):
            name, rows = parse_ustbin(loader.read_entry(path))
            tables[name] = dict(rows)
    resolver = TextResolver(tables)
    heroes, fashion, owners = {}, {}, {}
    for table_name in ('HeroData', 'HeroFashionData'):
        path = next((p for p in idx if p.endswith('/'+table_name+'.uasset')), '')
        if not path:
            continue
        rows, data, names = _export_rows(path)
        for row, props in rows:
            for field, typ, _, _, offset, size in props:
                if field == 'Name' and typ == 'TextProperty':
                    value = resolver.resolve(*text_reference(data, offset, size, names))
                    if value:
                        (heroes if table_name == 'HeroData' else fashion)[row] = value
                if field == 'BelongedHeroID' and size == 8:
                    owners[row] = str(struct.unpack_from('<q', data, offset)[0])
    votes = defaultdict(list)
    source = next((p for p in idx if p.endswith('/CharacterAvatarData.uasset')), '')
    if source:
        rows, data, names = _export_rows(source)
        for row, props in rows:
            owner = heroes.get(row) or heroes.get(owners.get(row, ''), '')
            label = fashion.get(row) or owner
            if not label:
                continue
            for field, ref in row_asset_refs(data, props, names):
                if field != 'MeshPath' or not any(s in ref.casefold() for s in ('/hero/', '/hero_hd/', '/charappear/')):
                    continue
                votes[ref].append((label, owner))
    added = 0
    identities = defaultdict(set)
    for ref in list(result['map']):
        rec = result['map'][ref]
        if rec.get('src') == source and rec.get('hero') and rec.get('conf') == .95:
            del result['map'][ref]
    for ref, variants in votes.items():
        labels = {v[0] for v in variants}
        owners_for_mesh = {v[1] for v in variants}
        label = next(iter(labels)) if len(labels) == 1 else (
            next(iter(owners_for_mesh)) if len(owners_for_mesh) == 1 else '')
        if not label:
            continue
        owner = next(iter(owners_for_mesh)) if len(owners_for_mesh) == 1 else ''
        if owner and character_family(ref):
            identities[character_variant(ref)].add(owner)
        result['map'][ref] = dict(cn=label, hero=owner, pkg=ref, src=source, official=True, conf=1.0,
                                  aliases=sorted(x for x in owners_for_mesh if x and x != label))
        added += 1
    # Only propagate an identity when every game-table reference agrees.
    # This covers alternate Body/UI meshes without inventing a skin name.
    for ref in idx:
        owners_for_variant = identities.get(character_variant(ref), set())
        if len(owners_for_variant) != 1 or not character_family(ref) or not ref.endswith('.uasset'):
            continue
        if any(s in ref.casefold() for s in ('/textures/', '/materials/', '/animation/')):
            continue
        if ref.rsplit('/', 1)[-1].startswith(('ABP_', 'MI_')):
            continue
        if not re.search(r'_(Body|Face|Upper|Lower|Hair)(?:_|\.)', ref.rsplit('/', 1)[-1], re.I):
            continue
        owner = next(iter(owners_for_variant))
        record = result['map'].get(ref)
        if record and record.get('official'):
            record.setdefault('hero', owner)
            record['aliases'] = sorted(set(record.get('aliases', ())) | {owner})
        elif not record:
            result['map'][ref] = dict(cn=owner, hero=owner, pkg=ref, src=source,
                                      official=True, conf=.95, aliases=[])
            added += 1
    result['character_names_version'] = CHARACTER_NAMES_VERSION
    result['source']['character_mesh_names'] = added
    return result


def _save(path, result):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(f'.{os.getpid()}.{threading.get_ident()}.tmp')
    tmp.write_text(json.dumps(result, ensure_ascii=False), encoding='utf-8')
    os.replace(tmp, path)


def scan(*, force=False, progress=None, cancel=None):
    from core import loader
    from core.sockets import _export_rows, _name
    from tools.ustbin import parse_ustbin

    def report(s):
        if progress:
            progress(s)

    def cancelled():
        if cancel and cancel():
            raise InterruptedError('已取消游戏文本扫描')

    with _LOCK:
        path = cache_path()
        if not force:
            cached = read_cache()
            if cached.get('format') == _FORMAT:
                if cached.get('character_names_version', 0) < CHARACTER_NAMES_VERSION:
                    cancelled()
                    enrich_character_names(cached)
                    _save(path, cached)
                return cached
        idx = loader.index()
        targets = sorted(p for p in idx if p.lower().endswith('.ustbin'))
        tables = {}
        failures = []
        for i, p in enumerate(targets):
            cancelled()
            try:
                name, rows = parse_ustbin(loader.read_entry(p))
                if rows:
                    tables.setdefault(name, {}).update(dict(rows))
            except Exception as exc:
                failures.append({'asset': p, 'error': str(exc)[:160]})
            if i % 25 == 0:
                report(f'读取游戏中文文本 {i+1}/{len(targets)}')
        resolver = TextResolver(tables)
        targets = sorted(p for p in idx if '/DataTables/' in p and p.endswith('.uasset'))
        records = []
        by_id = defaultdict(dict)
        ok = 0
        for i, p in enumerate(targets):
            cancelled()
            try:
                rows, data, names = _export_rows(p)
                ok += bool(rows)
                for row, props in rows:
                    text_candidates = []
                    refs = row_asset_refs(data, props, names)
                    for field, typ, _, _, offset, size in props:
                        low = field.casefold()
                        if typ == 'TextProperty' and low in _NAME_FIELDS:
                            ns, key, source = text_reference(data, offset, size, names)
                            text = resolver.resolve(ns, key, source)
                            if text:
                                text_candidates.append((_NAME_FIELDS.index(low), text, ns, key))
                    text_candidates.sort()
                    picked = text_candidates[0] if text_candidates else None
                    if picked and re.fullmatch(r'\d{5,}', row):
                        by_id[row][picked[1]] = (picked, p)
                    if refs:
                        records.append((p, row, picked, refs))
            except Exception as exc:
                failures.append({'asset': p, 'error': str(exc)[:160]})
            if i % 40 == 0:
                report(f'关联游戏名称与模型 {i+1}/{len(targets)}')
        mapping = {}
        ambiguous = set()
        for table, row, picked, refs in records:
            direct = picked is not None
            if picked is None:
                candidates = by_id.get(row, {})
                if len(candidates) == 1:
                    picked, _ = next(iter(candidates.values()))
            if picked is None:
                continue
            _, text, ns, key = picked
            for field, ref in refs:
                # Only names joined to a displayable model or a real action.
                if not any(w in ref.lower() for w in ('/models/', '/commerical/', '/commercial/')):
                    continue
                rec = dict(cn=text, pkg=ref, src=table, row=row, ns=ns, key=key,
                           prop=field, conf=1.0 if direct else .95, official=True)
                old = mapping.get(ref)
                if old and old['cn'] != text and old['conf'] == rec['conf']:
                    ambiguous.add(ref)
                elif not old or rec['conf'] > old['conf']:
                    mapping[ref] = rec
                    ambiguous.discard(ref)
        for ref in ambiguous:
            mapping.pop(ref, None)
        cancelled()
        result = dict(format=_FORMAT, map=mapping, source=dict(
            installation=loader.PAK_DIR, string_tables=len(tables),
            datatables=ok, failures=failures, ambiguous=len(ambiguous)),
            generated=__import__('datetime').datetime.now().isoformat(timespec='seconds'))
        if not tables or not mapping:
            raise ValueError('当前游戏资源中未读到可关联的中文名；请检查游戏目录和资源完整性。')
        enrich_character_names(result)
        _save(path, result)
        report(f'已读取 {len(mapping):,} 条游戏原文名称')
        return result
