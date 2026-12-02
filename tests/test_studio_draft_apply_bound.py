# SPDX-License-Identifier: MIT
"""Recovery is bound to the interrupted apply the person confirmed: a different one opened between
the confirmation and the action is refused as `recovery-changed`, and nothing changes.

Run: PYTHONPATH=tests python3 -m unittest tests/test_studio_draft_apply_bound.py"""
from __future__ import annotations

import contextlib
import io
import json
import subprocess
import uuid
import unittest
from unittest import mock

import test_studio_draft_apply as base
from test_harness import harness

from harness_core.studio import apply as draft_apply
from harness_core.studio import server

_HELPERS = base.DraftApplyTests.__dict__


class BoundRecoveryTests(unittest.TestCase):
    setUp = _HELPERS["setUp"]
    real_draft = _HELPERS["real_draft"]
    _add_rule = _HELPERS["_add_rule"]
    _operations = _HELPERS["_operations"]
    _journal = _HELPERS["_journal"]
    _interrupted = _HELPERS["_interrupted"]
    _recover_cli = _HELPERS["_recover_cli"]
    assertNothingApplied_but_synced = _HELPERS["assertNothingApplied_but_synced"]

    @staticmethod
    def _second_intent(home):
        """Append another open intent, as an apply interrupted after the first one would."""
        first = [row for row in base.DraftApplyTests._journal(home) if row["phase"] == "intent"][-1]
        second = dict(first, apply_id=uuid.uuid4().hex, ts=draft_apply._now())
        draft_apply._journal(home.path, second)
        return second

    def assertUnchanged(self, home, open_ids):
        self.assertEqual([row["apply_id"] for row in draft_apply.unfinished_applies(home.path)],
                         open_ids)
        self.assertTrue(home.dest.joinpath("rules", "greeting.md").is_file())

    def _cli(self, home, *argv, between=None):
        """The CLI in-process, as a person who confirmed; `between` runs after the confirmation."""
        def confirmed(*_args, **_kwargs):
            if between is not None:
                between()
            return None

        output = io.StringIO()
        with mock.patch.object(harness, "person_present", side_effect=confirmed), \
                contextlib.redirect_stdout(output), contextlib.redirect_stderr(io.StringIO()):
            code = harness.main(list(argv))
        return code, json.loads(output.getvalue().strip().splitlines()[-1])

    def test_recover_refuses_an_intent_opened_after_the_one_confirmed(self):
        settled = {"code": 0, "attention": [], "refused": False}
        with self.real_draft("apply-bound") as (name, initial, home, _base):
            revision = self._add_rule(name, initial["revision"])
            self._interrupted(home, name, revision)
            review = draft_apply.review(base.ROOT, name, home.path)
            shown = review["interrupted"]
            self.assertEqual((shown["draft"], shown["revision"]), (name, revision))
            second = self._second_intent(home)
            opened = [shown["apply_id"], second["apply_id"]]

            # Library: the confirmed intent is no longer the last open one.
            result = draft_apply.recover(self._operations(home, lambda dry: settled),
                                         home=home.path, expected_apply_id=shown["apply_id"],
                                         expected_revision=revision)
            self.assertEqual((result["status"], result["error_code"]),
                             ("refused", "recovery-changed"), result)
            self.assertEqual(result["apply_id"], second["apply_id"])
            self.assertIn(second["apply_id"], result["message"])
            self.assertUnchanged(home, opened)
            result = draft_apply.recover(self._operations(home, lambda dry: settled),
                                         home=home.path, expected_apply_id=second["apply_id"],
                                         expected_revision="f" * 40)
            self.assertEqual(result["error_code"], "recovery-changed", result)
            result = draft_apply.apply(base.ROOT, name, revision,
                                       self._operations(home, lambda dry: settled),
                                       home=home.path, expected_apply_id="")
            self.assertEqual(result["error_code"], "recovery-changed", result)
            self.assertIn("nothing was applied", result["message"].lower())
            self.assertUnchanged(home, opened)

            # CLI, from the Studio: the flags name what the person saw.
            code, result = self._recover_cli(home, "--draft", name, "--apply-id", shown["apply_id"],
                                             "--revision", revision)
            self.assertEqual((code, result["error_code"]), (1, "recovery-changed"), result)
            self.assertUnchanged(home, opened)

            # CLI: a third intent opens between the confirmation and the action.
            third = {}
            code, result = self._cli(home, "draft", "recover", "--json",
                                     between=lambda: third.update(self._second_intent(home)))
            self.assertEqual((code, result["error_code"]), (1, "recovery-changed"), result)
            self.assertEqual(result["apply_id"], third["apply_id"])
            opened.append(third["apply_id"])
            self.assertUnchanged(home, opened)

            # The intent open now still recovers when it is the one confirmed.
            code, result = self._recover_cli(home, "--draft", name, "--apply-id", third["apply_id"],
                                             "--revision", revision)
            self.assertEqual((code, result["status"]), (0, "recovered"), result["message"])
            self.assertEqual(result["apply_id"], third["apply_id"])
            self.assertEqual(len(draft_apply.unfinished_applies(home.path)), 2)

    def test_apply_refuses_an_interrupted_apply_that_opened_after_its_confirmation(self):
        settled = {"code": 0, "attention": [], "refused": False}
        with self.real_draft("apply-bound-apply") as (name, initial, home, _base):
            revision = self._add_rule(name, initial["revision"])
            self._interrupted(home, name, revision)
            first = draft_apply.unfinished_applies(home.path)[-1]["apply_id"]
            # The confirmation named the first intent; a second opened before the locks.
            second = {}
            code, result = self._cli(home, "draft", "apply", name, "--revision", revision, "--json",
                                     between=lambda: second.update(self._second_intent(home)))
            self.assertEqual((code, result["status"], result["error_code"]),
                             (1, "refused", "recovery-changed"), result)
            self.assertEqual(result["apply_id"], second["apply_id"])
            self.assertUnchanged(home, [first, second["apply_id"]])
            # Confirming the one open now restores it in place.
            result = draft_apply.apply(base.ROOT, name, revision,
                                       self._operations(home, lambda dry: settled), home=home.path,
                                       expected_apply_id=second["apply_id"],
                                       expected_revision=revision)
            self.assertEqual((result["status"], result["apply_id"]),
                             ("recovered", second["apply_id"]), result["message"])
            self.assertEqual([row["apply_id"] for row in draft_apply.unfinished_applies(home.path)],
                             [first])


