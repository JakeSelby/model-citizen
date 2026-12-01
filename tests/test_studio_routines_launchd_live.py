# SPDX-License-Identifier: MIT
"""A routine fires on its launchd schedule (AH-S383, #1335): the real `launchctl`, opt-in.

Every other routines test passes a fake `launchctl`. This one loads a disposable agent into this
user's GUI domain through `routines.install`, the product's own install path, and waits for launchd
to fire it. It runs only on macOS with ``STUDIO_LAUNCHD_LIVE=1`` and skips with the reason
elsewhere, so the plain ``discover -s tests`` run never touches launchd:

    STUDIO_LAUNCHD_LIVE=1 python3 -m unittest discover -s tests -p test_studio_routines_launchd_live.py

The agent is disposable on three counts: its label carries a `live-test-<pid>` suffix, so it can
never be, or boot out, a routine a person installed; its plist and run records live in a temporary
home; and it fires every `INTERVAL` seconds. It runs the real `hook-liveness` routine through the
CLI with `--scheduled`, as an installed routine does, against that empty home. The test never runs
the routine itself, so the run record it reads can only come from a scheduled firing. Cleanup is
registered before the install and boots the label out and deletes the plist whether or not an
assertion failed, and the temporary home goes after it. Expect 15 to 40 seconds: launchd first
fires an agent without `RunAtLoad` one interval after it loads, and the CLI then starts and runs.
"""
import datetime as dt
import os
import plistlib
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "lib"))
from harness_core.studio import headless, routines  # noqa: E402

OPT_IN_ENV = "STUDIO_LAUNCHD_LIVE"
NAME = "hook-liveness"
INTERVAL = 5
FIRE_TIMEOUT = 120


def launchctl(*args):
    return subprocess.run(["/bin/launchctl", *args], capture_output=True, text=True, timeout=30)


@unittest.skipUnless(sys.platform == "darwin", "launchd exists only on macOS")
@unittest.skipUnless(os.environ.get(OPT_IN_ENV) == "1",
                     "loads a real launchd agent; set %s=1 to run it" % OPT_IN_ENV)
class LaunchdFiringTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix="routine-live-")
        self.addCleanup(temporary.cleanup)
        self.home = Path(os.path.realpath(temporary.name)) / "home"
        self.home.mkdir()
        self.suffix = "live-test-%d" % os.getpid()
        self.label = routines.label(NAME, self.suffix)
        self.target = "%s/%s" % (routines.domain(), self.label)
        self.plist = routines.plist_path(self.home, NAME)
        # Registered after the home's cleanup, so it runs first: the agent goes before its files.
        self.addCleanup(self.unload)

    def unload(self):
        """Boot the disposable agent out and delete its plist, whatever state the test left."""
        try:
            routines.remove(self.home, NAME, launchctl=routines.run_launchctl,
                            label_suffix=self.suffix)
        finally:
            if launchctl("print", self.target).returncode == 0:
                launchctl("bootout", self.target)
            if self.plist.exists():
                self.plist.unlink()

    def log(self):
        path = routines.log_path(self.home, NAME)
        return path.read_text(encoding="utf-8", errors="replace")[-2000:] if path.exists() else ""

    def wait_for_scheduled_run(self):
        deadline = time.monotonic() + FIRE_TIMEOUT
        while time.monotonic() < deadline:
            finished = [r for r in routines.history(self.home, NAME)
                        if r.get("trigger") == "scheduled" and r.get("finished_at")]
            if finished:
                return finished[-1]
            time.sleep(1)
        self.fail("launchd did not fire %s within %d s; agent log:\n%s"
                  % (self.label, FIRE_TIMEOUT, self.log()))

    def test_an_installed_routine_fires_on_its_schedule_and_remove_unloads_it(self):
        self.assertNotEqual(launchctl("print", self.target).returncode, 0,
                            "a stale agent already holds %s" % self.label)
        loaded_at = dt.datetime.now(dt.timezone.utc).replace(microsecond=0)
        before_load = time.monotonic()
        row = routines.install(self.home, NAME, launchctl=routines.run_launchctl,
                               label_suffix=self.suffix, interval_seconds=INTERVAL)
        self.assertTrue(row["installed"])
        with self.plist.open("rb") as stream:
            loaded = plistlib.load(stream)
        self.assertIs(loaded["RunAtLoad"], False, "the agent must not run at load")
        self.assertEqual(loaded["StartInterval"], INTERVAL)
        printed = launchctl("print", self.target)
        self.assertEqual(printed.returncode, 0, printed.stderr)
        self.assertIn(self.label, printed.stdout)
        history = routines.history(self.home, NAME)
        # Past one interval a scheduled run may already be on record, which is not a load run.
        if time.monotonic() - before_load < INTERVAL:
            self.assertEqual(history, [], "nothing ran at load")

        run = self.wait_for_scheduled_run()
        self.assertEqual(run["outcome"], "ok", "%s\nagent log:\n%s" % (run, self.log()))
        self.assertGreaterEqual(run["started_at"], loaded_at.strftime("%Y-%m-%dT%H:%M:%SZ"))
        triggers = {r.get("trigger") for r in routines.history(self.home, NAME)}
        self.assertEqual(triggers, {"scheduled"}, "every run on record came from launchd")

        listing = routines.listing(self.home)
        self.assertIn(run["run_id"], [r["run_id"] for r in listing["history"][NAME]])
        shown = {r["name"]: r for r in listing["routines"]}[NAME]
        self.assertTrue(shown["installed"])
        with mock.patch.dict(os.environ, {"HOME": str(self.home), "HARNESS_HOME": str(self.home)}):
            status, document = headless.call_route(
                REPO, self.home / ".local" / "state" / "agent-harness" / "studio",
                "GET", "/api/routines")
        self.assertEqual(status, 200, document)
        self.assertIn(run["run_id"], [r["run_id"] for r in document["history"][NAME]])

        row = routines.remove(self.home, NAME, launchctl=routines.run_launchctl,
                              label_suffix=self.suffix)
        self.assertFalse(row["installed"])
        self.assertFalse(self.plist.exists())
        self.assertNotEqual(launchctl("print", self.target).returncode, 0,
                            "the agent is still loaded after remove")


if __name__ == "__main__":
    unittest.main()
