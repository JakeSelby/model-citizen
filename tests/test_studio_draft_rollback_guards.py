# SPDX-License-Identifier: MIT
"""Rollback's guards on journal rows written directly: a recheck right before each file write, a
root dependency only when the rollback would un-register the root, and a restore that keeps an
unrelated edit, and the applied mode each file row records and checks."""
from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest
import uuid
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "lib"))

from harness_core import reconcile  # noqa: E402
from harness_core.studio import apply as draft_apply  # noqa: E402
from harness_core.studio import rollback as draft_rollback  # noqa: E402

SETTLED = {"code": 0, "attention": [], "refused": False}


class RollbackGuardTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.home = Path(os.path.realpath(temporary.name))
        self.config = draft_apply.config_file(self.home)
        self.config.parent.mkdir(parents=True)
        self.root = self.home / "root"

    def row(self, apply_id, phase, **extra):
        draft_apply._journal(self.home, dict(apply_id=apply_id, phase=phase, draft="d", ts="t", **extra))

    def operations(self):
        state = self.home / ".local" / "state" / "agent-harness"
        state.mkdir(parents=True, exist_ok=True)
        return draft_apply.Operations(
            lock=lambda holder: reconcile.lock(state, holder=holder),
            config_lock=lambda holder: reconcile.lock(self.config.parent, holder=holder),
            config_set=lambda key, value: None, config_unset=lambda key: None,
            sync=lambda dry: SETTLED, doctor=lambda: [], record=lambda row: None)

    def code(self, apply_id):
        refusals = draft_rollback.preview(apply_id, self.home)["refusals"]
        return refusals[0]["code"] if refusals else ""

    def test_an_edit_saved_between_two_file_writes_is_kept(self):
        self.config.write_bytes(b'{"mode": "b"}\n')
        (self.root / "rules").mkdir(parents=True)
        first, second = self.root / "rules" / "a.md", self.root / "rules" / "b.md"
        for path in (first, second):
            path.write_bytes(b"applied\n")
            path.chmod(0o644)
        identity = uuid.uuid4().hex
        self.row(identity, "intent", prior_config=draft_apply._encoded(b'{"mode": "a"}\n'),
                 config=[{"key": "mode", "action": "set", "applied": "b"}],
                 files=[{"path": "rules/%s.md" % name, "action": "write", "prior": None,
                         "prior_mode": 0, "applied_sha256": draft_apply._digest(b"applied\n")}
                        for name in ("a", "b")],
                 destination=str(self.root))
        self.row(identity, "completed")
        real = draft_apply._restore_root

        def restore_then_edit(dest, operations, created):
            real(dest, operations, created)
            if operations and operations[0]["path"] == "rules/a.md":
                second.write_bytes(b"mine\n")

        with mock.patch.object(draft_apply, "_restore_root", side_effect=restore_then_edit):
            result = draft_rollback.rollback(identity, self.operations(), home=self.home)
        self.assertEqual((result["status"], result["error_code"], result["restored"]),
                         ("failed", "rollback-conflict", True), result["message"])
        self.assertEqual(second.read_bytes(), b"mine\n")
        self.assertEqual(first.read_bytes(), b"applied\n")
        self.assertEqual(self.config.read_bytes(), b'{"mode": "b"}\n')

    def test_a_later_file_does_not_block_a_rollback_that_keeps_the_root_registered(self):
        prior = {"primitive_roots": [str(self.root)]}
        applied = [str(self.root), "/elsewhere"]
        self.config.write_text(json.dumps({"primitive_roots": applied}), encoding="utf-8")
        first, later = uuid.uuid4().hex, uuid.uuid4().hex
        self.row(first, "intent", prior_config=draft_apply._encoded(json.dumps(prior).encode()),
                 config=[{"key": "primitive_roots", "action": "set", "applied": applied}],
                 files=[], destination=str(self.root))
        self.row(first, "completed")
        self.row(later, "intent", prior_config=draft_apply._encoded(b"{}"), config=[],
                 files=[{"path": "rules/other.md", "action": "write", "prior": None,
                         "applied_sha256": "0" * 64}], destination=str(self.root))
        self.row(later, "completed")
        self.assertEqual(self.code(first), "")
        # Un-registering the root still waits for the later file.
        self.config.write_text(json.dumps({"primitive_roots": [str(self.root)]}), encoding="utf-8")
        removing = uuid.uuid4().hex
        self.row(removing, "intent", prior_config=draft_apply._encoded(b"{}"),
                 config=[{"key": "primitive_roots", "action": "set", "applied": [str(self.root)]}],
                 files=[], destination=str(self.root))
        self.row(removing, "completed")
        again = uuid.uuid4().hex
        self.row(again, "intent", prior_config=draft_apply._encoded(b"{}"), config=[],
                 files=[{"path": "rules/third.md", "action": "write", "prior": None,
                         "applied_sha256": "0" * 64}], destination=str(self.root))
        self.row(again, "completed")
        self.assertEqual(self.code(removing), "later-apply")

    def test_an_empty_object_added_since_the_apply_survives_the_rollback(self):
        self.config.write_bytes(b'{"mode": "b", "telemetry": {}}\n')
        identity = uuid.uuid4().hex
        self.row(identity, "intent", prior_config=draft_apply._encoded(b'{"mode": "a"}\n'),
                 config=[{"key": "mode", "action": "set", "applied": "b"}], files=[],
                 destination=str(self.root))
        self.row(identity, "completed")
        result = draft_rollback.rollback(identity, self.operations(), home=self.home)
        self.assertEqual(result["status"], "rolled-back", result["message"])
        self.assertEqual(json.loads(self.config.read_text(encoding="utf-8")),
                         {"mode": "a", "telemetry": {}})


    def applied(self, mode, **row):
        """A completed apply that wrote rules/a.md over `old`, its file now at `mode`."""
        self.config.write_bytes(b"{}\n")
        path = self.root / "rules" / "a.md"
        path.parent.mkdir(parents=True)
        path.write_bytes(b"applied\n")
        path.chmod(mode)
        identity = uuid.uuid4().hex
        item = {"path": "rules/a.md", "action": "write", "prior": draft_apply._encoded(b"old\n"),
                "prior_mode": 0o600, "applied_sha256": draft_apply._digest(b"applied\n")}
        item.update(row)
        self.row(identity, "intent", prior_config=draft_apply._encoded(b"{}\n"), config=[],
                 files=[item], destination=str(self.root))
        self.row(identity, "completed")
        return identity, path

    def test_a_chmod_after_the_apply_conflicts_in_rollback(self):
        identity, path = self.applied(0o755, applied_mode=0o644)
        result = draft_rollback.rollback(identity, self.operations(), home=self.home)
        self.assertEqual((result["status"], result["error_code"]), ("refused", "rollback-conflict"))
        self.assertIn("its permissions changed since the apply", result["message"])
        self.assertEqual((path.read_bytes(), path.stat().st_mode & 0o777), (b"applied\n", 0o755))

    def test_a_row_without_the_mode_rolls_back_as_before(self):
        identity, path = self.applied(0o755)
        result = draft_rollback.rollback(identity, self.operations(), home=self.home)
        self.assertEqual(result["status"], "rolled-back", result["message"])
        self.assertEqual((path.read_bytes(), path.stat().st_mode & 0o777), (b"old\n", 0o600))

    def test_the_rollback_intent_carries_the_mode_it_writes(self):
        identity, path = self.applied(0o644, applied_mode=0o644)
        result = draft_rollback.rollback(identity, self.operations(), home=self.home)
        self.assertEqual(result["status"], "rolled-back", result["message"])
        rows = [json.loads(line) for line in
                draft_apply.journal_path(self.home).read_text(encoding="utf-8").splitlines()]
        intent = [row for row in rows if row.get("kind") == "rollback" and row["phase"] == "intent"][0]
        self.assertEqual([(row["path"], row["applied_mode"]) for row in intent["files"]],
                         [("rules/a.md", 0o600)])
        self.assertEqual(path.stat().st_mode & 0o777, 0o600)

    def test_a_chmod_after_a_rollback_conflicts_in_its_recovery(self):
        identity, path = self.applied(0o644, applied_mode=0o644)
        real = draft_apply._journal
        # Left open as a kill would: only the intent row reaches the journal.
        with mock.patch.object(draft_apply, "_journal", side_effect=lambda home, row:
                               real(home, row) if row["phase"] == "intent" else None):
            draft_rollback.rollback(identity, self.operations(), home=self.home)
        path.chmod(0o640)
        result = draft_apply.recover(self.operations(), home=self.home)
        self.assertEqual((result["status"], result["error_code"]),
                         ("refused", "interrupted-apply-conflict"), result["message"])
        self.assertIn("its permissions changed since the apply", result["message"])
        self.assertEqual(path.stat().st_mode & 0o777, 0o640)

if __name__ == "__main__":
    unittest.main()
