# SPDX-License-Identifier: MIT
# test-lane: serial (wall-clock limit)
"""Home after the state changed: a cached slow read is never answered for a home that has moved on."""
from __future__ import annotations

import json
import time
import unittest
from unittest import mock

import test_studio_home_pending as pending
from harness_core.studio import home as studio_home, periods
from harness_core.studio.attention_sources import rules as rules_source

PROBE = pending.PROBE


class ChangedStateTests(pending.SlowReadCase):
    """The probe reads one file, as drift reads what a sync writes."""

    def setUp(self):
        super().setUp()
        self.file = periods.state_dir(self.home.root) / "manifest.json"
        self.file.parent.mkdir(parents=True, exist_ok=True)
        studio_home.register_read(PROBE, studio_home._READS[PROBE], lambda _home: [self.file])
        self.addCleanup(studio_home._DEPENDS.pop, PROBE, None)

    def source_state(self):
        result, took = self.timed_report()
        self.assertLess(took, pending.FAST, "a changed file made Home wait for the slow read")
        return result["queue"]["sources"][PROBE]

    def test_a_change_makes_the_old_value_pending_then_current(self):
        self.release.set()
        self.assertEqual(studio_home.read(PROBE, self.home.root), "first")
        self.assertEqual(self.source_state(), "ok")
        self.release.clear()
        self.answer = "second"
        self.file.write_text("{}", encoding="utf-8")
        self.assertEqual(self.source_state(), "pending", "the solved item was still answered")
        self.settle()
        self.assertEqual(self.source_state(), "ok")
        self.assertEqual(studio_home.read(PROBE, self.home.root), "second")
        self.assertEqual(self.calls, 2, "one read per state")

    def test_a_waiting_read_computes_again_after_a_change(self):
        self.release.set()
        studio_home.read(PROBE, self.home.root)
        self.file.write_text("{}", encoding="utf-8")
        self.answer = "second"
        self.assertEqual(studio_home.read(PROBE, self.home.root), "second")

    def test_a_change_during_the_read_leaves_its_value_out_of_date(self):
        self.assertEqual(self.source_state(), "pending")
        deadline = time.monotonic() + pending.HOLD
        while not self.calls and time.monotonic() < deadline:
            time.sleep(0.01)  # The read has started, so it saw the file as it was.
        self.file.write_text("{}", encoding="utf-8")
        self.settle()
        self.source_state()
        self.settle()
        self.assertEqual(self.calls, 2, "a value read before the change was kept")
        self.assertEqual(self.source_state(), "ok")

    def test_an_expired_value_shown_meanwhile_is_named_as_refreshing(self):
        self.release.set()
        studio_home.read(PROBE, self.home.root)
        self.settle()
        self.release.clear()
        later = time.monotonic() + studio_home.READ_TTL + 1
        with mock.patch.object(studio_home.time, "monotonic", return_value=later):
            result, _took = self.timed_report()
        self.assertEqual(result["queue"]["sources"][PROBE], "ok")
        self.assertIn(PROBE, result["refreshing"], "nothing told the page to ask again")
        self.settle()
        self.assertEqual(self.timed_report()[0]["refreshing"], [])


class DependencyTests(pending.SlowReadCase):
    def test_drift_and_rule_health_move_with_the_config_a_sync_and_an_apply(self):
        state = periods.state_dir(self.home.root)
        for path in (periods.config_path(self.home.root), state / "manifest.json", state / "applies.jsonl"):
            for name in ("drift", "rules"):
                with self.subTest(read=name, path=path.name):
                    before = studio_home._state(name, self.home.root)
                    path.parent.mkdir(parents=True, exist_ok=True)
                    with path.open("a", encoding="utf-8") as handle:
                        handle.write("\n")
                    self.assertNotEqual(studio_home._state(name, self.home.root), before)

    def test_a_rule_switched_in_the_config_is_read_past_the_rules_pages_own_cache(self):
        self.assertIn("rules", studio_home._DEPENDS)
        with mock.patch.object(rules_source.rule_surface, "clear_cache") as cleared, \
                mock.patch.object(rules_source.rule_surface, "load_report", return_value={"rows": []}):
            self.assertEqual(json.dumps(rules_source._report(self.home.root)), '{"rows": []}')
        cleared.assert_called_once_with()


if __name__ == "__main__":
    unittest.main()
