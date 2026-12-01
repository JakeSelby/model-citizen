# SPDX-License-Identifier: MIT
"""Lint progress keeps a finding whole when the output read splits its line."""
import sys
import unittest
from collections import OrderedDict
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "lib"))
from harness_core.studio import free_suites, server  # noqa: E402

RECORD = {"suite_id": "lint", "status": "running", "case_identities": ["lint"]}


def read(chunk, cursor, eof=False):
    return {"chunk": chunk, "next_cursor": cursor, "eof": eof}


class LintCarryTests(unittest.TestCase):
    def setUp(self):
        self.studio = mock.Mock(run_progress=OrderedDict())

    def findings(self, stdout_cursor, stderr_cursor, stdout, stderr, terminal=False):
        texts = server._lint_lines(
            self.studio, "run", {"stdout_cursor": stdout_cursor, "stderr_cursor": stderr_cursor},
            {"stdout": stdout, "stderr": stderr}, terminal)
        payload = free_suites.progress_payload(RECORD, texts["stdout"], texts["stderr"])
        return [(f["path"], f["line"], f["message"]) for f in payload["lint_findings"]]

    def test_a_finding_split_between_reads_is_reported_once_and_whole(self):
        first = "rules/a.md:3: too long\nrules/b.md:7: missing"
        self.assertEqual(self.findings(0, 0, read(first, len(first)), read("", 0)),
                         [("rules/a.md", 3, "too long")])
        rest = " pointer\n"
        self.assertEqual(self.findings(len(first), 0, read(rest, len(first) + len(rest)),
                                       read("", 0)),
                         [("rules/b.md", 7, "missing pointer")])

    def test_the_last_line_is_flushed_at_eof(self):
        self.assertEqual(self.findings(0, 0, read("x.md", 4), read("", 0)), [])
        self.assertEqual(self.findings(4, 0, read(":2: no newline", 18, eof=True),
                                       read("", 0, eof=True), terminal=True),
                         [("x.md", 2, "no newline")])

    def test_a_fragment_is_never_joined_to_the_other_stream(self):
        self.assertEqual(self.findings(0, 0, read("a.md", 4), read(":9: stray\n", 10)), [])
        self.assertEqual(self.findings(4, 10, read(":1: kept\n", 13), read("", 10)),
                         [("a.md", 1, "kept")])

    def test_a_read_from_another_cursor_starts_without_a_carry(self):
        self.findings(0, 0, read("a.md", 4), read("", 0))
        self.assertEqual(self.findings(0, 0, read("b.md:5: whole\n", 14), read("", 0)),
                         [("b.md", 5, "whole")])


if __name__ == "__main__":
    unittest.main()
