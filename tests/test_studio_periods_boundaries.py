# SPDX-License-Identifier: MIT
"""Setting periods: boundary merging, baselines, unset and recovered applies, and the git cache."""
import base64
import datetime as dt
import json
import os
import subprocess
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_studio_periods import NOW, Home, days_ago, stamp, usage_row  # noqa: E402
from harness_core.studio import periods  # noqa: E402

STREAM = "session/local"


def at(hours):
    return days_ago(3) + dt.timedelta(hours=hours)


def boundary(when, before, after, source):
    return {"at": when, "from": before, "to": after, "source": source}


class MergeTests(unittest.TestCase):
    def test_a_return_to_the_applied_value_is_kept_after_another_change(self):
        named = [boundary(at(9), "A", "B", "applies")]
        observed = [boundary(at(12), "A", "C", "usage"), boundary(at(17), "C", "B", "usage")]
        merged = periods.merge_boundaries(named, observed)
        self.assertEqual([(b["to"], b["source"]) for b in merged],
                         [("B", "applies"), ("C", "usage"), ("B", "usage")])

    def test_the_same_change_seen_late_is_still_explained(self):
        named = [boundary(at(9), "A", "B", "applies")]
        observed = [boundary(at(17), "A", "B", "usage")]
        self.assertEqual(periods.merge_boundaries(named, observed), named)


class BaselineValueTests(unittest.TestCase):
    def setUp(self):
        self.home = Home(self)

    def test_the_period_before_a_baseline_keeps_its_observed_value(self):
        path = periods.baselines_path(self.home.root)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({"ts": stamp(at(10)), "config": {"x": "on"}}) + "\n")
        surface = periods.Surface("probe", lambda ctx: {}, periods.usage_metrics,
                                  config_value=lambda config, unit: config.get("x"))
        item = {"label": "U", "current": "on",
                "observations": [(at(9), "off", STREAM), (at(11), "on", STREAM)]}
        ctx = periods.Context(home=self.home.root, now=NOW, cutoff=days_ago(30), usage=[])
        found = periods._unit_periods(surface, "u", item, ctx)
        self.assertEqual([(p["value"], p["source"]) for p in found],
                         [("off", "baseline"), ("on", "baseline")])


def encoded(config):
    return base64.b64encode(json.dumps(config).encode()).decode()


class AppliesTests(unittest.TestCase):
    def setUp(self):
        self.home = Home(self)

    def test_an_unset_apply_resolves_the_effective_value(self):
        self.home.applies([
            {"apply_id": "a1", "phase": "intent", "ts": stamp(days_ago(6)),
             "prior_config": encoded({"skills": {"tdd": "off"}}),
             "config": [{"key": "skills.tdd", "action": "unset", "value": None,
                         "applied": None}]},
            {"apply_id": "a1", "phase": "completed", "ts": stamp(days_ago(6))}])
        found = periods.applies_boundaries(self.home.root, periods._surface("skills"), "tdd",
                                           days_ago(30))
        self.assertEqual([(b["from"], b["to"]) for b in found], [("off", "on")])

    def test_a_recovered_apply_starts_no_period(self):
        self.home.config({"testing": "required"})
        self.home.usage([usage_row(days_ago(n)) for n in (15, 2)])
        self.home.applies([
            {"apply_id": "a1", "phase": "intent", "ts": stamp(days_ago(6)),
             "prior_config": encoded({"stances": {"testing": "required"}}),
             "config": [{"key": "stances.testing", "action": "set", "value": "pragmatic",
                         "applied": "pragmatic"}]},
            {"apply_id": "a1", "phase": "recovered", "ts": stamp(days_ago(5))}])
        found = periods.periods("stances", "testing", home=self.home.root, now=NOW)
        self.assertEqual([(p["value"], p["source"]) for p in found], [("required", "none")])


class GitRevisionTests(unittest.TestCase):
    def setUp(self):
        self.home = Home(self)

    def test_a_moved_ref_with_the_same_index_and_file_is_read_again(self):
        repo = self.home.config_dir
        env = dict({k: v for k, v in os.environ.items() if not k.startswith("GIT_")},
                   GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t",
                   GIT_COMMITTER_NAME="t", GIT_COMMITTER_EMAIL="t")

        def git(*argv, when=None):
            extra = {"GIT_AUTHOR_DATE": when, "GIT_COMMITTER_DATE": when} if when else {}
            subprocess.run(("git", "-C", str(repo), "-c", "commit.gpgsign=false") + argv,
                           check=True, capture_output=True, env=dict(env, **extra))
        git("init", "-q")
        self.home.config({"autonomy": "execute"})
        git("add", "config.json")
        git("commit", "-q", "-m", "one", when=periods.iso(days_ago(40)))
        self.home.config({"autonomy": "propose"})
        git("commit", "-q", "-am", "two", when=periods.iso(days_ago(9)))
        git("tag", "two")
        git("reset", "-q", "--soft", "HEAD~1")
        git("commit", "-q", "-m", "two again", when=periods.iso(days_ago(3)))
        index = repo / ".git" / "index"
        pinned = index.stat().st_mtime_ns
        first = periods.config_git_boundaries(self.home.root, periods._surface("stances"),
                                              "autonomy", days_ago(30))
        self.assertEqual([b["at"] for b in first], [days_ago(3)])
        git("update-ref", "HEAD", "two")
        os.utime(index, ns=(pinned, pinned))
        second = periods.config_git_boundaries(self.home.root, periods._surface("stances"),
                                               "autonomy", days_ago(30))
        self.assertEqual([b["at"] for b in second], [days_ago(9)])


if __name__ == "__main__":
    unittest.main()
