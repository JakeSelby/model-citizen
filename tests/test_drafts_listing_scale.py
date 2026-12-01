# SPDX-License-Identifier: MIT
"""Draft listing must not run a git process for every worktree that is not a draft."""
import shutil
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

    def add_state(self, worktree):
        state = drafts._admin_dir(worktree) / drafts.STATE_DIR
        state.mkdir(parents=True)
        (state / "state.json").write_text("{}\n", encoding="utf-8")

    def scan(self):
        """The draft worktrees found, and the git commands the scan ran."""
        calls = []
        real = drafts._git

        def counted(repo, *args, **kwargs):
            calls.append(args)
            return real(repo, *args, **kwargs)

        with mock.patch.object(drafts, "_git", counted):
            found = list(drafts._draft_worktrees(self.repo))
        return found, calls

    def test_the_index_accounts_for_every_worktree_git_registers(self):
        index = drafts._state_index(self.repo)
        self.assertEqual(set(index), set([self.repo] + self.linked))
        self.assertEqual(set(index), set(drafts._registered_worktrees(self.repo)))
        self.assertEqual(set(index.values()), {False})

    def test_the_index_marks_the_worktree_whose_git_directory_holds_state(self):
        self.add_state(self.linked[2])
        index = drafts._state_index(self.repo)
        self.assertEqual([path for path, held in index.items() if held], [self.linked[2]])
        self.add_state(self.repo)
        self.assertIs(drafts._state_index(self.repo)[self.repo], True)

    def test_the_index_is_the_same_read_from_a_linked_worktree(self):
        self.add_state(self.linked[0])
        self.assertEqual(drafts._state_index(self.linked[1]), drafts._state_index(self.repo))

    def test_worktrees_with_no_draft_state_cost_no_git_process_each(self):
        found, calls = self.scan()
        self.assertEqual(found, [])
        self.assertEqual([args for args in calls if args[:2] == ("rev-parse", "--git-dir")], [])
        self.assertEqual(len(calls), 2)  # the worktree listing and the common directory

    def test_a_worktree_holding_draft_state_is_still_found_and_resolved_through_git(self):
        self.add_state(self.linked[1])
        found, calls = self.scan()
        self.assertEqual(found, [self.linked[1]])
        self.assertEqual(len([args for args in calls if args[:2] == ("rev-parse", "--git-dir")]), 1)

    def test_a_worktree_the_git_directory_does_not_account_for_is_resolved_through_git(self):
        stray = self.root / "stray"
        stray.mkdir()
        (stray / ".git").write_text("gitdir: /nonexistent\n", encoding="utf-8")
        real = drafts._registered_worktrees
        with mock.patch.object(drafts, "_registered_worktrees", lambda repo: list(real(repo)) + [stray]):
            with self.assertRaises(drafts.DraftError) as raised:
                list(drafts._draft_worktrees(self.repo))
        self.assertEqual(raised.exception.code, "git-failed")

    def test_a_registered_worktree_whose_own_entry_points_elsewhere_is_resolved_through_git(self):
        (self.linked[0] / ".git").write_text("gitdir: " + str(self.root / "missing") + "\n", encoding="utf-8")
        self.assertEqual(set(drafts._state_index(self.repo)), {self.repo, self.linked[1], self.linked[2]})
        with self.assertRaises(drafts.DraftError) as raised:
            list(drafts._draft_worktrees(self.repo))
        self.assertEqual(raised.exception.code, "git-failed")

    def test_a_worktree_removed_from_disk_costs_no_git_process(self):
        shutil.rmtree(str(self.linked[0]))
        found, calls = self.scan()
        self.assertEqual(found, [])
        self.assertEqual(len(calls), 2)

    def test_the_scan_opens_nothing_inside_the_worktrees_themselves(self):
        opened = []
        real_read = Path.read_text

        def recording(path, *args, **kwargs):
            opened.append(Path(path))
            return real_read(path, *args, **kwargs)

        with mock.patch.object(Path, "read_text", recording):
            list(drafts._draft_worktrees(self.repo))
        common = (self.repo / ".git").resolve()
        self.assertTrue(opened)
        self.assertEqual([path for path in opened if common not in path.resolve().parents], [])

    def test_a_missing_or_malformed_registration_is_left_out_of_the_index(self):
        common = (self.repo / ".git").resolve()
        entries = sorted((common / "worktrees").iterdir())
        (entries[0] / "gitdir").write_text("\n", encoding="utf-8")
        (entries[1] / "gitdir").write_text(str(self.root / "elsewhere") + "\n", encoding="utf-8")
        index = drafts._state_index(self.repo)
        self.assertEqual(set(index), {self.repo, self.linked[2]})


if __name__ == "__main__":
    unittest.main()
