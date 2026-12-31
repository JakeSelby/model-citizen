# SPDX-License-Identifier: MIT
"""The usage table names a Studio run's recorded spend and keeps spend assumed at its cap out."""
import argparse
import contextlib
import importlib.machinery
import importlib.util
import io
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

REPO = Path(__file__).resolve().parent.parent


def load(name, path):
    loader = importlib.machinery.SourceFileLoader(name, str(path))
    spec = importlib.util.spec_from_loader(name, loader)
    module = importlib.util.module_from_spec(spec)
    loader.exec_module(module)
    return module


harness = load("harness_usage_studio_lines", REPO / "bin" / "harness")
usage_log = load("usage_log_studio_lines", REPO / "claude" / "hooks" / "usage-log.py")

STUDIO_LINE = "studio: 1 run(s), 2.50 usd the runner recorded, included in TOTAL"
ASSUMED_LINE = ("assumed: 1 run(s), 5.00 usd assumed at the spend cap, the run left no spend "
                "result; not in TOTAL")


class StudioSpendLineTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.ledger = self.root / "usage.jsonl"
        self.ended = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())

    def row(self, run_id, spend, **extra):
        value = {"kind": "studio_run", "runtime": "studio", "run_id": run_id,
                 "suite_id": "paid-suite", "pricing_source": "api_credit",
                 "spend_usd": spend, "spend_cap_usd": "5.0", "ended": self.ended}
        value.update(extra)
        return value

    def table(self):
        args = argparse.Namespace(action=None, days=30, by="day", rules=False,
                                  rescan=False, conflicts=False, stance=None)
        output = io.StringIO()
        with patch.object(harness, "state_dir", return_value=self.root), \
             contextlib.redirect_stdout(output):
            self.assertEqual(harness.cmd_usage(args), 0)
        return output.getvalue()

    def test_recorded_spend_is_named_as_part_of_the_total(self):
        usage_log.upsert(self.row("run-a", 2.5), path=self.ledger)
        shown = self.table()
        self.assertRegex(shown, r"TOTAL\s+1(?:\s+0){4}\s+0%\s+2\.50")
        self.assertIn(STUDIO_LINE, shown)
        self.assertNotIn("assumed:", shown)

    def test_spend_assumed_at_the_cap_is_shown_and_left_out_of_the_total(self):
        usage_log.upsert(self.row("run-a", 2.5), path=self.ledger)
        usage_log.upsert(self.row("run-b", 5.0, spend_basis="cap"), path=self.ledger)
        shown = self.table()
        self.assertRegex(shown, r"TOTAL\s+2(?:\s+0){4}\s+0%\s+2\.50")
        self.assertIn(STUDIO_LINE, shown)
        self.assertIn(ASSUMED_LINE, shown)
        lines = shown.splitlines()
        total = next(i for i, line in enumerate(lines) if line.startswith("TOTAL"))
        self.assertEqual(lines[total + 1:total + 3], [STUDIO_LINE, ASSUMED_LINE])

    def test_a_window_without_studio_runs_prints_neither_line(self):
        usage_log.upsert({"kind": "session", "runtime": "claude-code", "session_id": "s-1",
                          "models": ["claude-sonnet-5"], "ended": self.ended, "input": 10,
                          "output": 20, "cache_read": 0, "cache_write": 0},
                         path=self.ledger)
        shown = self.table()
        self.assertNotIn("studio:", shown)
        self.assertNotIn("assumed:", shown)


if __name__ == "__main__":
    unittest.main()
