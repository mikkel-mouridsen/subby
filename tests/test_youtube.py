"""Tests for YouTube URL parsing and filename sanitization."""

import unittest

from subby import youtube as yt


class UrlDetection(unittest.TestCase):
    def test_looks_like_url(self):
        self.assertTrue(yt.looks_like_url("https://example.com"))
        self.assertFalse(yt.looks_like_url("just text"))

    def test_is_youtube_url(self):
        for url in (
            "https://www.youtube.com/watch?v=dQw4w9WgXcQ",
            "https://youtu.be/dQw4w9WgXcQ",
            "https://www.youtube.com/shorts/dQw4w9WgXcQ",
            "https://m.youtube.com/watch?v=dQw4w9WgXcQ",
        ):
            self.assertTrue(yt.is_youtube_url(url), url)
        self.assertFalse(yt.is_youtube_url("https://vimeo.com/123"))

    def test_playlist_detection(self):
        self.assertTrue(yt.is_playlist_url("https://www.youtube.com/playlist?list=PL123"))
        # A watch URL that merely carries a list= param is still a single video.
        self.assertFalse(
            yt.is_playlist_url("https://www.youtube.com/watch?v=abc&list=PL123")
        )


class VideoId(unittest.TestCase):
    def test_watch_url(self):
        self.assertEqual(
            yt.youtube_video_id("https://www.youtube.com/watch?v=dQw4w9WgXcQ"),
            "dQw4w9WgXcQ",
        )

    def test_short_url(self):
        self.assertEqual(yt.youtube_video_id("https://youtu.be/dQw4w9WgXcQ"), "dQw4w9WgXcQ")

    def test_shorts_and_embed(self):
        self.assertEqual(
            yt.youtube_video_id("https://www.youtube.com/shorts/dQw4w9WgXcQ"),
            "dQw4w9WgXcQ",
        )
        self.assertEqual(
            yt.youtube_video_id("https://www.youtube.com/embed/dQw4w9WgXcQ"),
            "dQw4w9WgXcQ",
        )

    def test_non_youtube_returns_none(self):
        self.assertIsNone(yt.youtube_video_id("https://example.com/watch?v=short"))


class Sanitize(unittest.TestCase):
    def test_strips_forbidden_chars(self):
        self.assertNotIn("/", yt.sanitize_filename("a/b:c?d"))

    def test_empty_uses_fallback(self):
        self.assertEqual(yt.sanitize_filename("///", fallback="x"), "x")

    def test_truncates_long(self):
        self.assertLessEqual(len(yt.sanitize_filename("a" * 500)), 160)


if __name__ == "__main__":
    unittest.main()
