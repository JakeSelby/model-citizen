# SPDX-License-Identifier: MIT
# test-lane: serial (headless Chrome)
"""A draft made, saved or discarded outside the Studio raises the topic the Changes inbox reads.

docs/studio.md promises pages refresh within two seconds of a change made from the CLI; a draft
is a linked git worktree with a state file in its admin directory, so the watcher records both.
"""
from __future__ import annotations

import os
import subprocess
import tempfile
import unittest
from pathlib import Path

import draft_support
import isolation
from test_studio_browser import GIT_EMAIL
from harness_core.studio.live_updates import DRAFT_TOPICS, LiveWatcher, WatchScanner


def _git(*args: str, cwd: Path) -> None:
    subprocess.run(["git", *args], cwd=str(cwd), check=True, capture_output=True, text=True,
                   env=isolation.quiet_git_maintenance(dict(os.environ)))


class DraftWatchTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(os.path.realpath(temporary.name))
        self.repo = self.root / "repo"
        self.repo.mkdir()
        _git("init", "-q", cwd=self.repo)
        (self.repo / "README.md").write_text("fixture\n", encoding="utf-8")
        _git("add", "README.md", cwd=self.repo)
        _git("-c", "user.name=Fixture", "-c", "user.email=" + GIT_EMAIL,
             "commit", "-q", "-m", "fixture", cwd=self.repo)
        home = self.root / "home"
        home.mkdir()
        state = self.root / "state"
        state.mkdir()
        self.environ = {"HOME": str(home), "HARNESS_HOME": str(home)}
        self.state = state

    def scanner(self, root: Path) -> WatchScanner:
        return WatchScanner(root, self.state, self.environ)

    def add_draft(self, label: str) -> Path:
        self.draft = draft_support.draft_name("live-updates-")
        worktree = self.root / ("draft-" + label)
        _git("worktree", "add", "-q", "-b", "draft/" + self.draft, str(worktree), cwd=self.repo)
        admin = Path(subprocess.run(["git", "rev-parse", "--absolute-git-dir"], cwd=str(worktree),
                                    check=True, capture_output=True, text=True).stdout.strip())
        state = admin / "agent-harness-draft" / "state.json"
        state.parent.mkdir()
        state.write_text('{"revision": "one"}\n', encoding="utf-8")
        return state

    def test_a_draft_added_saved_and_removed_raises_the_changes_topic(self):
        scanner = self.scanner(self.repo)
        empty = scanner.scan()
        state = self.add_draft("cli")
        added = scanner.scan()
        topics, _paths = LiveWatcher.changes(empty, added)
        self.assertIn("configure", topics)
        self.assertEqual(added[str(state)][1], DRAFT_TOPICS)

        state.write_text('{"revision": "two, a later checkpoint"}\n', encoding="utf-8")
        saved = scanner.scan()
        topics, paths = LiveWatcher.changes(added, saved)
        self.assertEqual((topics, paths), (["configure"], [str(state)]))

        _git("worktree", "remove", "--force", str(self.root / "draft-cli"), cwd=self.repo)
        removed = scanner.scan()
        topics, _paths = LiveWatcher.changes(saved, removed)
        self.assertIn("configure", topics)
        self.assertNotIn(str(state), removed)

    def test_a_scanner_started_in_a_linked_worktree_watches_the_shared_directory(self):
        state = self.add_draft("linked")
        linked = self.scanner(self.root / "draft-linked").scan()
        self.assertIn(str(state), linked)

    def test_a_plain_directory_records_no_drafts(self):
        plain = self.root / "plain"
        plain.mkdir()
        snapshot = self.scanner(plain).scan()
        self.assertFalse([path for path, (_print, topics) in snapshot.items()
                          if topics == DRAFT_TOPICS])


if __name__ == "__main__":
    unittest.main()
