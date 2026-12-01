# SPDX-License-Identifier: MIT
"""An apply whose writes landed but whose `completed` row could not be journalled reports
`unrecorded`, and `citizen draft recover --complete` records it once every write still holds.

Run: PYTHONPATH=tests python3 -m unittest tests/test_studio_draft_apply_unrecorded.py"""
from __future__ import annotations

import contextlib
import io
import json
import os
import unittest
from unittest import mock

import test_studio_draft_apply as base
from test_harness import harness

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


if __name__ == "__main__":
    unittest.main()
