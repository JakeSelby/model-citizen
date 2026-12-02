# SPDX-License-Identifier: MIT
"""An apply whose writes landed but whose `completed` row could not be journalled reports
`unrecorded`, and `citizen draft recover --complete` records it once every write still holds.

Run: PYTHONPATH=tests python3 -m unittest tests/test_studio_draft_apply_unrecorded.py"""
from __future__ import annotations

import contextlib
import io
import json
import os
import tempfile
import unittest
import uuid
from unittest import mock

import test_studio_draft_apply as base
from test_harness import harness

from harness_core import reconcile
from harness_core.studio import apply as draft_apply
from harness_core.studio import rollback as draft_rollback

_HELPERS = base.DraftApplyTests.__dict__
SETTLED = {"code": 0, "attention": [], "refused": False}


def _failing_outcomes():
    """`_journal` that writes intent rows and refuses every other row, as a full disk would."""
    real = draft_apply._journal

    def failing(home_path, row):
        if row["phase"] != "intent":
            raise OSError("disk full")
        real(home_path, row)

    return mock.patch.object(draft_apply, "_journal", side_effect=failing)


class UnrecordedApplyTests(unittest.TestCase):
    setUp = _HELPERS["setUp"]
    real_draft = _HELPERS["real_draft"]
    _add_rule = _HELPERS["_add_rule"]
    _operations = _HELPERS["_operations"]
    _journal = _HELPERS["_journal"]

    def _unrecorded(self, home, name, revision):
        with _failing_outcomes():
            result = draft_apply.apply(base.ROOT, name, revision,
                                       self._operations(home, lambda dry: SETTLED), home=home.path)
        self.assertEqual((result["status"], result["error_code"]),
                         ("unrecorded", "journal-unavailable"), result)
        # Every write is live, so the review must not say nothing was applied.
        self.assertIs(result["review"]["nothing_applied"], False, result["review"])
        return result

    def _complete(self, home, intent, record=None, **bound):
        bound.setdefault("expected_apply_id", intent["apply_id"])
        bound.setdefault("expected_revision", intent["revision"])
        return draft_apply.recover(self._operations(home, lambda dry: SETTLED, record=record),
                                   complete=True, home=home.path, **bound)

    def test_complete_records_an_unrecorded_apply_whose_writes_all_hold(self):
        with self.real_draft("apply-complete") as (name, initial, home, _base):
            revision = self._add_rule(name, initial["revision"])
            unrecorded = self._unrecorded(home, name, revision)
            intent = draft_apply.unfinished_applies(home.path)[-1]
            config_before = home.config.read_bytes()
            files_before = base._tree(home.dest)

            # Bound to a different intent: refused, and nothing is written.
            rows = len(self._journal(home))
            result = self._complete(home, intent, expected_apply_id="f" * 32)
            self.assertEqual((result["status"], result["error_code"]),
                             ("refused", "recovery-changed"), result)
            self.assertEqual(len(self._journal(home)), rows)

            recorded = []
            result = self._complete(home, intent, record=recorded.append)
            self.assertEqual((result["status"], result["applied"], result["error_code"]),
                             ("applied", True, ""), result["message"])
            self.assertEqual(result["apply_id"], unrecorded["apply_id"])
            last = self._journal(home)[-1]
            self.assertEqual((last["phase"], last["apply_id"]), ("completed", unrecorded["apply_id"]))
            self.assertEqual(draft_apply.unfinished_applies(home.path), [])
            self.assertEqual(home.config.read_bytes(), config_before)
            self.assertEqual(base._tree(home.dest), files_before)
            self.assertEqual([row["detail"]["outcome"] for row in recorded], ["completed"])
            # Recorded as finished, it is an ordinary completed apply: it can be rolled back.
            entry = {item["apply_id"]: item for item in draft_rollback.history(home.path)}
            self.assertEqual(entry[unrecorded["apply_id"]]["status"], "completed")

    def test_complete_refuses_when_a_value_or_file_no_longer_holds(self):
        with self.real_draft("apply-complete-diverged") as (name, initial, home, _base):
            revision = self._add_rule(name, initial["revision"])
            self._unrecorded(home, name, revision)
            intent = draft_apply.unfinished_applies(home.path)[-1]
            rows = len(self._journal(home))
            greeting = home.dest.joinpath("rules", "greeting.md")

            def refused(named):
                result = self._complete(home, intent)
                self.assertEqual((result["status"], result["error_code"]),
                                 ("refused", "not-fully-applied"), result)
                self.assertIn(named, result["message"])
                self.assertIn("citizen draft recover --abandon", result["message"])
                self.assertEqual(len(self._journal(home)), rows)
                self.assertEqual(len(draft_apply.unfinished_applies(home.path)), 1)

            applied_config = home.config.read_bytes()
            live = json.loads(applied_config)
            live["primitive_roots"] = []
            home.config.write_text(json.dumps(live, indent=2) + "\n", encoding="utf-8")
            refused("configuration key primitive_roots")
            home.config.write_bytes(applied_config)

            os.chmod(str(greeting), 0o600)
            refused("greeting.md (its permissions)")
            os.chmod(str(greeting), 0o644)

            content = greeting.read_bytes()
            greeting.write_text("edited later\n", encoding="utf-8")
            refused("greeting.md")
            self.assertEqual(greeting.read_text(encoding="utf-8"), "edited later\n")
            greeting.write_bytes(content)

            greeting.unlink()
            refused("greeting.md")

    def test_the_cli_exits_one_on_unrecorded_and_zero_once_complete(self):
        with self.real_draft("apply-complete-cli") as (name, initial, home, _base):
            revision = self._add_rule(name, initial["revision"])
            output = io.StringIO()
            with _failing_outcomes(), \
                    mock.patch.object(harness, "person_present", return_value=None), \
                    contextlib.redirect_stdout(output), contextlib.redirect_stderr(io.StringIO()):
                code = harness.main(["draft", "apply", name, "--revision", revision, "--json"])
            result = json.loads(output.getvalue().strip().splitlines()[-1])
            self.assertEqual((code, result["status"]), (1, "unrecorded"), result["message"])

            both = home.cli("draft", "recover", "--complete", "--abandon", "--json")
            self.assertEqual(both.returncode, 2, both.stdout)
            self.assertIn("not allowed with", both.stderr)

            done = home.cli("draft", "recover", "--complete", "--draft", name, "--apply-id",
                            result["apply_id"], "--revision", revision, "--json")
            completed = json.loads(done.stdout)
            self.assertEqual((done.returncode, completed["status"]), (0, "applied"),
                             completed["message"])
            self.assertEqual(draft_apply.unfinished_applies(home.path), [])

            # Retried after it was recorded, it answers that outcome; unbound, nothing is open.
            again = home.cli("draft", "recover", "--complete", "--apply-id", result["apply_id"],
                             "--json")
            repeated = json.loads(again.stdout)
            self.assertEqual((again.returncode, repeated["status"]), (0, "applied"), again.stdout)
            self.assertIn("already recorded", repeated["message"])
            unbound = home.cli("draft", "recover", "--complete", "--json")
            self.assertEqual((unbound.returncode, json.loads(unbound.stdout)["error_code"]),
                             (1, "nothing-to-recover"), unbound.stdout)


