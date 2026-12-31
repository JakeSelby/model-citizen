# SPDX-License-Identifier: MIT
"""The native acceptance launcher: which retry argument pairs it accepts before it execs."""
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "lib"))
from harness_core.studio import native_runner  # noqa: E402


class RetryArgumentTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name) / "repo"
        (self.root / "scripts").mkdir(parents=True)
        (self.root / "scripts" / "native_acceptance.py").write_text("", encoding="utf-8")
        env = dict({k: v for k, v in os.environ.items() if not k.startswith("GIT_")},
                   GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t",
                   GIT_COMMITTER_NAME="t", GIT_COMMITTER_EMAIL="t")
        for argv in (("init", "-q"), ("add", "."), ("commit", "-q", "-m", "one")):
            subprocess.run(("git", "-C", str(self.root), "-c", "commit.gpgsign=false") + argv,
                           check=True, capture_output=True, env=env)
        self.evidence = Path(temp.name) / "evidence"

    def launch(self, progress_id, retry_source, retry_case):
        argv = ["--root", str(self.root), "--source-commit", "resolve-at-launch",
                "--client", "claude-code", "--cases", "installation", "--model", "m",
                "--progress-id", progress_id,
                "--progress", str(self.evidence / ("native-%s.partial.jsonl" % progress_id)),
                "--out", str(self.evidence / ("native-%s.json" % progress_id)),
                "--retry-source", retry_source, "--retry-case", retry_case,
                "--max-budget-usd", "0.20", "--spend-cap", "1.00"]
        with mock.patch.object(native_runner.os, "execv") as execv:
            code = native_runner.main(argv)
        return code, execv.called

    def test_a_retry_of_a_run_whose_progress_id_is_fresh_launches(self):
        self.assertEqual(self.launch("retry-1", "fresh", "installation"), (2, True))

    def test_a_fresh_run_and_an_ordinary_retry_launch(self):
        self.assertTrue(self.launch("first", "fresh", "fresh")[1])
        self.assertTrue(self.launch("retry-2", "first", "installation")[1])

    def test_a_retry_source_without_a_retry_case_is_refused(self):
        self.assertEqual(self.launch("retry-3", "first", "fresh"), (2, False))


if __name__ == "__main__":
    unittest.main()
