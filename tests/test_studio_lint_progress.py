# SPDX-License-Identifier: MIT
"""Lint progress keeps a finding whole when the output read splits its line."""
import sys
import unittest
from collections import OrderedDict
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "lib"))
from harness_core.studio import free_suites, runs, server  # noqa: E402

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


class Stored:
    """A run's stored output, read by the rules of `RunSupervisor.read_output`."""

    def __init__(self, stdout):
        self.streams = {"stdout": stdout.encode("utf-8"), "stderr": b""}
        self.terminal = False

    def read_output(self, _run_id, stream, cursor=0, limit=runs.MAX_OUTPUT_CHUNK):
        data = self.streams[stream]
        if not 1 <= limit <= runs.MAX_OUTPUT_CHUNK:
            raise runs.RunError("output limit must be between one and 65536 bytes")
        if cursor < len(data) and data[cursor] & 0xC0 == 0x80:
            raise runs.RunError("output cursor is not at a UTF-8 boundary")
        end = min(cursor + limit, len(data))
        while end < len(data) and data[end] & 0xC0 == 0x80:
            end += 1
        return read(data[cursor:end].decode("utf-8"), max(cursor, end),
                    self.terminal and end >= len(data))


class LintReaderTests(unittest.TestCase):
    """Two readers of one run share the saved carry, and neither loses a finding to the other."""

    def studio(self, text):
        return mock.Mock(run_progress=OrderedDict(), run_supervisor=Stored(text))

    def poll(self, studio, cursor, limit=64):
        stdout = studio.run_supervisor.read_output("run", "stdout", cursor, limit)
        stderr = studio.run_supervisor.read_output("run", "stderr", 0)
        texts = server._lint_lines(studio, "run", {"stdout_cursor": cursor, "stderr_cursor": 0},
                                   {"stdout": stdout, "stderr": stderr},
                                   studio.run_supervisor.terminal)
        if stdout["eof"] and stderr["eof"]:
            studio.run_progress.pop("run", None)  # as the progress route does
        payload = free_suites.progress_payload(RECORD, texts["stdout"], texts["stderr"])
        return stdout["next_cursor"], [(f["path"], f["message"]) for f in payload["lint_findings"]]

    def test_two_readers_at_different_cursors_each_see_the_split_finding(self):
        studio = self.studio("a.md:1: first\nb.md:2: second\n")
        ahead, _ = self.poll(studio, 0, limit=20)
        behind, _ = self.poll(studio, 0, limit=18)
        self.assertEqual(self.poll(studio, ahead)[1], [("b.md", "second")])
        self.assertEqual(self.poll(studio, behind)[1], [("b.md", "second")])

    def test_a_reader_still_behind_when_the_other_reached_the_end_keeps_its_finding(self):
        studio = self.studio("a.md:1: first\nb.md:2: second")
        behind, _ = self.poll(studio, 0, limit=20)
        studio.run_supervisor.terminal = True
        self.assertEqual(self.poll(studio, 0)[1], [("a.md", "first"), ("b.md", "second")])
        self.assertFalse(studio.run_progress)
        self.assertEqual(self.poll(studio, behind)[1], [("b.md", "second")])

    def test_the_line_is_read_back_from_a_window_that_opens_inside_a_code_point(self):
        for shift in range(4):
            with self.subTest(shift=shift):
                filler = "\U0001f600" * (server.LINT_CARRY_MAX // 4) + "x" * shift
                studio = self.studio(filler + "\nb.md:2: second\n")
                self.assertEqual(self.poll(studio, len((filler + "\nb.md:").encode("utf-8")))[1],
                                 [("b.md", "second")])

    def test_a_line_longer_than_the_carry_is_not_read_back(self):
        cursor = server.LINT_CARRY_MAX + 8
        self.assertEqual(server._lint_tail(Stored("x" * cursor), "run", "stdout", cursor), "")


if __name__ == "__main__":
    unittest.main()