class CompleteVerificationTests(unittest.TestCase):
    """`_complete` against journalled intents, with no draft: what it checks and what it runs."""

    def setUp(self):
        config = json.loads((base.ROOT / "config.example.json").read_text(encoding="utf-8"))
        config["primitive_roots"] = []
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.home = base.Home(temporary.name, "home", config)
        self.calls = []

    def _operations(self, sync_outcome=SETTLED):
        def sync(dry):
            self.calls.append("sync")
            return sync_outcome

        def doctor():
            self.calls.append("doctor")
            return []

        return draft_apply.Operations(
            lock=lambda holder: reconcile.lock(self.home.state, holder=holder),
            config_lock=lambda holder: reconcile.lock(self.home.config.parent, holder=holder),
            config_set=lambda key, value: None, config_unset=lambda key: None,
            sync=sync, doctor=doctor, record=lambda row: None)

    def _intent(self, **fields):
        intent = dict({"apply_id": uuid.uuid4().hex, "draft": "tuning", "revision": "b" * 40,
                       "phase": "intent", "ts": draft_apply._now(),
                       "destination": str(self.home.dest),
                       "config": [{"key": "unset_by_apply", "action": "unset"}],
                       "files": [{"path": "rules/deleted.md", "action": "delete",
                                  "applied_sha256": None}]}, **fields)
        draft_apply._journal(self.home.path, intent)
        return intent

    def _rows(self):
        return draft_apply.journal_path(self.home.path).read_text(encoding="utf-8").splitlines()

    def _complete(self, intent, sync_outcome=SETTLED, **options):
        options.setdefault("complete", True)
        return draft_apply.recover(self._operations(sync_outcome), home=self.home.path,
                                   expected_apply_id=intent["apply_id"],
                                   expected_revision=intent["revision"], **options)

    def test_an_unset_key_and_a_deleted_file_that_stay_gone_complete(self):
        intent = self._intent()
        result = self._complete(intent)
        self.assertEqual((result["status"], result["error_code"]), ("applied", ""), result["message"])
        self.assertEqual(draft_apply.unfinished_applies(self.home.path), [])
        self.assertEqual(self.calls, ["sync", "doctor"])

        # A retry bound to it answers the recorded outcome and writes nothing more.
        rows = self._rows()
        again = self._complete(intent)
        self.assertEqual((again["status"], again["apply_id"]), ("applied", intent["apply_id"]))
        self.assertIn("already recorded", again["message"])
        self.assertEqual(self._rows(), rows)
        self.assertEqual(self.calls, ["sync", "doctor"])
        unbound = draft_apply.recover(self._operations(), complete=True, home=self.home.path)
        self.assertEqual(unbound["error_code"], "nothing-to-recover", unbound)

    def test_a_key_set_again_or_a_file_recreated_is_refused_without_a_sync(self):
        live = json.loads(self.home.config.read_text(encoding="utf-8"))
        live["unset_by_apply"] = "back"
        self.home.config.write_text(json.dumps(live) + "\n", encoding="utf-8")
        intent = self._intent()
        rows = self._rows()
        result = self._complete(intent)
        self.assertEqual((result["status"], result["error_code"]),
                         ("refused", "not-fully-applied"), result)
        self.assertIn("configuration key unset_by_apply", result["message"])
        del live["unset_by_apply"]
        self.home.config.write_text(json.dumps(live) + "\n", encoding="utf-8")
        recreated = self.home.dest / "rules" / "deleted.md"
        recreated.parent.mkdir(parents=True, exist_ok=True)
        recreated.write_text("back\n", encoding="utf-8")
        result = self._complete(intent)
        self.assertEqual(result["error_code"], "not-fully-applied", result)
        self.assertIn("deleted.md", result["message"])
        self.assertEqual(self._rows(), rows)
        self.assertEqual(self.calls, [])

    def test_a_rollback_intent_that_does_not_hold_is_refused(self):
        intent = self._intent(kind="rollback", reverses="c" * 32, files=[], config=[
            {"key": "primitive_roots", "action": "set", "applied": ["/restored/root"]}])
        rows = self._rows()
        result = self._complete(intent)
        self.assertEqual((result["status"], result["error_code"]),
                         ("refused", "not-fully-applied"), result)
        self.assertIn("rollback of draft tuning", result["message"])
        self.assertEqual(self._rows(), rows)
        self.assertEqual(self.calls, [])
        self.assertEqual(len(draft_apply.unfinished_applies(self.home.path)), 1)

    def test_a_sync_failure_leaves_the_intent_open_and_writes_no_row(self):
        intent = self._intent()
        rows = self._rows()
        result = self._complete(intent, sync_outcome={"code": 1, "attention": [], "refused": True})
        self.assertEqual((result["status"], result["error_code"]), ("failed", "sync-refused"), result)
        self.assertEqual(self._rows(), rows)
        self.assertEqual([row["apply_id"] for row in draft_apply.unfinished_applies(self.home.path)],
                         [intent["apply_id"]])
        self.assertEqual(self.calls, ["sync"])

    def test_abandon_and_complete_together_are_refused_in_code(self):
        intent = self._intent()
        rows = self._rows()
        result = self._complete(intent, abandon=True)
        self.assertEqual((result["status"], result["error_code"]),
                         ("refused", "invalid-request"), result)
        self.assertEqual(self._rows(), rows)
        self.assertEqual(self.calls, [])
        self.assertEqual(len(draft_apply.unfinished_applies(self.home.path)), 1)


if __name__ == "__main__":
    unittest.main()
