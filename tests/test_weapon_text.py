import struct
import unittest
import zlib

from tools.ustbin import parse_ustbin


class WeaponTextTests(unittest.TestCase):
    def test_item_name_survives_a_split_in_the_middle_of_a_chinese_character(self):
        def string(value):
            raw = (value + '\0').encode('utf-16-le')
            return struct.pack('<i', -len(raw) // 2) + raw

        def block(payload):
            packed = zlib.compress(payload)
            return struct.pack('<6Q', 0x9E2A83C1, 131072, len(packed), len(payload),
                               len(packed), len(payload)) + packed

        row = string('13110000043_Name') + string('全景红点瞄准镜') + bytes(4)
        body = struct.pack('<HH', 2, 0) + string('LOC_GameItem') + struct.pack('<I', 1) + row + bytes(8)
        payload = struct.pack('<I', len(body)) + body
        cut = payload.index('红'.encode('utf-16-le')) + 1
        blob = block(payload[:cut]) + block(payload[cut:])
        self.assertEqual(parse_ustbin(blob), ('LOC_GameItem', [('13110000043_Name', '全景红点瞄准镜')]))
        self.assertEqual(parse_ustbin(blob[:-3]), ('', []))
