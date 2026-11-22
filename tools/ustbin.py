"""Read the game's cooked Unreal string tables, including multi-block archives."""
import struct
import sys
import zlib


_HEADER = struct.Struct("<6Q")
_MAGIC = 0x9E2A83C1


def _payload(blob):
    data = bytearray()
    offset = 0
    while offset < len(blob):
        magic, capacity, packed, size, chunk_packed, chunk_size = _HEADER.unpack_from(blob, offset)
        offset += _HEADER.size
        if (magic != _MAGIC or (chunk_packed, chunk_size) != (packed, size)
                or not 0 < size <= capacity or packed > len(blob) - offset):
            raise ValueError("Invalid string table block")
        decoder = zlib.decompressobj()
        block = decoder.decompress(blob[offset:offset + packed], size + 1)
        if len(block) != size or not decoder.eof or decoder.unused_data:
            raise ValueError("Incomplete string table block")
        data.extend(block)
        offset += packed
    return data


def read_fstring(buf, pos):
    count, = struct.unpack_from("<i", buf, pos)
    pos += 4
    width = 2 if count < 0 else 1
    end = pos + abs(count) * width
    if end > len(buf):
        raise ValueError("Truncated string table entry")
    if not count:
        return "", pos
    if any(buf[end-width:end]):
        raise ValueError("Unterminated string table entry")
    return buf[pos:end-width].decode("utf-16-le" if count < 0 else "utf-8"), end


def parse_ustbin(blob):
    """Return (namespace, key/text pairs). Incomplete tables have no usable rows."""
    try:
        data = _payload(blob)
        size, version = struct.unpack_from("<IH", data)
        if size != len(data) - 4 or version != 2:
            return "", []
        name, pos = read_fstring(data, 8)
        count, = struct.unpack_from("<I", data, pos)
        pos += 4
        rows = []
        for _ in range(count):
            key, pos = read_fstring(data, pos)
            value, pos = read_fstring(data, pos)
            pos += 4  # Serialized entry hash
            if not key or pos > len(data):
                return "", []
            rows.append((key, value))
        return name, rows
    except (struct.error, ValueError, zlib.error):
        return "", []


def table_of(blob):
    return parse_ustbin(blob)


def main():
    import os

    sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    from core import loader

    filt = sys.argv[1] if len(sys.argv) > 1 else ""
    limit = int(sys.argv[2]) if len(sys.argv) > 2 else 4
    targets = [p for p in loader.index()
               if p.endswith(".ustbin") and filt.lower() in p.lower()]
    print("候选 .ustbin", len(targets))
    shown = 0
    for path in targets:
        if shown >= limit:
            break
        try:
            blob = loader.load_blobs(path).get("ustbin") or b""
        except Exception as exc:                              # noqa: BLE001
            print("  读取失败", path.rsplit("/", 1)[-1], repr(exc)[:60])
            continue
        name, rows = parse_ustbin(blob)
        print(f"{name or os.path.basename(path)}: {len(rows)} 行")
        for key, text in rows[:4]:
            print("    ", key[:52], "=", text[:46])
        shown += 1


if __name__ == "__main__":
    main()
