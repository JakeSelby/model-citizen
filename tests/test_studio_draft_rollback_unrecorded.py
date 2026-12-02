# SPDX-License-Identifier: MIT
"""A rollback whose writes landed but whose `completed` row could not be journalled reports
`unrecorded`, and `citizen draft recover --complete` records it as `rolled-back`.

Run: PYTHONPATH=tests python3 -m unittest tests/test_studio_draft_rollback_unrecorded.py"""
from __future__ import annotations

import json
import unittest

import test_studio_draft_rollback as base
from test_studio_draft_apply_unrecorded import _failing_outcomes

from harness_core.studio import apply as draft_apply
from harness_core.studio import rollback as draft_rollback

_HELPERS = base.RollbackTests.__dict__


class UnrecordedRollbackTests(unittest.TestCase):
    setUp = _HELPERS["setUp"]
    home = _HELPERS["home"]
    draft = _HELPERS["draft"]
    add_rule = _HELPERS["add_rule"]
    apply = _HELPERS["apply"]
    operations = _HELPERS["operations"]
    journal = _HELPERS["journal"]

    def test_an_unrecordable_rollback_is_reported_then_completed_as_rolled_back(self):
        with self.home() as home:
            name, revision = self.draft(home, "rollback-unrecorded")
            apply_id = self.apply(home, name, self.add_rule(name, revision))
            recorded = []
            with _failing_outcomes():
                result = draft_rollback.rollback(apply_id, self.operations(
                    home, lambda dry: base.SETTLED, record=recorded.append), home=home.path)
            self.assertEqual((result["status"], result["applied"], result["error_code"]),
                             ("unrecorded", False, "journal-unavailable"), result)
            self.assertIn("(disk full)", result["message"])
            self.assertIs(result["review"]["nothing_changed"], False, result["review"])
            self.assertIn("citizen draft recover --complete", result["message"])
            self.assertFalse(home.dest.joinpath("rules", "greeting.md").exists())
            self.assertEqual([row["detail"]["outcome"] for row in recorded], ["unrecorded"])
            open_intents = draft_apply.unfinished_applies(home.path)
            self.assertEqual([(row["apply_id"], row.get("kind")) for row in open_intents],
                             [(result["apply_id"], "rollback")])
            rolled_back = home.config.read_bytes()

            # Bound to a different intent: refused, nothing written.
            rows = len(self.journal(home))
            refused = draft_apply.recover(self.operations(home, lambda dry: base.SETTLED),
                                          complete=True, home=home.path,
                                          expected_apply_id=apply_id)
            self.assertEqual(refused["error_code"], "recovery-changed", refused)
            self.assertEqual(len(self.journal(home)), rows)

            recorded = []
            completed = draft_apply.recover(
                self.operations(home, lambda dry: base.SETTLED, record=recorded.append),
                complete=True, home=home.path, expected_apply_id=result["apply_id"],
                expected_revision=open_intents[-1]["revision"])
            self.assertEqual((completed["status"], completed["applied"], completed["error_code"]),
                             ("rolled-back", False, ""), completed["message"])
            last = self.journal(home)[-1]
            self.assertEqual((last["phase"], last["apply_id"], last["kind"], last["reverses"]),
                             ("completed", result["apply_id"], "rollback", apply_id))
            self.assertEqual(draft_apply.unfinished_applies(home.path), [])
            self.assertEqual(home.config.read_bytes(), rolled_back)
            self.assertEqual([(row["event"], row["detail"]["outcome"]) for row in recorded],
                             [("studio.rollback", "completed")])
            # Recorded as a completed rollback: the apply it reversed is no longer in effect.
            entries = draft_rollback.history(home.path)
            self.assertEqual({entry["apply_id"]: entry["status"] for entry in entries},
                             {apply_id: "completed", result["apply_id"]: "completed"})
            self.assertEqual(draft_rollback._in_effect(entries), [])
            # Retried after it was recorded, it answers that recorded rollback and writes nothing.
            rows = len(self.journal(home))
            again = draft_apply.recover(self.operations(home, lambda dry: base.SETTLED),
                                        complete=True, home=home.path,
                                        expected_apply_id=result["apply_id"])
            self.assertEqual((again["status"], again["restored"]), ("rolled-back", True), again)
            self.assertIn("already recorded", again["message"])
            self.assertEqual(len(self.journal(home)), rows)
            self.assertEqual(json.loads(rolled_back)["primitive_roots"], [])


if __name__ == "__main__":
    unittest.main()
