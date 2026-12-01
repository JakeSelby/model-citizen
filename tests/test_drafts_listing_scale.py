# SPDX-License-Identifier: MIT
"""Draft listing must not run a git process for every worktree that is not a draft."""
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "lib"))
from harness_core.studio import drafts  # noqa: E402


class DraftListingScaleTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name).resolve()
        self.repo = self.root / "project"
        self.repo.mkdir()
        self.git(self.repo, "init", "-q", "-b", "main")
        self.git(self.repo, "config", "user.name", "Test")
        self.git(self.repo, "config", "user.email", "test" + "@" + "example.invalid")
        (self.repo / "README.md").write_text("base\n", encoding="utf-8")
        self.git(self.repo, "add", ".")
        self.git(self.repo, "commit", "-qm", "initial")
        self.linked = []
        for index in range(3):
            path = self.root / ("task-%d" % index)
            self.git(self.repo, "worktree", "add", "-q", "-b", "task-%d" % index, str(path))
            self.linked.append(path)

    def git(self, cwd, *args):
        return subprocess.run(["git", "-C", str(cwd), *args], check=True, capture_output=True, text=True)

    def scan(self):
        """The draft worktrees found, and the git commands the scan ran."""
        calls = []
        real = drafts._git

        def counted(repo, *args, **kwargs):
            calls.append(args)
            return real(repo, *args, **kwargs)

        with mock.patch.object(drafts, "_git", counted), mock.patch.dict("os.environ"):
            os.environ.pop("GIT_DIR", None)
            found = list(drafts._draft_worktrees(self.repo))
        return found, calls

    def test_the_git_directory_read_from_the_entry_is_the_one_git_reports(self):
        for worktree in [self.repo] + self.linked:
            with self.subTest(worktree=worktree.name):
                self.assertEqual(drafts._marker_admin_dir(worktree), drafts._admin_dir(worktree))

    def test_worktrees_with_no_draft_state_cost_no_git_process_each(self):
        found, calls = self.scan()
        self.assertEqual(found, [])
        self.assertEqual([args for args in calls if args[:1] == ("rev-parse",)], [])

    def test_a_worktree_holding_draft_state_is_still_found_and_resolved_through_git(self):
        state = drafts._admin_dir(self.linked[1]) / drafts.STATE_DIR
        state.mkdir(parents=True)
        (state / "state.json").write_text("{}\n", encoding="utf-8")
        found, calls = self.scan()
        self.assertEqual(found, [self.linked[1]])
        self.assertEqual(len([args for args in calls if args[:1] == ("rev-parse",)]), 1)

    def test_an_unreadable_entry_falls_back_to_git(self):
        self.assertIsNone(drafts._marker_admin_dir(self.root / "absent"))
        marker = self.linked[0] / ".git"
        original = marker.read_text(encoding="utf-8")
        marker.write_text("not a pointer\n", encoding="utf-8")
        self.addCleanup(marker.write_text, original, "utf-8")
        self.assertIsNone(drafts._marker_admin_dir(self.linked[0]))

    def test_an_environment_override_falls_back_to_git(self):
        with mock.patch.dict("os.environ", {"GIT_DIR": str(self.repo / ".git")}):
            self.assertIsNone(drafts._marker_admin_dir(self.linked[0]))


if __name__ == "__main__":
    unittest.main()
