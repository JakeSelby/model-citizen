# SPDX-License-Identifier: MIT
"""Planning a registered checkout root out to the apply destination: the holds-files guard when
the draft itself edits `primitive_roots`, matching by real path, and an unlistable folder."""
from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "lib"))

from harness_core.studio import apply as draft_apply  # noqa: E402

OWN = draft_apply.OWN_ROOT


class RegisteredRootPlanningTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        base = Path(os.path.realpath(temporary.name))
        self.repo, self.worktree = base / "checkout", base / "draft"
        self.dest = base / "home" / ".config" / "agent-harness" / OWN
        for folder in (self.repo, self.worktree, self.dest):
            folder.mkdir(parents=True)
        self.base = base
        self.own = str(self.repo / OWN)

    def _changes(self, base, draft, live, writes_root=True):
        return draft_apply._config_changes(self.repo, self.worktree, base, draft, live, self.dest, writes_root)

    def _hold_a_file(self):
        (self.repo / OWN).mkdir()
        (self.repo / OWN / "notes.md").write_text("kept\n", encoding="utf-8")

    def test_a_draft_that_edits_primitive_roots_cannot_drop_a_checkout_root_holding_files(self):
        self._hold_a_file()
        base = {"primitive_roots": [self.own, "/x"]}
        changes, refusals = self._changes(base, {"primitive_roots": [self.own]}, dict(base))
        self.assertEqual([item["code"] for item in refusals], ["root-in-checkout"])
        self.assertIn("move its files to the destination", refusals[0]["message"])
        self.assertEqual([row["key"] for row in changes], ["primitive_roots"])

    def test_a_draft_that_edits_primitive_roots_moves_an_empty_checkout_root(self):
        (self.repo / OWN).mkdir()
        base = {"primitive_roots": [self.own, "/x"]}
        changes, refusals = self._changes(base, {"primitive_roots": [self.own]}, dict(base))
        self.assertEqual(refusals, [])
        self.assertEqual([(row["action"], row["after"]) for row in changes], [("set", [str(self.dest)])])

    def test_a_symlinked_spelling_of_the_checkout_root_is_recognised(self):
        link = self.base / "link"
        link.symlink_to(self.repo, target_is_directory=True)
        roots = {"primitive_roots": [self.own]}
        changes, refusals = self._changes(roots, dict(roots), {"primitive_roots": [str(link / OWN)]})
        self.assertEqual(refusals, [])
        self.assertEqual([(row["key"], row["after"]) for row in changes], [("primitive_roots", [str(self.dest)])])
        self._hold_a_file()
        _changes, refusals = self._changes(roots, dict(roots), {"primitive_roots": [str(link / OWN)]})
        self.assertEqual([item["code"] for item in refusals], ["root-in-checkout"])

    def test_a_destination_registered_through_a_symlink_is_not_registered_twice(self):
        link = self.base / "dest-link"
        link.symlink_to(self.dest, target_is_directory=True)
        self.assertEqual(draft_apply._root_target(self.repo, self.worktree, [str(link), self.own], self.dest),
                         [str(link)])
        roots = {"primitive_roots": [self.own]}
        changes, refusals = self._changes(roots, dict(roots), {"primitive_roots": [str(link), self.own]})
        self.assertEqual((changes, refusals), ([], []))

    def test_a_checkout_root_that_cannot_be_listed_is_refused_with_the_reason(self):
        (self.repo / OWN).mkdir()
        roots = {"primitive_roots": [self.own]}
        denied = PermissionError(13, "Permission denied")
        for draft in (dict(roots), {"primitive_roots": [self.own, "/x"]}):
            with self.subTest(draft=draft), mock.patch.object(draft_apply.os, "listdir", side_effect=denied):
                _changes, refusals = self._changes(roots, draft, dict(roots))
                self.assertEqual([item["code"] for item in refusals], ["root-in-checkout"])
                self.assertIn("could not be listed (Permission denied)", refusals[0]["message"])

    def test_simulation_finds_a_planned_variant_when_the_destination_is_already_registered(self):
        text = (ROOT / "primitives" / "stances" / "voice" / "concise.md").read_bytes()
        operations = [{"path": "stances/voice/brisk.md", "draft_path": OWN + "/stances/voice/brisk.md",
                       "action": "write", "content": text, "prior": None, "prior_mode": 0,
                       "executable": False}]
        config = json.loads((ROOT / "config.example.json").read_text(encoding="utf-8"))
        base = dict(config, primitive_roots=[str(ROOT / OWN)])
        draft = dict(base, stances=dict(base["stances"], voice="brisk"))
        live = dict(base, primitive_roots=[str(ROOT / OWN), str(self.dest)])
        order, refusals = draft_apply._simulate(ROOT, self.worktree, base, draft,
                                                json.dumps(live).encode("utf-8"), self.dest, operations)
        self.assertEqual((order, refusals), (["stances.voice"], []))
        self.assertEqual(list(self.dest.iterdir()), [])


if __name__ == "__main__":
    unittest.main()
