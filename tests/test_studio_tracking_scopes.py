"""Process-tracking scopes: a child's cleanup never reaches its supervisor or itself, while the
supervisor still reaches everything the child started."""
import os
import signal
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_harness import REPO
from test_studio_lifecycle_acceptance import MODULE
from test_studio_qualification_bounds import alive, detached_sleeper, fake_python, wait_dead

sys.path.insert(0, str(REPO / "scripts"))
import smoke_tier


class TrackingScopeTests(unittest.TestCase):
    def sleeper(self):
        process = detached_sleeper()
        self.addCleanup(lambda: process.poll() is None and process.kill())
        return process

    def test_a_tracked_smoke_step_spares_the_tier_its_supervisor_tracks(self):
        tier = self.sleeper()
        with tempfile.TemporaryDirectory() as parent:
            MODULE.track(tier.pid, parent)
            step = {"name": "studio-lifecycle", "how": "fixture", "timeout": 30, "track": True,
                    "argv": [sys.executable, "-c", "pass"]}
            with patch.dict(os.environ, {MODULE.TRACK_ENV: parent}):
                result = smoke_tier.run_step(step, REPO)
            self.assertEqual(result["result"], "passed")
            self.assertTrue(alive(tier.pid), "the step's cleanup killed the tier")
            self.assertEqual(os.listdir(parent), [str(tier.pid)])

    def test_a_supervisor_kill_reaches_a_childs_scope(self):
        server = self.sleeper()
        with tempfile.TemporaryDirectory() as parent:
            child = MODULE.scope(parent)
            MODULE.track(server.pid, child)
            MODULE.kill_tracked(parent)
            wait_dead(self, server.pid, "the server in the child's scope")
            self.assertEqual(os.listdir(parent), [])

    def test_a_scope_its_child_removes_mid_cleanup_does_not_stop_the_cleanup(self):
        server = self.sleeper()
        listing = Path.iterdir
        with tempfile.TemporaryDirectory() as parent:
            child = Path(MODULE.scope(parent))
            MODULE.track(server.pid, parent)

            def iterdir(path):
                if path == child:
                    child.rmdir()  # the child finishes between the check and the listing
                    return listing(path)
                return iter(sorted(listing(path), key=lambda entry: entry.name.isdigit()))

            with patch.object(Path, "iterdir", iterdir):
                MODULE.kill_tracked(parent)
            wait_dead(self, server.pid, "the server listed after the removed scope")
            self.assertEqual(os.listdir(parent), [])

    def test_a_lifecycle_run_under_a_supervisor_kills_only_what_it_started(self):
        supervisor, started = self.sleeper(), self.sleeper()

        def fake_run(*_args):
            MODULE.track(started.pid)
            return {"ok": True}

        with tempfile.TemporaryDirectory() as parent, \
                patch.dict(os.environ, {MODULE.TRACK_ENV: parent}), \
                patch.object(MODULE, "image_chrome", return_value=None), \
                patch.object(MODULE, "installer_sha256", return_value=None), \
                patch.object(MODULE, "_run", fake_run):
            MODULE.track(supervisor.pid, parent)
            self.assertEqual(MODULE.run(), {"ok": True})
            self.assertEqual(os.environ[MODULE.TRACK_ENV], parent)
            wait_dead(self, started.pid, "the process the run started")
            self.assertTrue(alive(supervisor.pid), "the run's cleanup killed its supervisor")
            self.assertEqual(os.listdir(parent), [str(supervisor.pid)])

    def test_an_interrupted_suite_is_stopped_before_it_is_forgotten(self):
        started = []

        def interrupt(*_args):
            # The interrupt has to find the suite running with its browser started, however long
            # the machine takes to get there: until the stand-in has written the browser's pid,
            # look again shortly. `run_suite`'s own timeout bounds the wait.
            try:
                written = started[0].read_text().strip()
            except (IndexError, OSError):
                written = ""
            if not written.isdigit():
                signal.setitimer(signal.ITIMER_REAL, 0.1)
                return
            raise SystemExit(143)

        previous = signal.signal(signal.SIGALRM, interrupt)
        self.addCleanup(signal.signal, signal.SIGALRM, previous)
        with tempfile.TemporaryDirectory() as temporary:
            tracked = Path(temporary) / "tracked"
            tracked.mkdir()
            marker = Path(temporary) / "child.pid"
            started.append(marker)
            fake = fake_python(temporary, marker)
            env = dict(os.environ, **{MODULE.TRACK_ENV: str(tracked)})
            signal.setitimer(signal.ITIMER_REAL, 1.0)
            try:
                with self.assertRaises(SystemExit):
                    MODULE.run_suite(str(fake), "test_never.py", env, timeout=60)
            finally:
                signal.setitimer(signal.ITIMER_REAL, 0)
            wait_dead(self, int(marker.read_text()), "the interrupted suite's browser")
            self.assertEqual(os.listdir(tracked), [])


if __name__ == "__main__":
    unittest.main()