class BoundRequestTests(unittest.TestCase):
    def test_an_unbound_recovery_binds_nothing(self):
        intent = {"apply_id": "a" * 32, "revision": "b" * 40, "draft": "tuning"}
        self.assertIsNone(draft_apply._recovery_changed(intent, None, None, "changed"))
        self.assertIsNone(draft_apply._recovery_changed(intent, "a" * 32, "b" * 40, "changed"))
        self.assertIsNone(draft_apply._recovery_changed(None, "", None, "applied"))
        refused = draft_apply._recovery_changed(None, "a" * 32, None, "changed")
        self.assertEqual((refused["error_code"], refused["apply_id"]), ("recovery-changed", ""))
        self.assertIn("none is open now", refused["message"])

    def test_an_intent_recorded_without_a_revision_binds_by_an_empty_one(self):
        unrevised = {"apply_id": "a" * 32, "draft": "tuning"}
        self.assertIsNone(draft_apply._recovery_changed(unrevised, "a" * 32, "", "changed"))
        refused = draft_apply._recovery_changed(dict(unrevised, revision="b" * 40), "a" * 32, "",
                                                "changed")
        self.assertEqual(refused["error_code"], "recovery-changed")
        self.assertIsNotNone(draft_apply._recovery_changed(unrevised, None, "b" * 40, "changed"))

    def test_a_revision_mismatch_says_the_revision_changed(self):
        intent = {"apply_id": "a" * 32, "revision": "b" * 40, "draft": "tuning"}
        refused = draft_apply._recovery_changed(intent, "a" * 32, "f" * 40, "changed")
        self.assertIn("revision " + "f" * 40, refused["message"])
        self.assertIn("it is of revision " + "b" * 40 + " now", refused["message"])
        self.assertNotIn("no interrupted apply", refused["message"])
        refused = draft_apply._recovery_changed(intent, None, "f" * 40, "changed")
        self.assertIn("an interrupted apply of revision " + "f" * 40, refused["message"])
        self.assertNotIn("no interrupted apply", refused["message"])

    def test_the_recover_route_forwards_the_intent_as_flags(self):
        completed = subprocess.CompletedProcess([], 0, stdout='{"status": "x"}\n', stderr="")
        with mock.patch.object(server.subprocess, "run", return_value=completed) as run:
            server._run_draft_recover(base.ROOT, "abandon", "older", "a" * 32, "b" * 40)
        self.assertEqual(run.call_args[0][0][3:], [
            "draft", "recover", "--draft", "older", "--apply-id=" + "a" * 32,
            "--revision=" + "b" * 40, "--via-studio", "--json", "--abandon"])
        with mock.patch.object(server.subprocess, "run", return_value=completed) as run:
            server._run_draft_recover(base.ROOT, "restore", "older", "a" * 32, "")
        self.assertEqual(run.call_args[0][0][3:], [
            "draft", "recover", "--draft", "older", "--apply-id=" + "a" * 32, "--revision=",
            "--via-studio", "--json"])

    def test_the_interrupted_offer_carries_the_apply_id_and_revision(self):
        offer = draft_apply._interrupted_offer({"apply_id": "a" * 32, "revision": "b" * 40,
                                                "draft": "tuning"})
        self.assertEqual((offer["apply_id"], offer["revision"]), ("a" * 32, "b" * 40))


if __name__ == "__main__":
    unittest.main()
