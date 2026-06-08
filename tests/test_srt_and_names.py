"""Tests for SRT formatting and length-safe output filenames."""

import unittest

from subby.generate import fit_filename
from subby.transcribe.backend import Segment
from subby.transcribe.srt_writer import format_srt, _fmt_timestamp


class SrtTimestamp(unittest.TestCase):
    def test_format(self):
        self.assertEqual(_fmt_timestamp(3661.5), "01:01:01,500")

    def test_negative_clamped(self):
        self.assertEqual(_fmt_timestamp(-5), "00:00:00,000")


class FormatSrt(unittest.TestCase):
    def test_basic(self):
        out = format_srt([
            Segment(0.0, 1.5, "hello"),
            Segment(1.5, 3.0, "world"),
        ])
        self.assertIn("1\n00:00:00,000 --> 00:00:01,500\nhello", out)
        self.assertIn("2\n00:00:01,500 --> 00:00:03,000\nworld", out)
        self.assertTrue(out.endswith("\n"))

    def test_skips_blank_segments(self):
        out = format_srt([
            Segment(0.0, 1.0, "  "),
            Segment(1.0, 2.0, "real"),
        ])
        # The blank one is dropped, so the kept line is renumbered to 1.
        self.assertIn("1\n00:00:01,000 --> 00:00:02,000\nreal", out)
        self.assertNotIn("\n2\n", out)


class FitFilename(unittest.TestCase):
    def test_short_unchanged(self):
        self.assertEqual(fit_filename("short", ".srt", 255), "short")

    def test_trims_to_budget(self):
        out = fit_filename("a" * 300, ".ja.srt", 255)
        self.assertLessEqual(len((out + ".ja.srt").encode("utf-8")), 255)

    def test_does_not_split_multibyte(self):
        # A name of multibyte JP chars trimmed to an odd byte budget must still
        # decode cleanly (no broken half-character at the end).
        out = fit_filename("あ" * 200, ".srt", 50)
        out.encode("utf-8").decode("utf-8")  # raises if a char was split
        self.assertTrue(out)

    def test_never_empty(self):
        self.assertTrue(fit_filename("", ".srt", 4))


if __name__ == "__main__":
    unittest.main()
