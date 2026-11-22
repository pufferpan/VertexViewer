import json
import os
from dataclasses import replace
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from core import game_library as library
from core import game_profiles as games


class GameProfileTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name)
        env = patch.dict(os.environ, LOCALAPPDATA=temp.name)
        env.start()
        self.addCleanup(env.stop)

    def test_profiles_keep_legacy_and_game_credentials_separate(self):
        games.home().mkdir()
        (games.home() / "config.json").write_text(json.dumps({"game_root": "legacy"}))
        a, b = games.new_profile(), games.new_profile()
        if os.name == "nt":
            key = os.urandom(32).hex()
            a = replace(a, secret=games.seal_key(key))
            self.assertEqual(games.read_key(a), "0x" + key)
        games.remember(a, activate=True)
        games.remember(b)
        saved = {p.id: p for p in games.profiles()}
        self.assertEqual(saved["builtin"].root, "legacy")
        self.assertEqual(saved["builtin"].name, "三角洲行动")
        self.assertEqual(games.active_id(), a.id)
        self.assertFalse(saved[b.id].secret)
        self.assertFalse(games.onboarding_complete())
        games.remember(b, activate=True, welcomed=True)
        self.assertTrue(games.onboarding_complete())
        self.assertEqual(games.active_id(), b.id)
        self.assertNotEqual(library.cache_dir(a), library.cache_dir(b))
        if os.name == "nt":
            self.assertNotIn(key.encode(), (games.home() / "game-profiles.sqlite3").read_bytes())

    def test_archive_update_and_failed_rescan_preserve_previous_results(self):
        root = self.base / "Sample"
        paks = root / "Project/Content/Paks"
        paks.mkdir(parents=True)
        pak = paks / "main.pak"
        pak.write_bytes(b"old")
        p = replace(games.new_profile(str(root)), engine="GAME_UE4_27")
        def index(command, tmp, *args):
            tmp.write_text('{"/Game/Tree.Tree":"StaticMesh"}')
        with patch.object(library, "bridge", side_effect=index) as bridge:
            self.assertEqual(len(library.scan(p)), 1)
            library.scan(p)
            self.assertEqual(bridge.call_count, 1)
        with patch.object(library, "bridge", side_effect=ValueError("failed")):
            with self.assertRaises(ValueError):
                library.scan(p, refresh=True)
            self.assertIn("/Game/Tree.Tree", library.scan(p))
        first = library.archive_state(p, lambda: False)[2]
        pak.write_bytes(b"changed")
        self.assertNotEqual(first, library.archive_state(p, lambda: False)[2])

    def test_identical_mapping_in_new_extraction_folder_reuses_cache(self):
        root = self.base / "archive"
        root.mkdir()
        (root / "assets.pak").touch()
        p = games.new_profile(str(root))
        a, b = self.base / "one.usmap", self.base / "two.usmap"
        for resource in (a, b):
            resource.write_bytes(b"schema")
        def cache(path):
            return library.archive_state(replace(p, mapping=str(path)), lambda: False)[2]
        self.assertEqual(cache(a), cache(b))
        b.write_bytes(b"update")
        self.assertNotEqual(cache(a), cache(b))

    def test_local_catalog_and_cancel(self):
        root = self.base / "files"
        root.mkdir()
        (root / "Tree.GLB").touch()
        (root / "Readme.txt").touch()
        p = games.new_profile(str(root))
        self.assertEqual(library.scan(p), {"Tree.GLB": "GLB"})
        with self.assertRaises(InterruptedError):
            library.scan(p, lambda: True)
        with self.assertRaises(ValueError):
            library.model(p, "../files/Readme.txt")

    def test_mapping_bound_to_verified_game_and_version(self):
        p = replace(games.new_profile(), root="ThereExistsNobody", engine="GAME_UE5_3")
        self.assertTrue(library.mapping_for(p).is_file())
        self.assertIsNone(library.mapping_for(replace(p, engine="GAME_UE5_4")))
        self.assertIsNone(library.mapping_for(replace(p, root="AnotherGame")))
        manual = self.base / "Game.usmap"
        self.assertEqual(library.mapping_for(replace(p, mapping=str(manual))), manual)
