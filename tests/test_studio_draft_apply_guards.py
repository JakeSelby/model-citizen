# SPDX-License-Identifier: MIT
"""Apply's guards on synthetic state: permission bits in the root plan, a recheck at the write
boundary, a config simulation that does not complete, and a recovery that keeps other edits."""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "lib"))

from harness_core import reconcile  # noqa: E402
from harness_core.studio import apply as draft_apply  # noqa: E402

SETTLED = {"code": 0, "attention": [], "refused": False}
RULE = draft_apply.OWN_ROOT + "/rules/tool.md"


def _git(repo, *args):
    return subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True,
                          text=True).stdout.strip()


class Base(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.base = Path(os.path.realpath(temporary.name))
        self.home = self.base / "home"
        self.config = draft_apply.config_file(self.home)
        self.config.parent.mkdir(parents=True)
        self.dest = draft_apply.destination(self.home)

    def operations(self):
        state = self.home / ".local" / "state" / "agent-harness"
        state.mkdir(parents=True, exist_ok=True)
        return draft_apply.Operations(
            lock=lambda holder: reconcile.lock(state, holder=holder),
            config_lock=lambda holder: reconcile.lock(self.config.parent, holder=holder),
            config_set=lambda key, value: None, config_unset=lambda key: None,
            sync=lambda dry: SETTLED, doctor=lambda: [], record=lambda row: None)


class RootPlanModeTests(Base):
    def repository(self, base_text, base_mode, draft_text, draft_mode):
        repo = self.base / "draft"
        (repo / draft_apply.OWN_ROOT / "rules").mkdir(parents=True)
        _git(repo, "init", "-q", "-b", "main")
        _git(repo, "config", "user.name", "Test")
        _git(repo, "config", "user.email", "test" + "@" + "example.invalid")
        path = repo / RULE
        path.write_text(base_text, encoding="utf-8")
        path.chmod(base_mode)
        _git(repo, "add", "-A")
        _git(repo, "commit", "-qm", "base")
        base = _git(repo, "rev-parse", "HEAD")
        path.write_text(draft_text, encoding="utf-8")
        path.chmod(draft_mode)
        _git(repo, "add", "-A")
        _git(repo, "commit", "-qm", "draft")
        return repo, {"base_revision": base, "revision": _git(repo, "rev-parse", "HEAD")}

    def live(self, text, mode):
        path = self.dest / "rules" / "tool.md"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        path.chmod(mode)

    def plan(self, repo, state):
        return draft_apply._root_plan(repo, state, [{"path": RULE, "status": "modified"}], self.dest)

    def test_a_mode_only_change_is_written_unless_live_already_matches(self):
        repo, state = self.repository("run\n", 0o644, "run\n", 0o755)
        self.live("run\n", 0o644)
        operations, refusals = self.plan(repo, state)
        self.assertEqual(refusals, [])
        self.assertEqual([(item["path"], item["executable"]) for item in operations],
                         [("rules/tool.md", True)])
        self.live("run\n", 0o755)
        self.assertEqual(self.plan(repo, state), ([], []))

    def test_a_permission_edit_since_the_base_is_refused_not_overwritten(self):
        repo, state = self.repository("old\n", 0o644, "new\n", 0o644)
        self.live("old\n", 0o755)
        operations, refusals = self.plan(repo, state)
        self.assertEqual(operations, [])
        self.assertEqual([item["code"] for item in refusals], ["root-diverged"])


class WriteBoundaryTests(Base):
    def test_a_hand_edit_after_planning_is_kept_and_only_what_apply_wrote_is_restored(self):
        (self.dest / "rules").mkdir(parents=True)
        self.config.write_bytes(b"{}\n")
        edited = self.dest / "rules" / "b.md"
        edited.write_bytes(b"old\n")
        edited.chmod(0o644)
        operations = [
            {"path": "rules/a.md", "draft_path": "x", "action": "write", "content": b"new a\n",
             "prior": None, "prior_mode": 0, "executable": False},
            {"path": "rules/b.md", "draft_path": "y", "action": "write", "content": b"new b\n",
             "prior": b"old\n", "prior_mode": 0o644, "executable": False},
        ]
        planned = {"_dest": self.dest, "_operations": operations, "_config_commands": [],
                   "files": [], "config": []}
        state = {"name": "d", "draft_id": "i", "revision": "r", "base_revision": "b"}
        real = draft_apply._journal

        def journal_then_edit(home, row):
            real(home, row)
            if row["phase"] == "intent":
                edited.write_bytes(b"mine\n")

        with mock.patch.object(draft_apply, "_journal", side_effect=journal_then_edit):
            result = draft_apply._execute(self.home, state, planned, self.operations(), "citizen", [])
        self.assertEqual((result["status"], result["error_code"], result["restored"]),
                         ("failed", "root-diverged", True))
        self.assertEqual(edited.read_bytes(), b"mine\n")
        self.assertFalse((self.dest / "rules" / "a.md").exists())


class SimulationTimeoutTests(Base):
    def test_a_config_command_that_times_out_is_a_refusal(self):
        timeout = subprocess.TimeoutExpired(["citizen"], 120)
        with mock.patch.object(draft_apply.subprocess, "run", side_effect=timeout):
            order, refusals = draft_apply._simulate(
                ROOT, ROOT, {"identity": {"name": "Old"}}, {"identity": {"name": "New"}},
                b'{"identity": {"name": "Old"}}\n', self.dest, [])
        self.assertEqual(order, [])
        self.assertEqual([item["code"] for item in refusals], ["config-refused"])
        self.assertIn("identity.name", refusals[0]["message"])


class RecoveryKeepsOtherEditsTests(Base):
    def test_an_empty_object_added_since_survives_recovery(self):
        prior = b'{"identity": {"name": "Old"}}\n'
        self.config.write_text(json.dumps({"identity": {"name": "New"}, "telemetry": {}}),
                               encoding="utf-8")
        intent = {"apply_id": "a" * 32, "phase": "intent", "draft": "d", "revision": "r",
                  "destination": str(self.dest), "prior_config": draft_apply._encoded(prior),
                  "prior_mode": 0o600, "attention": [], "files": [], "created": [],
                  "config": [{"key": "identity.name", "action": "set", "value": "New",
                              "applied": "New"}]}
        result = draft_apply._recover(self.home, intent, self.operations(), [])
        self.assertEqual(result["status"], "recovered", result["message"])
        self.assertEqual(json.loads(self.config.read_text(encoding="utf-8")),
                         {"identity": {"name": "Old"}, "telemetry": {}})

    def test_with_nothing_else_changed_the_prior_bytes_come_back_exactly(self):
        prior = b'{\n "identity": {"name": "Old"}, "rules": {}\n}\n'
        self.config.write_text(json.dumps({"identity": {"name": "New", "role": "x"},
                                           "rules": {}}), encoding="utf-8")
        intent = {"apply_id": "b" * 32, "phase": "intent", "draft": "d", "revision": "r",
                  "destination": str(self.dest), "prior_config": draft_apply._encoded(prior),
                  "prior_mode": 0o600, "attention": [], "files": [], "created": [],
                  "config": [{"key": "identity.name", "action": "set", "applied": "New"},
                             {"key": "identity.role", "action": "set", "applied": "x"}]}
        result = draft_apply._recover(self.home, intent, self.operations(), [])
        self.assertEqual(result["status"], "recovered", result["message"])
        self.assertEqual(self.config.read_bytes(), prior)


if __name__ == "__main__":
    unittest.main()
