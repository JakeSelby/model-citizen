# SPDX-License-Identifier: MIT
"""A draft save waits briefly for the draft's writer lock, and is still refused past the bound.

A status read that keeps meeting writers falls back to reading under the writer lock. A save that
arrived during that read was refused at once, which stopped guided setup at "Save and continue".
"""
import os
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "lib"))

from harness_core.studio import drafts  # noqa: E402

REFUSAL = ("this draft is being changed by an apply or another save right now; nothing was changed, "
           "try again in a moment")
PASSING_CHECK = [sys.executable, "-c", ""]


class SaveLockWait(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(os.path.realpath(temporary.name))
        self.repo = self.root / "project"
        self.repo.mkdir()
        for args in (("init", "-q", "-b", "main"), ("config", "user.name", "Test"),
                     ("config", "user.email", "test" + "@" + "example.invalid")):
            self.git(*args)
        (self.repo / "README.md").write_text("base\n", encoding="utf-8")
        self.git("add", ".")
        self.git("commit", "-qm", "initial")
        config = self.root / "config.json"
        config.write_text('{"identity": {"name": "A Name"}}\n', encoding="utf-8")
        self.draft = drafts.create(self.repo, "held", "installed", config, self.add_worktree,
                                   lambda *_args: None)

    def git(self, *args):
        return subprocess.run(["git", "-C", str(self.repo), *args], check=True,
                              capture_output=True, text=True)

    def add_worktree(self, _repo, name, branch, base):
        path = self.root / "worktrees" / name
        path.parent.mkdir(exist_ok=True)
        self.git("worktree", "add", "-q", "-b", branch, str(path), base)
        return path

    def hold_with_a_status_read(self, seconds):
        """Read the draft under its lock, as a status read does once its fast attempts run out."""
        holding = threading.Event()

        def operation(_worktree, _state, _config):
            holding.set()
            time.sleep(seconds)

        reader = threading.Thread(target=drafts.read_snapshot, args=(self.repo, "held", operation),
                                  kwargs={"fast_attempts": 0})
        reader.start()
        self.addCleanup(reader.join)
        self.assertTrue(holding.wait(30), "the status read never took the lock")

    def save(self):
        return drafts.checkpoint_config(self.repo, "held", self.draft["revision"], "save-1",
                                        {"identity": {"name": "Another Name"}},
                                        check_command=PASSING_CHECK)

    def saved_name(self):
        return drafts.read_config(self.repo, "held")["config"]["identity"]["name"]

    def test_a_save_during_a_status_read_succeeds(self):
        self.hold_with_a_status_read(0.5)
        self.save()
        self.assertEqual(self.saved_name(), "Another Name")

    def test_every_read_a_save_is_built_from_waits_too(self):
        def context():
            with drafts.locked_context(self.repo, "held"):
                pass

        for label, call in (
            ("read_config", lambda: drafts.read_config(self.repo, "held")),
            ("locked_context", context),
            ("replay_config_request", lambda: drafts.replay_config_request(self.repo, "held", "k", "r")),
            ("replay_config_checkpoint", lambda: drafts.replay_config_checkpoint(self.repo, "held", "k", {})),
            ("replay_request_response", lambda: drafts.replay_request_response(self.repo, "held", "k", "r")),
        ):
            with self.subTest(label):
                self.hold_with_a_status_read(0.3)
                call()

    def test_a_save_is_refused_unchanged_once_the_bound_passes(self):
        worktree, _state = drafts.find(self.repo, "held")
        with mock.patch.object(drafts, "SAVE_LOCK_WAIT", 0.4), drafts._held(worktree):
            started = time.monotonic()
            with self.assertRaises(drafts.DraftError) as refused:
                self.save()
            waited = time.monotonic() - started
        self.assertEqual((refused.exception.code, str(refused.exception)), ("busy", REFUSAL))
        self.assertGreaterEqual(waited, 0.4)
        # Git calls around the wait take a moment on a busy machine; a longer wait is a lost bound.
        self.assertLess(waited, 10)
        self.assertEqual(self.saved_name(), "A Name")


if __name__ == "__main__":
    unittest.main()
