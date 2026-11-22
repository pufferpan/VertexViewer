"""First-person item, hand animation and attachment declared by the collection table."""
from dataclasses import dataclass
from functools import lru_cache
import struct

from core import loader
from core.items import _to_vpath
from core.sockets import _export_rows, _find, _name


@dataclass(frozen=True)
class PropInspection:
    mesh: str
    action: str
    hands: str
    socket: str


@lru_cache(maxsize=2)
def _records(directory, stamp):
    table = "../../../DeltaForce/Content/DataTables/CommonItemAsset/CommonItemAssets_Prop.uasset"
    if table not in loader.index():
        return {}
    rows, data, names = _export_rows(table)
    result = {}
    for _, props in rows:
        def field(key):
            kind, start, size = _find(props, key)
            if kind not in ("StructProperty", "SoftObjectProperty", "NameProperty") or size < 8:
                return ""
            value = _name(names, *struct.unpack_from("<ii", data, start))
            return "" if value.casefold() == "none" else value

        def asset(key):
            value = field(key)
            return _to_vpath(value) + ".uasset" if value.startswith("/Game/") else ""

        mesh = asset("Item1PMeshPath")
        if not mesh:
            continue
        record = PropInspection(mesh, asset("AnimSeqItemInspectionFPP"), asset("AnimSeqCharacterInspectionFPP"),
                                field("Item1PInspectionSocketName") or field("Item1PSocketName"))
        for path in (mesh, asset("ItemUIMeshPath"), asset("Item3PMeshPath"), asset("ItemDroppedMeshPath")):
            if path:
                result.setdefault(path.casefold(), set()).add(record)
    return result


def for_model(model):
    if "/props/" not in model.casefold():
        return ()
    try:
        return _records(loader.PAK_DIR, loader.indexed_pack_stamp()).get(model.casefold(), ())
    except (ValueError, OSError, KeyError, struct.error):
        return ()


def for_action(model, action):
    records = for_model(model)
    matches = [r for r in records if r.action and r.action.casefold() == action.casefold()]
    if len(matches) == 1:
        return matches[0]
    # Alternate inspect clips can share the same first-person grip.
    if not matches and len(records) == 1 and ("_1p" in action.casefold() or "fpp" in action.casefold()):
        return next(iter(records))
    return None
