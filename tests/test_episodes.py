"""Tests for filename → episode parsing and archive extraction."""

import io
import unittest
import zipfile
from pathlib import Path

from subby import episodes as ep


class ParseEpisodeNumber(unittest.TestCase):
    def test_sxxexx(self):
        self.assertEqual(ep.parse_episode_number("Show S01E07 [1080p].mkv"), 7)

    def test_dash_number(self):
        self.assertEqual(ep.parse_episode_number("[Group] Show - 12 (BD 1080p).mkv"), 12)

    def test_e_prefix(self):
        self.assertEqual(ep.parse_episode_number("Show.E09.mkv"), 9)

    def test_bare_number(self):
        self.assertEqual(ep.parse_episode_number("Show 05.mkv"), 5)

    def test_resolution_is_not_episode(self):
        # 1080 is resolution noise, not an episode number.
        self.assertIsNone(ep.parse_episode_number("Show [1080p].mkv"))

    def test_small_episode_numbers_not_eaten_as_bit_depth(self):
        # 8/10/12/14/16 are only noise with a unit ("10bit"); bare they're episodes.
        for n in (8, 10, 12, 14, 16):
            self.assertEqual(
                ep.parse_episode_number(f"[Grp] Show - {n:02d} [1080p][10bit].mkv"),
                n,
                f"episode {n} should parse",
            )

    def test_ambiguous_returns_none(self):
        # Two bare numbers, no clear episode marker.
        self.assertIsNone(ep.parse_episode_number("Show 03 07 raw.mkv"))


class GuessShowName(unittest.TestCase):
    def test_strips_episode_and_tags(self):
        self.assertEqual(ep.guess_show_name(Path("[Grp] Cool Show - 05 [1080p]")), "Cool Show")

    def test_strips_season_marker(self):
        self.assertEqual(ep.guess_show_name(Path("Cool Show S02")), "Cool Show")


class ArchiveExtraction(unittest.TestCase):
    def _zip(self, files):
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as z:
            for name, data in files:
                z.writestr(name, data)
        return buf.getvalue()

    def test_flattens_nested_and_dedupes(self):
        blob = self._zip([
            ("srt/Show - 01.srt", "A"),
            ("ass/Show - 01.srt", "A"),  # identical dup in another folder
            ("Show - 02.ass", "B"),
        ])
        members = ep.extract_subtitle_members(blob, "x.zip")
        names = sorted(n for n, _ in members)
        self.assertEqual(names, ["Show - 01.srt", "Show - 02.ass"])

    def test_keeps_distinct_same_name(self):
        blob = self._zip([
            ("v1/Show - 01.srt", "A"),
            ("v2/Show - 01.srt", "DIFFERENT"),
        ])
        members = ep.extract_subtitle_members(blob, "x.zip")
        self.assertEqual(len(members), 2)

    def test_skips_macos_junk(self):
        blob = self._zip([
            ("Show - 01.srt", "A"),
            ("__MACOSX/._Show - 01.srt", "junk"),
            ("._Show - 02.srt", "junk"),
        ])
        members = ep.extract_subtitle_members(blob, "x.zip")
        self.assertEqual([n for n, _ in members], ["Show - 01.srt"])

    def test_ignores_non_subtitles(self):
        blob = self._zip([("readme.txt", "hi"), ("Show - 01.srt", "A")])
        members = ep.extract_subtitle_members(blob, "x.zip")
        self.assertEqual([n for n, _ in members], ["Show - 01.srt"])

    def test_unsupported_format_raises(self):
        with self.assertRaises(ep.ArchiveError):
            ep.extract_subtitle_members(b"...", "x.rar")

    def test_corrupt_zip_raises(self):
        with self.assertRaises(ep.ArchiveError):
            ep.extract_subtitle_members(b"not a zip", "x.zip")


class TargetPath(unittest.TestCase):
    def test_inserts_language_tag(self):
        out = ep.target_subtitle_path(Path("/a/Show - 01.mkv"), ".srt", "jpn")
        self.assertEqual(out, Path("/a/Show - 01.jpn.srt"))


if __name__ == "__main__":
    unittest.main()
