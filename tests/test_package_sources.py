"""Launcher archives enter the viewer's index after download completion."""
import struct
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from core import loader
from core.pak import FOOTER_SIZE, PAK_MAGIC


def _write_pak_footer(path: Path) -> None:
    header = bytes(128)
    footer = struct.pack("<IIqq", PAK_MAGIC, 11, 16, 64)
    path.write_bytes(header + footer.ljust(FOOTER_SIZE, b"\0"))


class PackageSourcesTest(unittest.TestCase):
    def test_complete_download_changes_archive_set(self):
        with tempfile.TemporaryDirectory() as temp:
            parent = Path(temp)
            primary = parent / "Game" / "Content" / "Paks"
            installed = parent / "Game" / "PackContent" / "Paks"
            downloads = parent / "rail_files" / "package_cache" / "Game" / "PackContent" / "Paks"
            for directory in (primary, installed, downloads):
                directory.mkdir(parents=True)
            _write_pak_footer(primary / "base.pak")
            _write_pak_footer(installed / "addon.pak")
            _write_pak_footer(downloads / "addon.pak")
            incoming = downloads / "weapon-skins.pak"
            incoming.write_bytes(b"in progress")

            with patch.object(loader, "PAK_DIR", str(primary)):
                before = loader.pak_inventory()
                self.assertEqual([entry[0] for entry in before],
                                 ["base.pak", str(installed / "addon.pak")])
                _write_pak_footer(incoming)
                after = loader.pak_inventory()
                self.assertEqual(after[-1][0], str(incoming))
                self.assertNotEqual(loader._index_stamp(before), loader._index_stamp(after))

    def test_replacing_one_package_invalidates_the_index(self):
        before = (("a.pak", "/Game/Content/Paks/a.pak", 100, 7),
                  ("b.pak", "/Game/Content/Paks/b.pak", 200, 9))
        after = (("a.pak", "/Game/Content/Paks/a.pak", 150, 7), before[1])
        self.assertNotEqual(loader._index_stamp(before), loader._index_stamp(after))
