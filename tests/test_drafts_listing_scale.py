# SPDX-License-Identifier: MIT
"""Draft listing scans the git common directory, not every registered worktree."""
import json
import os
import shutil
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

_AUDITED = []
_RECORDING = threading.local()


def _audit(event, args):
    if getattr(_RECORDING, "on", False) and event in ("open", "os.listdir", "os.scandir") and args:
        path = args[0]
        if isinstance(path, bytes):
            path = os.fsdecode(path)
        elif hasattr(path, "__fspath__"):
            path = os.fspath(path)
        if isinstance(path, str):
            _AUDITED.append((event, path))


sys.addaudithook(_audit)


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
        self.common = self.repo / ".git"
        self.linked = [self.add_worktree(index) for index in range(4)]

    def git(self, cwd, *args):
        return subprocess.run(["git", "-C", str(cwd), *args], check=True,
                               capture_output=True, text=True)

    def add_worktree(self, index):
        path = self.root / ("task-%d" % index)
        self.git(self.repo, "worktree", "add", "-q", "-b", "task-%d" % index, str(path))
        return path

    def add_state(self, worktree, name):
        admin = Path(self.git(worktree, "rev-parse", "--absolute-git-dir").stdout.strip())
        head = self.git(worktree, "rev-parse", "HEAD").stdout.strip()
        (admin / drafts.STATE_DIR).mkdir()
        (admin / drafts.STATE_DIR / "state.json").write_text(json.dumps({
            "schema_version": drafts.SCHEMA_VERSION, "name": name, "draft_id": name + "-id",
            "branch": "task", "base_ref": "installed", "base_revision": head, "revision": head,
            "created_at": "2026-12-01T00:00:00+00:00",
        }), encoding="utf-8")

    def break_checkout(self, worktree):
        (worktree / ".git").write_text("gitdir: " + str(self.root / "missing") + "\n",
                                       encoding="utf-8")

    def git_calls(self):
        calls = []
        real = drafts._git

        def counting(repo, *args, **kwargs):
            calls.append(args)
            return real(repo, *args, **kwargs)
        return calls, mock.patch.object(drafts, "_git", counting)

    def test_the_scan_finds_the_same_drafts_in_listing_order(self):
        self.add_state(self.linked[2], "second")
        self.add_state(self.linked[0], "first")
        self.add_state(self.repo, "main")
        found = [worktree for worktree, _admin in drafts._draft_checkouts(self.repo)]
        self.assertEqual(found, [self.repo, self.linked[0], self.linked[2]])
        listed = drafts.list_drafts(self.repo)
        self.assertEqual([(item["name"], item["path"]) for item in listed],
                         [("first", str(self.linked[0])), ("main", str(self.repo)),
                          ("second", str(self.linked[2]))])
        self.assertEqual(drafts.find(self.repo, "second-id")[0], self.linked[2])

    def test_git_processes_do_not_grow_with_worktrees_that_hold_no_draft(self):
        self.add_state(self.linked[1], "only")
        calls, counting = self.git_calls()
        with counting:
            drafts.list_drafts(self.repo)
        few = len(calls)
        for index in range(4, 40):
            self.add_worktree(index)
        calls, counting = self.git_calls()
        with counting:
            listed = drafts.list_drafts(self.repo)
        self.assertEqual([item["name"] for item in listed], ["only"])
        self.assertEqual(len(calls), few)
        self.assertEqual(few, 5)

    def test_a_draft_whose_checkout_git_refuses_fails_the_listing(self):
        self.add_state(self.linked[0], "broken")
        self.break_checkout(self.linked[0])
        with self.assertRaises(drafts.DraftError) as raised:
            drafts.list_drafts(self.repo)
        self.assertEqual(raised.exception.code, "git-failed")

    def test_a_broken_checkout_that_holds_no_draft_does_not_fail_the_listing(self):
        self.add_state(self.linked[0], "kept")
        self.break_checkout(self.linked[1])
        self.assertEqual([item["name"] for item in drafts.list_drafts(self.repo)], ["kept"])
        self.assertEqual(drafts.find(self.repo, "kept")[0], self.linked[0])

    def test_a_removed_draft_checkout_is_skipped_as_prunable(self):
        self.add_state(self.linked[0], "gone")
        self.add_state(self.linked[3], "kept")
        shutil.rmtree(str(self.linked[0]))
        self.assertEqual([item["name"] for item in drafts.list_drafts(self.repo)], ["kept"])

    def test_a_locked_draft_whose_checkout_is_missing_is_skipped_by_find_and_list(self):
        self.add_state(self.linked[0], "locked")
        self.add_state(self.linked[3], "kept")
        self.git(self.repo, "worktree", "lock", str(self.linked[0]))
        shutil.rmtree(str(self.linked[0]))
        self.assertEqual([item["name"] for item in drafts.list_drafts(self.repo)], ["kept"])
        with self.assertRaises(drafts.DraftError) as raised:
            drafts.find(self.repo, "locked")
        self.assertEqual(raised.exception.code, "not-found")
        self.assertEqual(drafts.find(self.repo, "kept")[0], self.linked[3])

    def test_the_scan_opens_nothing_outside_the_git_common_directory(self):
        self.add_state(self.linked[0], "first")
        self.add_state(self.repo, "main")
        del _AUDITED[:]
        _RECORDING.on = True
        try:
            drafts.list_drafts(self.repo)
            drafts.find(self.repo, "first")
        finally:
            _RECORDING.on = False
        touched = [os.path.realpath(path) for _event, path in _AUDITED]
        common = str(self.common.resolve())
        inside_fixture = [path for path in touched
                          if path == str(self.root) or path.startswith(str(self.root) + os.sep)]
        self.assertTrue(any(path.startswith(common + os.sep) for path in inside_fixture))
        self.assertEqual([path for path in inside_fixture
                          if not (path == common or path.startswith(common + os.sep))], [])

    def test_no_thread_is_started(self):
        self.add_state(self.linked[0], "first")
        with mock.patch.object(threading.Thread, "start",
                               side_effect=AssertionError("the scan started a thread")):
            self.assertEqual([item["name"] for item in drafts.list_drafts(self.repo)], ["first"])


if __name__ == "__main__":
    unittest.main()
