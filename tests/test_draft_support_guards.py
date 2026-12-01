"""The run-token shape check and the discard guard's failure reporting in ``draft_support``."""
from __future__ import annotations

import os
import subprocess
import tempfile
import unittest
from pathlib import Path

import draft_support

ROOT = draft_support.ROOT


class RunTokenShapeTests(unittest.TestCase):
    def test_a_minted_token_passes(self):
        token = draft_support.new_run_token()
        self.assertEqual(draft_support.check_token(token), token)

    def test_a_trailing_newline_is_refused(self):
        token = draft_support.new_run_token()
        for bad in (token + "\n", token + "\r\n", "\n" + token, token + " "):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                draft_support.check_token(bad)

    def test_draft_name_refuses_a_token_with_a_trailing_newline(self):
        with self.assertRaises(ValueError):
            draft_support.draft_name("guard-", draft_support.new_run_token() + "\n")


class DiscardFailureReportingTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        home = Path(os.path.realpath(temporary.name)) / "home"
        config = home / ".config" / "agent-harness" / "config.json"
        config.parent.mkdir(parents=True)
        config.write_bytes((ROOT / "config.example.json").read_bytes())
        self.env = {key: value for key, value in os.environ.items()
                    if not key.startswith("HARNESS_")}
        self.env.update({
            "HOME": str(home),
            "HARNESS_HOME": str(home),
            "HARNESS_WORKTREE_ROOT": str(Path(temporary.name) / "worktrees"),
        })
        # Never created: discarding it fails, which stands in for any failed discard.
        self.name = draft_support.draft_name("guard-absent-")

    @staticmethod
    def _stop():
        raise subprocess.TimeoutExpired("studio", 10)

    def test_a_failed_discard_is_reported_when_stopping_raised_first(self):
        with self.assertRaises(AssertionError) as caught:
            draft_support.discard_draft(self, self.name, self.env, stop=self._stop, attempts=1)
        self.assertIn("TimeoutExpired", str(caught.exception))
        self.assertIsInstance(caught.exception.__cause__, subprocess.TimeoutExpired)

    def test_a_failed_discard_without_a_stop_error_is_a_plain_assertion(self):
        with self.assertRaises(AssertionError) as caught:
            draft_support.discard_draft(self, self.name, self.env, attempts=1)
        self.assertNotIn("stopping the writer", str(caught.exception))


if __name__ == "__main__":
    unittest.main()
