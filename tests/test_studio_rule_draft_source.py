# SPDX-License-Identifier: MIT
"""A draft made by the Rules page's "Try without it" records that page as its source, so its card
in Changes reads "From rules" rather than "From you" (#1358).

Run: python3 -m unittest discover -s tests -p test_studio_rule_draft_source.py
"""
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_harness import REPO  # noqa: E402
from harness_core.studio import drafts, server  # noqa: E402


class RuleDraftSource(unittest.TestCase):
    def test_the_rules_create_passes_its_page_as_the_draft_source(self):
        with mock.patch.object(server, "_run_draft_create", return_value="") as create:
            self.assertEqual(server._create_rule_draft(REPO, "without-x-1"), "")
        create.assert_called_once_with(REPO, "without-x-1", "rules")

    def test_the_source_is_one_a_draft_accepts(self):
        self.assertRegex(server.RULE_DRAFT_SOURCE, drafts.SOURCE)

    def test_the_cli_receives_the_source_flag(self):
        child = mock.Mock(pid=1, returncode=0)
        child.communicate.return_value = ('{"name": "without-x-1"}\n', "")
        with mock.patch.object(server.subprocess, "Popen", return_value=child) as popen:
            server._create_rule_draft(REPO, "without-x-1")
        command = popen.call_args[0][0]
        self.assertEqual(command[-2:], ["--source", "rules"], command)


if __name__ == "__main__":
    unittest.main()
