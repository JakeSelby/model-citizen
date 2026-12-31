# SPDX-License-Identifier: MIT
"""A file at its prior bytes in rollback and recovery: a mode-only apply has its prior mode put
back, and a mode the person set since is left alone or reported, never silently reset."""
from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "lib"))

from harness_core import reconcile  # noqa: E402
from harness_core.studio import apply as draft_apply  # noqa: E402
from harness_core.studio import rollback as draft_rollback  # noqa: E402

SETTLED = {"code": 0, "attention": [], "refused": False}


class Base(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.home = Path(os.path.realpath(temporary.name)) / "home"
        self.config = draft_apply.config_file(self.home)
        self.config.parent.mkdir(parents=True)
        self.config.write_bytes(b"{}\n")
        self.dest = draft_apply.destination(self.home)
        self.path = self.dest / "rules" / "tool.sh"
        self.path.parent.mkdir(parents=True)

    def operations(self):
        state = self.home / ".local" / "state" / "agent-harness"
        state.mkdir(parents=True, exist_ok=True)
        return draft_apply.Operations(
            lock=lambda holder: reconcile.lock(state, holder=holder),
            config_lock=lambda holder: reconcile.lock(self.config.parent, holder=holder),
            config_set=lambda key, value: None, config_unset=lambda key: None,
            sync=lambda dry: SETTLED, doctor=lambda: [], record=lambda row: None)

    def mode(self):
        return self.path.stat().st_mode & 0o777


class ModeOnlyRollbackTests(Base):
    def apply_executable_bit(self):
        """Apply a draft whose only change to rules/tool.sh is the executable bit."""
        self.path.write_bytes(b"run\n")
        self.path.chmod(0o644)
        operations = [{"path": "rules/tool.sh", "draft_path": "x", "action": "write", "content": b"run\n",
                       "prior": b"run\n", "prior_mode": 0o644, "executable": True}]
        planned = {"_dest": self.dest, "_operations": operations, "_config_commands": [],
                   "files": [], "config": []}
        state = {"name": "d", "draft_id": "i", "revision": "r", "base_revision": "b"}
        result = draft_apply._execute(self.home, state, planned, self.operations(), "citizen", [])
        self.assertEqual(result["status"], "applied", result["message"])
        self.assertEqual(self.mode(), 0o755)
        return result["apply_id"]

    def test_rolling_back_a_mode_only_apply_restores_the_bit(self):
        apply_id = self.apply_executable_bit()
        result = draft_rollback.rollback(apply_id, self.operations(), home=self.home)
        self.assertEqual(result["status"], "rolled-back", result["message"])
        self.assertEqual((self.path.read_bytes(), self.mode()), (b"run\n", 0o644))

    def test_a_mode_set_since_a_mode_only_apply_is_a_conflict(self):
        apply_id = self.apply_executable_bit()
        self.path.chmod(0o700)
        result = draft_rollback.rollback(apply_id, self.operations(), home=self.home)
        self.assertEqual((result["status"], result["error_code"]), ("refused", "rollback-conflict"))
        self.assertIn("its permissions changed since the apply", result["message"])
        self.assertEqual(self.mode(), 0o700)


class RecoveryAtPriorBytesTests(Base):
    def recover(self, live_mode, prior, applied, applied_mode):
        self.path.write_bytes(prior)
        self.path.chmod(live_mode)
        intent = {"apply_id": "e" * 32, "phase": "intent", "draft": "d", "revision": "r",
                  "destination": str(self.dest), "prior_config": None, "prior_mode": 0o600,
                  "attention": [], "config": [], "created": [],
                  "files": [{"path": "rules/tool.sh", "action": "write",
                             "prior": draft_apply._encoded(prior), "prior_mode": 0o644,
                             "applied_sha256": draft_apply._digest(applied), "applied_mode": applied_mode}]}
        self.written = self.path.stat().st_ino
        return draft_apply._recover(self.home, intent, self.operations(), [])

    def test_a_mode_set_on_a_file_the_apply_never_wrote_is_kept(self):
        result = self.recover(0o600, b"old\n", b"new\n", 0o644)
        self.assertEqual(result["status"], "recovered", result["message"])
        self.assertEqual((self.path.read_bytes(), self.mode()), (b"old\n", 0o600))
        self.assertEqual(self.path.stat().st_ino, self.written, "the file was rewritten")

    def test_a_mode_only_write_that_ran_has_its_prior_mode_restored(self):
        result = self.recover(0o755, b"run\n", b"run\n", 0o755)
        self.assertEqual(result["status"], "recovered", result["message"])
        self.assertEqual((self.path.read_bytes(), self.mode()), (b"run\n", 0o644))

    def test_a_mode_set_after_a_mode_only_write_is_kept(self):
        result = self.recover(0o700, b"run\n", b"run\n", 0o755)
        self.assertEqual(result["status"], "recovered", result["message"])
        self.assertEqual(self.mode(), 0o700)


if __name__ == "__main__":
    unittest.main()
