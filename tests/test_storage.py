"""Tests for atomic writes and config/library persistence."""

import json
import os
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from subby import config as config_mod
from subby.config import Config, atomic_write_text
from subby.library import Library, LibraryEntry


class AtomicWrite(unittest.TestCase):
    def test_roundtrip(self):
        with TemporaryDirectory() as d:
            p = Path(d) / "sub" / "file.json"
            atomic_write_text(p, '{"a": 1}')
            self.assertEqual(p.read_text(), '{"a": 1}')

    def test_mode_applied(self):
        with TemporaryDirectory() as d:
            p = Path(d) / "secret.json"
            atomic_write_text(p, "x", mode=0o600)
            self.assertEqual(p.stat().st_mode & 0o777, 0o600)

    def test_no_temp_files_left_behind(self):
        with TemporaryDirectory() as d:
            p = Path(d) / "file.json"
            atomic_write_text(p, "x")
            leftovers = [q for q in Path(d).iterdir() if q != p]
            self.assertEqual(leftovers, [])

    def test_overwrite_preserves_old_on_failure(self):
        # If serialization fails before the write, the old file is untouched.
        with TemporaryDirectory() as d:
            p = Path(d) / "file.json"
            atomic_write_text(p, "original")
            with self.assertRaises(TypeError):
                atomic_write_text(p, json.dumps(object()))  # not serializable
            self.assertEqual(p.read_text(), "original")


class ConfigPersistence(unittest.TestCase):
    def setUp(self):
        self._dir = TemporaryDirectory()
        self._old_dir = config_mod.CONFIG_DIR
        self._old_file = config_mod.CONFIG_FILE
        config_mod.CONFIG_DIR = Path(self._dir.name)
        config_mod.CONFIG_FILE = Path(self._dir.name) / "config.json"

    def tearDown(self):
        config_mod.CONFIG_DIR = self._old_dir
        config_mod.CONFIG_FILE = self._old_file
        self._dir.cleanup()

    def test_save_load_roundtrip(self):
        c = Config(api_key="abc", asbplayer_port=9000)
        c.save()
        loaded = Config.load()
        self.assertEqual(loaded.api_key, "abc")
        self.assertEqual(loaded.asbplayer_port, 9000)

    def test_config_is_owner_only(self):
        Config(api_key="secret").save()
        self.assertEqual(config_mod.CONFIG_FILE.stat().st_mode & 0o777, 0o600)

    def test_unknown_keys_ignored(self):
        config_mod.CONFIG_FILE.write_text('{"api_key": "x", "bogus": 1}')
        loaded = Config.load()
        self.assertEqual(loaded.api_key, "x")

    def test_corrupt_file_falls_back_to_defaults(self):
        config_mod.CONFIG_FILE.write_text("{ not json")
        loaded = Config.load()
        self.assertEqual(loaded.api_key, "")


class LibraryPersistence(unittest.TestCase):
    def _entry(self, path, vid=None):
        return LibraryEntry(srt_path=path, title="t", kind="url", created_at=1.0, video_id=vid)

    def test_add_and_reload(self):
        with TemporaryDirectory() as d:
            lib_path = Path(d) / "library.json"
            lib = Library(lib_path)
            lib.add(self._entry("/x/a.srt", vid="abcdefghijk"))
            self.assertTrue(Library(lib_path).has_path("/x/a.srt"))

    def test_dedupe_by_video_id(self):
        with TemporaryDirectory() as d:
            lib_path = Path(d) / "library.json"
            lib = Library(lib_path)
            lib.add(self._entry("/x/a.srt", vid="abcdefghijk"))
            lib.add(self._entry("/x/b.srt", vid="abcdefghijk"))
            self.assertEqual(len(lib.entries()), 1)
            self.assertTrue(lib.has_path("/x/b.srt"))

    def test_save_is_valid_json(self):
        with TemporaryDirectory() as d:
            lib_path = Path(d) / "library.json"
            Library(lib_path).add(self._entry("/x/a.srt"))
            json.loads(lib_path.read_text())  # raises if malformed


if __name__ == "__main__":
    unittest.main()
