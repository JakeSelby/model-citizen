# SPDX-License-Identifier: MIT
"""Evals before and after: a period nobody ran in is no drop, and a setting that stayed is no change."""
from __future__ import annotations

import unittest

from test_studio_baseline import baseline_row, write_baselines
from test_studio_evals import evals, fixture_home, stance_change
from test_studio_periods import NOW, days_ago, usage_row


class EmptyPeriodTests(unittest.TestCase):
    def setUp(self):
        self.home = fixture_home(self)

    def voice(self):
        answer = evals.before_after(self.home.root, now=NOW, surface="stances", item="voice")
        return answer["boundaries"]

    def test_a_period_with_no_session_says_so_and_shows_no_difference(self):
        self.home.usage([usage_row(days_ago(n), voice="concise") for n in (20, 15, 12)])
        write_baselines(self.home.root, baseline_row(days_ago(1), {"voice": "scannable"}))
        [change] = self.voice()
        self.assertEqual((change["from"], change["to"]), ("concise", "scannable"))
        self.assertIs(change["after"]["no_sessions"], True)
        self.assertNotIn("no_sessions", change["before"])
        self.assertEqual({c["key"]: c["delta"] for c in change["changes"]}["sessions"], None)
        self.assertEqual({c["delta"] for c in change["changes"]}, {None})

    def test_periods_with_sessions_still_show_their_differences(self):
        stance_change(self.home)
        [change] = self.voice()
        self.assertNotIn("no_sessions", change["after"])
        self.assertIn(0, [c["delta"] for c in change["changes"] if c["key"] == "sessions"])

    def test_a_baseline_that_kept_the_setting_is_not_listed_and_the_next_change_reads_against_it(self):
        self.home.usage([usage_row(days_ago(n), voice="concise") for n in (20, 15, 12, 9)]
                        + [usage_row(days_ago(n), voice="scannable") for n in (5, 4, 3)])
        write_baselines(self.home.root, baseline_row(days_ago(10), {"voice": "concise"}))
        [change] = self.voice()
        self.assertEqual((change["from"], change["to"]), ("concise", "scannable"))
        self.assertEqual(change["before"]["metrics"]["sessions"], 1, "before starts at the baseline")

    def test_an_empty_period_is_no_finished_result_on_home(self):
        self.home.usage([usage_row(days_ago(n), voice="concise") for n in (20, 15, 12)])
        write_baselines(self.home.root, baseline_row(days_ago(8), {"voice": "scannable"}))
        self.assertEqual([i for i in evals.ready_items(self.home.root, now=NOW) if ":voice:" in i["id"]], [])


if __name__ == "__main__":
    unittest.main()
