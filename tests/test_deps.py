"""Tests for the dependency health-check probes."""

import unittest

from subby import deps


class Probes(unittest.TestCase):
    def test_check_all_shape(self):
        statuses = deps.check_all()
        keys = {s.key for s in statuses}
        self.assertIn("ffmpeg", keys)
        self.assertIn("js_runtime", keys)
        for s in statuses:
            self.assertIsInstance(s.ok, bool)
            self.assertIsInstance(s.name, str)
            self.assertTrue(s.detail)

    def test_ffmpeg_is_required(self):
        self.assertTrue(deps.check_ffmpeg().required)

    def test_js_runtime_is_optional(self):
        self.assertFalse(deps.check_js_runtime().required)

    def test_missing_required_subset(self):
        statuses = deps.check_all()
        missing = deps.missing_required(statuses)
        for s in missing:
            self.assertTrue(s.required)
            self.assertFalse(s.ok)


if __name__ == "__main__":
    unittest.main()
