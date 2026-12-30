# SPDX-License-Identifier: MIT
# test-lane: serial (Studio stop limit)
"""Routines on Home (AH-S383, #1335): Home is an attention queue, so a failed or an overdue routine
is an item with its one action and a healthy routine is none, both in the queue and in what
`GET /api/home` answers (`home.report`) and serves.

Every home is temporary and every `launchctl` a fake; run records are written as a run writes them.
Run: python3 -m unittest discover -s tests -p test_studio_home_routines.py
"""
import datetime as dt
import http.client
import json
import os
import subprocess
import sys
import unittest
import uuid
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_studio_home as home_tests  # noqa: E402
import test_studio_security as studio_security  # noqa: E402
from harness_core.studio import home as studio_home, routines, server  # noqa: E402


def action(name):
    """The item's one action: Routines, opened at the routine the item is about."""
    return {"label": "Open Routines", "href": "/routines?routine=" + name}


def fake_launchctl(args):
    return subprocess.CompletedProcess(["launchctl", *args], 0, "", "")


def record(home, name, outcome, when, summary=""):
    """A finished run record where `routines.run` writes one."""
    run_id = str(uuid.uuid4())
    path = routines.runs_dir(home, name) / ("%s-%s.json" % (when.strftime("%Y%m%dT%H%M%S%fZ"), run_id))
    stamp = when.strftime("%Y-%m-%dT%H:%M:%SZ")
    routines._write(path, {"run_id": run_id, "routine": name, "trigger": "scheduled",
                           "started_at": stamp, "finished_at": stamp, "outcome": outcome,
                           "summary": summary, "details": {}})


def installed(home, name, when):
    """The routine's agent installed through `routines.install`, its file dated `when`."""
    routines.install(home, name, launchctl=fake_launchctl)
    os.utime(str(routines.plist_path(home, name)), (when.timestamp(), when.timestamp()))


def failed_and_overdue(home):
    """hook-liveness ran an hour ago and failed; rule-adherence was installed three days ago,
    is due daily and has never run."""
    now = home_tests.now()
    record(home, "hook-liveness", "failed", now - dt.timedelta(hours=1), "1 erroring: grade-bash")
    installed(home, "rule-adherence", now - dt.timedelta(days=3))


def healthy(home):
    """Both routines installed and each with a good run inside its interval."""
    now = home_tests.now()
    for name in routines.names():
        installed(home, name, now - dt.timedelta(days=3))
        record(home, name, "ok", now - dt.timedelta(minutes=5), "fine")


def routine_items(items):
    return [item for item in items if item["source"] == "routines"]


class RoutineAttentionTests(home_tests.HomeCase):
    def test_a_failed_and_an_overdue_routine_are_each_one_item_with_one_action(self):
        failed_and_overdue(self.home.root)
        queue = self.queue()
        self.assertEqual(queue["sources"]["routines"], "ok")
        items = {item["kind"]: item for item in routine_items(queue["items"])}
        self.assertEqual(set(items), {"routine-failed", "routine-overdue"})
        failed, overdue = items["routine-failed"], items["routine-overdue"]
        self.assertEqual(failed["id"], "routines:hook-liveness:failed")
        self.assertEqual(failed["detail"], "1 erroring: grade-bash")
        self.assertEqual(overdue["id"], "routines:rule-adherence:overdue")
        self.assertIn("has not run since", overdue["detail"])
        self.assertEqual(failed["action"], action("hook-liveness"))
        self.assertEqual(overdue["action"], action("rule-adherence"))

    def test_a_healthy_routine_is_no_item(self):
        healthy(self.home.root)
        rows = routines.status(self.home.root)
        self.assertEqual([(row["outcome"], row["overdue"]) for row in rows], [("ok", False)] * 2)
        queue = self.queue()
        self.assertEqual(queue["sources"]["routines"], "ok")
        self.assertEqual(routine_items(queue["items"]), [])

    def test_a_routine_never_installed_or_run_is_no_item(self):
        self.assertEqual(routine_items(self.queue()["items"]), [])

    def test_the_home_report_carries_the_routine_items(self):
        failed_and_overdue(self.home.root)
        report = studio_home.report(self.home.root)
        server.HOME.validate(report)
        self.assertEqual(sorted(item["id"] for item in routine_items(report["queue"]["items"])),
                         ["routines:hook-liveness:failed", "routines:rule-adherence:overdue"])


class RoutineHomeRouteTests(studio_security.StudioSecurityFixture):
    """`GET /api/home` from a served Studio whose home holds one failed and one overdue routine."""

    def setUp(self):
        super().setUp()
        failed_and_overdue(self.home)
        _issued, status, headers, _body = self.bootstrap(origin="null")
        self.assertEqual(status, 200)
        self.cookie_value = self.cookie(headers)

    def test_the_route_lists_each_routine_item_with_its_action(self):
        connection = http.client.HTTPConnection("127.0.0.1", self.started["port"], timeout=180)
        connection.request("GET", home_tests.ROUTE, headers={"Host": self.record["host"],
                                                             "Cookie": self.cookie_value})
        response = connection.getresponse()
        status, body = response.status, response.read()
        connection.close()
        self.assertEqual(status, 200, body)
        document = json.loads(body)
        self.assertEqual(document["queue"]["sources"].get("routines"), "ok")
        items = routine_items(document["queue"]["items"])
        self.assertEqual(sorted(item["id"] for item in items),
                         ["routines:hook-liveness:failed", "routines:rule-adherence:overdue"])
        for item in items:
            self.assertEqual(item["action"], action(item["id"].split(":")[1]))


if __name__ == "__main__":
    unittest.main()
