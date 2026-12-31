# SPDX-License-Identifier: MIT
"""Baseline recording writes each record whole, after a torn tail or a short write."""
import os
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_studio_security  # noqa: E402,F401  (puts lib on the path)
from test_studio_periods import Home, days_ago  # noqa: E402
from harness_core.studio import baseline, periods  # noqa: E402


class BaselineWriteTests(unittest.TestCase):
    def setUp(self):
        self.home = Home(self)
        patcher = mock.patch.dict(os.environ)
        patcher.start()
        self.addCleanup(patcher.stop)
        os.environ.pop("CLAUDE_CONFIG_DIR", None)

    def test_a_short_write_is_completed(self):
        real = os.write
        calls = []

        def short(descriptor, data):
            calls.append(len(data))
            return real(descriptor, bytes(data[:7]) if len(calls) == 1 else data)
        with mock.patch.object(baseline.os, "write", side_effect=short):
            baseline.record(self.home.root, "one", now=days_ago(1))
        self.assertGreater(len(calls), 1)
        self.assertEqual([b["label"] for b in baseline.recorded(self.home.root)], ["one"])

    def test_a_torn_tail_does_not_swallow_the_next_record(self):
        path = periods.baselines_path(self.home.root)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b'{"schema_version": 1, "id": "torn", "ts": "2026-')
        baseline.record(self.home.root, "after", now=days_ago(1))
        self.assertEqual([b["label"] for b in baseline.recorded(self.home.root)], ["after"])


if __name__ == "__main__":
    unittest.main()
