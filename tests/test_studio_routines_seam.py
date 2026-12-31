# SPDX-License-Identifier: MIT
"""The routines' label and interval override, which only the live launchd test uses (AH-S383, #1335).

The override loads a disposable agent under its own label and a short interval. These tests prove
the plist it writes, and that no production entry point can reach it: an override without an
explicit `launchctl` is refused, the two-name allowlist still holds, and the CLI and `routines`
defaults still refuse an unknown routine and a home that is not the account's own. Every
`launchctl` here is a fake, and the real one is a tripwire."""
import contextlib
import io
import json
import os
import plistlib
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_harness import harness  # noqa: E402  the CLI, loaded in-process
from harness_core.studio import routines  # noqa: E402

SUFFIX = "live-test-4242"
LABEL = "com.agent-harness.routine.hook-liveness.live-test-4242"


class FakeLaunchctl:
    def __init__(self):
        self.calls = []

    def __call__(self, args):
        self.calls.append(list(args))
        return subprocess.CompletedProcess(["launchctl", *args], 0, "", "")


class SeamCase(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.home = Path(os.path.realpath(temporary.name)) / "home"
        self.home.mkdir()
        self.launchctl = FakeLaunchctl()
        self.real = mock.Mock(side_effect=AssertionError("the real launchctl was called"))
        patcher = mock.patch.object(routines, "run_launchctl", self.real)
        patcher.start()
        self.addCleanup(patcher.stop)


class OverridePlistTests(SeamCase):
    def test_the_override_changes_only_the_label_and_the_interval(self):
        kwargs = {"python": "/usr/bin/python3", "repo": Path("/checkout")}
        production = routines.plist(self.home, "hook-liveness", **kwargs)
        disposable = plistlib.loads(routines.render(self.home, "hook-liveness", label_suffix=SUFFIX,
                                                    interval_seconds=5, **kwargs))
        self.assertEqual(disposable["Label"], LABEL)
        self.assertEqual(disposable["StartInterval"], 5)
        self.assertEqual(production["Label"], "com.agent-harness.routine.hook-liveness")
        self.assertEqual(production["StartInterval"], 3600)
        unchanged = {key: value for key, value in production.items()
                     if key not in ("Label", "StartInterval")}
        self.assertEqual({key: disposable[key] for key in unchanged}, unchanged)
        self.assertEqual(disposable["ProgramArguments"][-4:],
                         ["run", "hook-liveness", "--scheduled", "--json"])
        self.assertIs(disposable["RunAtLoad"], False, "only the schedule can fire it")

    def test_install_and_remove_use_the_suffixed_label(self):
        domain = "gui/%d" % os.getuid()
        row = routines.install(self.home, "hook-liveness", launchctl=self.launchctl,
                               label_suffix=SUFFIX, interval_seconds=5)
        path = routines.plist_path(self.home, "hook-liveness")
        written = plistlib.loads(path.read_bytes())
        self.assertEqual((written["Label"], written["StartInterval"]), (LABEL, 5))
        self.assertEqual(written["EnvironmentVariables"]["HOME"], str(self.home))
        self.assertTrue(row["installed"])
        self.assertEqual(self.launchctl.calls, [["bootout", domain + "/" + LABEL],
                                                ["bootstrap", domain, str(path)]])
        row = routines.remove(self.home, "hook-liveness", launchctl=self.launchctl,
                              label_suffix=SUFFIX)
        self.assertFalse(row["installed"])
        self.assertFalse(path.exists())
        self.assertEqual(self.launchctl.calls[-1], ["bootout", domain + "/" + LABEL])
        self.real.assert_not_called()

    def test_a_suffixed_label_is_never_a_routines_own(self):
        for name in routines.names():
            self.assertNotEqual(routines.label(name, SUFFIX), routines.label(name))
            self.assertNotIn(routines.label(name, SUFFIX), [routines.label(n) for n in routines.names()])


class OverrideRefusalTests(SeamCase):
    def test_an_override_without_an_explicit_launchctl_is_refused_even_for_the_own_home(self):
        with mock.patch.object(routines, "_own_home") as own_home:
            for call in (lambda: routines.install(self.home, "hook-liveness", label_suffix=SUFFIX),
                         lambda: routines.install(self.home, "hook-liveness", interval_seconds=5),
                         lambda: routines.remove(self.home, "hook-liveness", label_suffix=SUFFIX)):
                with self.assertRaises(routines.RoutineError) as raised:
                    call()
                self.assertEqual(raised.exception.code, "invalid_request")
        own_home.assert_not_called()
        self.real.assert_not_called()
        self.assertFalse(routines.agents_dir(self.home).exists())

    def test_a_malformed_override_is_refused_before_launchctl(self):
        for kwargs in ({"label_suffix": ""}, {"label_suffix": "Upper"}, {"label_suffix": "a.b"},
                       {"label_suffix": "../x"}, {"label_suffix": 3}, {"interval_seconds": 0},
                       {"interval_seconds": -1}, {"interval_seconds": True},
                       {"interval_seconds": 1.5}, {"interval_seconds": "5"}):
            with self.subTest(**{k: repr(v) for k, v in kwargs.items()}):
                with self.assertRaises(routines.RoutineError) as raised:
                    routines.install(self.home, "hook-liveness", launchctl=self.launchctl, **kwargs)
                self.assertEqual(raised.exception.code, "invalid_request")
        self.assertEqual(self.launchctl.calls, [])
        self.assertFalse(routines.agents_dir(self.home).exists())

    def test_the_override_does_not_widen_the_allowlist(self):
        with self.assertRaises(routines.RoutineError) as raised:
            routines.install(self.home, "drift-check", launchctl=self.launchctl,
                             label_suffix=SUFFIX, interval_seconds=5)
        self.assertEqual(raised.exception.code, "unknown_routine")
        self.assertEqual(self.launchctl.calls, [])


class ProductionEntryPointTests(SeamCase):
    """The CLI and the `routines` defaults, as the Studio routes call them: an unknown routine and
    a home that is not the account's own are refused, and the real `launchctl` is never reached."""

    def cli(self, action, name):
        args = harness.argparse.Namespace(routine_action=action, routine_name=name,
                                          scheduled=False, json=True)
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.dict(os.environ, {"HOME": str(self.home), "HARNESS_HOME": str(self.home)}), \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = harness.cmd_studio_routine(args)
        return code, json.loads(out.getvalue())

    def test_the_cli_refuses_an_unknown_routine_and_a_foreign_home(self):
        for action in ("install", "remove"):
            with self.subTest(action=action):
                self.assertEqual(self.cli(action, "drift-check"), (2, {"error": "unknown_routine"}))
                code, document = self.cli(action, "hook-liveness")
                self.assertEqual((code, document["error"]), (2, "launchd_refused"))
        self.real.assert_not_called()
        self.assertFalse(routines.agents_dir(self.home).exists())

    def test_the_defaults_refuse_an_unknown_routine_and_a_foreign_home(self):
        for change in (routines.install, routines.remove):
            with self.subTest(change=change.__name__):
                with self.assertRaises(routines.RoutineError) as unknown:
                    change(self.home, "drift-check")
                self.assertEqual(unknown.exception.code, "unknown_routine")
                with self.assertRaises(routines.RoutineError) as foreign:
                    change(self.home, "hook-liveness")
                self.assertEqual(foreign.exception.code, "launchd_refused")
        self.real.assert_not_called()
        self.assertFalse(routines.agents_dir(self.home).exists())


if __name__ == "__main__":
    unittest.main()
