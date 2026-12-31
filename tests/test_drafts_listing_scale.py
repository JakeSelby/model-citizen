# SPDX-License-Identifier: MIT
"""Draft listing resolves the registered worktrees a few at a time, not one after another."""
import json
import subprocess
import sys
import tempfile
import threading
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
        for index in range(4):
            path = self.root / ("task-%d" % index)
            self.git(self.repo, "worktree", "add", "-q", "-b", "task-%d" % index, str(path))
            self.linked.append(path)

    def git(self, cwd, *args):
        return subprocess.run(["git", "-C", str(cwd), *args], check=True, capture_output=True, text=True)

    def add_state(self, worktree):
        state = drafts._admin_dir(worktree) / drafts.STATE_DIR
        state.mkdir(parents=True)
        (state / "state.json").write_text("{}\n", encoding="utf-8")

    def test_the_scan_finds_the_same_drafts_in_listing_order(self):
        self.add_state(self.linked[2])
        self.add_state(self.linked[0])
        self.assertEqual(list(drafts._draft_worktrees(self.repo)), [self.linked[0], self.linked[2]])

    def test_state_paths_come_back_in_the_order_given(self):
        worktrees = [self.repo] + self.linked
        self.assertEqual(list(drafts._state_paths(worktrees)),
                         [drafts._state_path(item) for item in worktrees])
        self.assertEqual(list(drafts._state_paths(list(reversed(worktrees)))),
                         [drafts._state_path(item) for item in reversed(worktrees)])

    def test_worktrees_are_resolved_at_the_same_time(self):
        """Every resolution waits until a second one has started, which one at a time never does."""
        worktrees = [self.repo] + self.linked
        overlap = threading.Barrier(2, timeout=30)
        real = drafts._state_path

        def waiting(worktree):
            try:
                overlap.wait()
            except threading.BrokenBarrierError:
                pass  # an odd one out once its partners have gone through
            return real(worktree)

        with mock.patch.object(drafts, "_state_path", waiting), mock.patch.object(drafts, "SCAN_WORKERS", 2):
            resolved = list(drafts._state_paths(worktrees[:4]))
        self.assertFalse(overlap.broken)
        self.assertEqual(resolved, [real(item) for item in worktrees[:4]])

    def test_the_scan_leaves_no_thread_behind(self):
        before = set(threading.enumerate())
        list(drafts._draft_worktrees(self.repo))
        self.assertEqual(set(threading.enumerate()) - before, set())

    def test_a_single_worktree_starts_no_thread(self):
        with mock.patch.object(drafts.concurrent.futures, "ThreadPoolExecutor",
                               side_effect=AssertionError("no pool for one worktree")):
            self.assertEqual(list(drafts._state_paths([self.repo])), [drafts._state_path(self.repo)])
            self.assertEqual(list(drafts._state_paths([])), [])

    def test_a_checkout_git_refuses_still_fails_the_scan(self):
        (self.linked[1] / ".git").write_text("gitdir: " + str(self.root / "missing") + "\n", encoding="utf-8")
        self.add_state(self.linked[3])
        with self.assertRaises(drafts.DraftError) as raised:
            list(drafts._draft_worktrees(self.repo))
        self.assertEqual(raised.exception.code, "git-failed")

    def test_a_draft_listed_before_a_broken_checkout_is_still_found(self):
        self.add_state(self.linked[0])
        state = drafts._admin_dir(self.linked[0]) / drafts.STATE_DIR / "state.json"
        state.write_text(json.dumps({"schema_version": drafts.SCHEMA_VERSION, "name": "good"}),
                         encoding="utf-8")
        (self.linked[1] / ".git").write_text("gitdir: " + str(self.root / "missing") + "\n", encoding="utf-8")
        self.assertEqual(drafts.find(self.repo, "good")[0], self.linked[0])
        with self.assertRaises(drafts.DraftError) as raised:
            drafts.find(self.repo, "absent")
        self.assertEqual(raised.exception.code, "git-failed")

    def test_the_first_failure_in_listing_order_is_the_one_raised(self):
        worktrees = [self.repo] + self.linked

        def failing(worktree):
            if worktree in (self.linked[1], self.linked[3]):
                raise drafts.DraftError("git-failed", worktree.name)
            return None

        with mock.patch.object(drafts, "_state_path", failing):
            with self.assertRaises(drafts.DraftError) as raised:
                list(drafts._state_paths(worktrees))
        self.assertEqual(str(raised.exception), self.linked[1].name)

    def test_the_scan_opens_no_file_itself(self):
        opened = []
        real_read = Path.read_text

        def recording(path, *args, **kwargs):
            opened.append(Path(path))
            return real_read(path, *args, **kwargs)

        with mock.patch.object(Path, "read_text", recording):
            list(drafts._draft_worktrees(self.repo))
        self.assertEqual(opened, [])


if __name__ == "__main__":
    unittest.main()
