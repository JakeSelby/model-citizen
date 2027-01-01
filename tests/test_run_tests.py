# SPDX-License-Identifier: MIT
"""The parallel test runner loses no test file, keeps its serial lane apart and fails loudly.

`scripts/run_tests.py` runs each test file in a process of its own. These checks hold it to
that: every file is scheduled exactly once, a file that asserts a time limit has declared the
serial lane, the serial lane starts only after the pool has drained, each lane starts its longest
file first, heavy files keep to their share of the pool, a long file run in parts runs each of its
tests once, a file that fails, crashes, hangs or runs nothing fails the run, and `--clone` runs the
HEAD commit in a temporary clone that it always removes.

Run: python3 -m unittest discover -s tests -p test_run_tests.py
"""
import importlib.util
import inspect
import io
import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parent.parent
TESTS = REPO / "tests"
TRACE_ENV = "RUN_TESTS_TRACE"
MARKER = "# test-lane" + ": serial (%s)"


def load_runner():
    spec = importlib.util.spec_from_file_location("run_tests_under_test",
                                                  str(REPO / "scripts" / "run_tests.py"))
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


runner = load_runner()

# What a time-limit assertion looks like in this suite: a CPU clock, a comparison of elapsed wall
# time against a bound, or a high-resolution clock read that a later comparison judges.
TIMING = re.compile(r"process_time|thread_time|assertLess(?:Equal)?\((?:time\.(?:monotonic|"
                    r"perf_counter|time)\(\) -|(?:self\.)?(?:elapsed|took|duration|seconds))"
                    r"|(?s:perf_counter\(\).*?assertLess)")


class SchedulingTests(unittest.TestCase):
    def test_every_test_file_is_scheduled_exactly_once(self):
        names = runner.discover(TESTS)
        pooled, serial = runner.plan(TESTS, names)
        scheduled = pooled + list(serial)
        self.assertEqual(len(scheduled), len(set(scheduled)))
        self.assertEqual(sorted(scheduled), sorted(path.name for path in TESTS.glob("test*.py")))
        self.assertIn(Path(__file__).name, scheduled)

    def test_the_slices_between_them_hold_every_file_exactly_once(self):
        names = runner.discover(TESTS)
        known = runner.read_durations(TESTS)
        for count in (1, 2, 5, 7):
            shares = [runner.sliced(names, known, index, count) for index in range(1, count + 1)]
            dealt = [name for share in shares for name in share]
            self.assertEqual(sorted(dealt), sorted(names), count)
            self.assertEqual(len(dealt), len(set(dealt)), count)

    def test_a_slice_does_not_depend_on_the_order_the_files_were_listed_in(self):
        names = runner.discover(TESTS)
        known = runner.read_durations(TESTS)
        self.assertEqual(runner.sliced(names, known, 2, 5),
                         runner.sliced(list(reversed(names)), known, 2, 5))

    def test_the_slices_hold_about_the_same_recorded_seconds(self):
        known = {"test_a.py": 90.0, "test_b.py": 60.0, "test_c.py": 40.0, "test_d.py": 30.0,
                 "test_e.py": 20.0, "test_f.py": 10.0}
        shares = [runner.sliced(known, known, index, 2) for index in (1, 2)]
        self.assertEqual(shares, [["test_a.py", "test_d.py", "test_f.py"],
                                  ["test_b.py", "test_c.py", "test_e.py"]])
        self.assertEqual([sum(known[name] for name in share) for share in shares], [130.0, 120.0])

    def test_a_file_with_no_recorded_time_is_still_dealt_to_one_slice(self):
        known = {"test_a.py": 50.0, "test_b.py": 10.0}
        names = ["test_a.py", "test_b.py", "test_new.py"]
        shares = [runner.sliced(names, known, index, 3) for index in (1, 2, 3)]
        self.assertEqual(sorted(name for share in shares for name in share), sorted(names))

    def test_files_with_no_seconds_to_tell_them_apart_are_dealt_out_evenly(self):
        names = ["test_a.py", "test_b.py", "test_c.py", "test_d.py", "test_e.py"]
        for known in ({}, dict.fromkeys(names, 0.0)):
            for order in (names, list(reversed(names))):
                self.assertEqual([runner.sliced(order, known, index, 2) for index in (1, 2)],
                                 [["test_a.py", "test_c.py", "test_e.py"],
                                  ["test_b.py", "test_d.py"]])

    def test_a_slice_that_would_rewrite_the_seconds_it_is_dealt_from_is_refused(self):
        errors = io.StringIO()
        with mock.patch("sys.stderr", errors), mock.patch("sys.stdout", io.StringIO()), \
                mock.patch.object(runner, "run", return_value=[]) as ran:
            self.assertEqual(runner.main(["--slice", "1/2", "--record-durations"]), 2)
        ran.assert_not_called()
        self.assertRegex(errors.getvalue(),
                         r"\A--slice and --record-durations .* same recorded durations\n\Z")

    def test_a_slice_that_is_not_one_of_the_shares_is_refused(self):
        self.assertEqual(runner.parse_slice("2/5"), (2, 5))
        for text in ("0/5", "6/5", "2", "2/0", "a/b", "-1/5", "2/5/1", " 2/5"):
            with self.assertRaises(runner.SliceError, msg=text):
                runner.parse_slice(text)
        errors = io.StringIO()
        with mock.patch("sys.stderr", errors):
            self.assertEqual(runner.main(["--slice", "6/5", "--list"]), 2)
        self.assertIn("--slice takes I/N", errors.getvalue())

    def test_the_listed_slices_cover_both_lanes_between_them(self):
        def listed(*arguments):
            shown = io.StringIO()
            with mock.patch("sys.stdout", shown):
                self.assertEqual(runner.main(["--list"] + list(arguments)), 0)
            return [line for line in shown.getvalue().splitlines()
                    if line.startswith(("pool ", "serial "))]

        whole = listed()
        shares = [listed("--slice", "%d/3" % index) for index in (1, 2, 3)]
        self.assertEqual(sorted(line for share in shares for line in share), sorted(whole))
        for share in shares:
            self.assertTrue(any(line.startswith("serial ") for line in share), share[-3:])
            self.assertTrue(any(line.startswith("pool ") for line in share))

    def test_it_looks_where_and_how_unittest_discovery_does(self):
        default = inspect.signature(unittest.TestLoader.discover).parameters["pattern"].default
        self.assertEqual(runner.PATTERN, default)
        # Discovery descends only into packages; the runner lists one folder, so there are none.
        self.assertEqual([path for path in TESTS.rglob("__init__.py")], [])
        nested = [path for path in TESTS.rglob("test*.py") if path.parent != TESTS]
        self.assertEqual(nested, [])

    def test_a_file_that_asserts_a_time_limit_has_declared_the_serial_lane(self):
        undeclared = []
        for path in sorted(TESTS.glob("test*.py")):
            if path.name == Path(__file__).name:
                continue
            text = path.read_text(encoding="utf-8")
            if TIMING.search(text) and runner.serial_reason(text, path.name) is None:
                undeclared.append(path.name)
        self.assertEqual(undeclared, [], "add '%s' under the file's header" % (
            MARKER % "asserts a wall-clock limit"))


class OrderTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.tests = Path(folder.name)

    def record(self, text):
        (self.tests / runner.DURATIONS).write_text(text, encoding="utf-8")

    def test_longest_first_ties_by_name_whatever_order_they_came_in(self):
        known = {"test_a.py": 1.0, "test_b.py": 30.0, "test_c.py": 9.5, "test_d.py": 9.5}
        for names in (sorted(known), sorted(known, reverse=True)):
            self.assertEqual(runner.longest_first(names, known),
                             ["test_b.py", "test_c.py", "test_d.py", "test_a.py"])

    def test_an_unrecorded_file_counts_as_the_median_and_keeps_name_order(self):
        # A mean would be pulled above test_mid.py by the one slow file.
        known = {"test_slow.py": 300.0, "test_mid.py": 4.0, "test_quick.py": 1.0}
        self.assertEqual(
            runner.longest_first(["test_quick.py", "test_new_b.py", "test_mid.py", "test_new_a.py",
                                  "test_slow.py"], known),
            ["test_slow.py", "test_mid.py", "test_new_a.py", "test_new_b.py", "test_quick.py"])

    def test_with_nothing_recorded_the_order_is_by_name(self):
        self.assertEqual(runner.read_durations(self.tests), {})
        self.assertEqual(runner.longest_first(["test_b.py", "test_a.py"], {}),
                         ["test_a.py", "test_b.py"])

    def test_each_lane_is_planned_longest_first(self):
        for name in ("test_a.py", "test_b.py", "test_y.py", "test_z.py"):
            marker = MARKER % "why" + "\n" if name > "test_m" else ""
            (self.tests / name).write_text(marker + "import os\n", encoding="utf-8")
        self.record("# header\ntest_a.py\t1.0\ntest_b.py\t2.0\ntest_y.py\t3\ntest_z.py\t4.5\n")
        pooled, serial = runner.plan(self.tests, runner.discover(self.tests))
        self.assertEqual((pooled, list(serial)),
                         (["test_b.py", "test_a.py"], ["test_z.py", "test_y.py"]))

    def test_a_malformed_or_repeated_line_stops_the_run_and_is_named(self):
        (self.tests / "test_a.py").write_text("import os\n", encoding="utf-8")
        for line in ("<<<<<<< HEAD", "test_a.py", "test_b.py\tnan", "test_b.py\t-1",
                     "test_a.py\t2.0"):
            self.record("test_a.py\t1.0\n%s\n" % line)
            with self.subTest(line=line), \
                    mock.patch.object(sys, "stderr", io.StringIO()) as stderr:
                self.assertEqual(runner.main(["--tests-dir", str(self.tests)]), 2)
                self.assertIn("%s line 2" % runner.DURATIONS, stderr.getvalue())

    def test_the_committed_durations_file_reads(self):
        # Not that it lists every file: a new one needs no entry, it takes the default.
        self.assertGreater(len(runner.read_durations(TESTS)), 0)


class MarkerTests(unittest.TestCase):
    def test_a_marker_names_the_serial_lane_and_its_reason(self):
        text = "# SPDX\n" + MARKER % "asserts a wall-clock limit" + "\nimport os\n"
        self.assertEqual(runner.serial_reason(text), "asserts a wall-clock limit")

    def test_a_file_without_a_marker_runs_in_the_pool(self):
        self.assertIsNone(runner.serial_reason("import os\n"))
        # Only a line of its own counts: prose that mentions the marker claims nothing.
        self.assertIsNone(runner.serial_reason('"""See ' + MARKER % "x" + '"""\n'))

    def test_a_marker_without_a_reason_or_with_another_lane_is_refused(self):
        for line in ("# test-lane" + ": serial", "# test-lane" + ": serial ()",
                     "# test-lane" + ": serial (  )", "# test-lane" + ": fast (why)",
                     "# test-lane" + ":serial (why)", MARKER % "why" + " trailing"):
            with self.subTest(line=line), self.assertRaises(runner.MarkerError):
                runner.serial_reason(line + "\n", "test_x.py")

    def test_two_markers_in_one_file_are_refused(self):
        with self.assertRaises(runner.MarkerError):
            runner.serial_reason(MARKER % "one" + "\n" + MARKER % "two" + "\n", "test_x.py")

    def test_a_bad_marker_stops_the_run_before_anything_starts(self):
        with tempfile.TemporaryDirectory() as tmp:
            tests = Path(tmp) / "tests"
            tests.mkdir()
            (tests / "test_bad.py").write_text("# test-lane" + ": later\n", encoding="utf-8")
            with mock.patch.object(sys, "stderr", io.StringIO()) as stderr:
                self.assertEqual(runner.main(["--tests-dir", str(tests)]), 2)
            self.assertIn("test_bad.py", stderr.getvalue())


class JudgeTests(unittest.TestCase):
    def judged(self, code, report, output="", **part):
        """`report` is what the job wrote of itself: tests run, tests skipped, all well or not."""
        return runner.judge("test_x.py", "pool", code, output, 0.0, report, **part)

    def test_a_clean_run_counts_its_tests_and_skips(self):
        outcome = self.judged(0, "4 1 1\n")
        self.assertEqual((outcome.passed, outcome.tests, outcome.skipped), (True, 4, 1))

    def test_a_failing_run_fails_and_still_counts(self):
        outcome = self.judged(1, "3 2 0\n")
        self.assertEqual((outcome.passed, outcome.tests, outcome.skipped, outcome.why),
                         (False, 3, 2, "exit 1"))
        # An exit handler can end the process with a status of its own.
        self.assertFalse(self.judged(0, "3 2 0\n").passed)

    def test_a_file_that_ran_nothing_fails_whatever_its_exit_status(self):
        for code in (0, 5):
            with self.subTest(code=code):
                outcome = self.judged(code, "0 0 1\n")
                self.assertEqual((outcome.passed, outcome.why), (False, "ran no tests"))

    def test_a_file_that_skips_itself_whole_passes_with_no_tests(self):
        outcome = self.judged(0, "0 1 1\n")
        self.assertEqual((outcome.passed, outcome.tests, outcome.skipped), (True, 0, 1))

    def test_no_report_is_a_crash_and_no_exit_status_is_a_timeout(self):
        self.assertEqual(self.judged(-9, "", "Killed\n").why, "exited -9 without a result")
        self.assertEqual(self.judged(None, "2 0 1\n").why, "timed out")
        # What the tests printed is no result, nor is a report cut short or of another shape.
        printed = "Ran 9 tests in 1s\n\nOK\n"
        self.assertEqual(self.judged(0, "2 0 1\n", printed).tests, 2)
        for report in ("", "2 0 1", "2 0", "2 0 1\n2 0 1\n", printed):
            with self.subTest(report=report):
                self.assertEqual(self.judged(0, report, printed).why, "exited 0 without a result")

    def test_a_part_that_runs_any_number_of_tests_but_its_own_fails(self):
        ran_two = "2 0 1\n"
        self.assertEqual(self.judged(0, ran_two, expected=2).why, "")
        for expected in (1, 3):
            with self.subTest(expected=expected):
                self.assertEqual(self.judged(0, ran_two, expected=expected).why,
                                 "ran 2 of its %d tests" % expected)
        # Only a class with a fixture can be skipped whole, which unittest counts as none run.
        skipped = "0 1 1\n"
        self.assertEqual(self.judged(0, skipped, expected=3, fixture=True).why, "")
        self.assertEqual(self.judged(0, skipped, expected=3).why, "ran 0 of its 3 tests")


def listed(*classes):
    """Tests as a listing gives them: (class, how many, has a fixture) in running order."""
    return [runner.Listed("test_x.%s.test_%d" % (group, number), "test_x." + group, fixed)
            for group, count, fixed in classes for number in range(count)]


class PartsTests(unittest.TestCase):
    def test_every_test_lands_in_one_part_in_its_running_order(self):
        tests = listed(("A", 5, False), ("B", 1, False), ("C", 4, True), ("D", 3, False))
        divided = runner.parts(tests, lambda group: 100.0, target=60.0)
        self.assertEqual([item for part in divided for item in part], tests)
        self.assertGreater(len(divided), 3)

    def test_a_class_is_divided_by_its_seconds_and_small_ones_share_a_part(self):
        tests = listed(("A", 4, False), ("B", 2, False), ("C", 2, False))
        seconds = {"test_x.A": 120.0, "test_x.B": 10.0, "test_x.C": 10.0}
        divided = runner.parts(tests, seconds.__getitem__, target=60.0)
        self.assertEqual([[item.test.split(".", 1)[1] for item in part] for part in divided],
                         [["A.test_0", "A.test_1"], ["A.test_2", "A.test_3"],
                          ["B.test_0", "B.test_1", "C.test_0", "C.test_1"]])

    def test_a_class_with_a_fixture_is_one_part_alone_however_long(self):
        tests = listed(("A", 2, False), ("B", 6, True), ("C", 2, True), ("D", 2, False))
        seconds = {"test_x.A": 2.0, "test_x.B": 900.0, "test_x.C": 1.0, "test_x.D": 2.0}
        divided = runner.parts(tests, seconds.__getitem__, target=60.0)
        self.assertEqual([sorted({item.group[-1] for item in part}) for part in divided],
                         [["A"], ["B"], ["C"], ["D"]])
        self.assertEqual([len(part) for part in divided], [2, 6, 2, 2])

    def test_one_test_longer_than_the_target_is_a_part_of_its_own(self):
        tests = listed(("A", 3, False))
        divided = runner.parts(tests, lambda group: 600.0, target=60.0)
        self.assertEqual([len(part) for part in divided], [1, 1, 1])


PASSING = """
import os, unittest
class T(unittest.TestCase):
    def test_one(self):
        with open(os.environ[%(env)r], "a") as trace:
            trace.write("ran %(name)s\\n")
    def test_two(self):
        pass
"""

# Each waits to see the other's start, so the pair passes only when both run at once.
PAIRED = """
import os, time, unittest
class T(unittest.TestCase):
    def test_meets_its_partner(self):
        path = os.environ[%(env)r]
        with open(path, "a") as trace:
            trace.write("start %(name)s\\n")
        deadline = time.monotonic() + 60
        while "start %(partner)s\\n" not in open(path).read():
            self.assertLess(time.monotonic(), deadline, "the partner never started")
            time.sleep(0.02)
        with open(path, "a") as trace:
            trace.write("end %(name)s\\n")
"""

ALONE = """%(marker)s
import os, unittest
class T(unittest.TestCase):
    def test_alone(self):
        with open(os.environ[%(env)r], "a") as trace:
            trace.write("start %(name)s\\nend %(name)s\\n")
"""

# Holds its place for a moment, so a second heavy file would be seen starting inside it.
HELD = """
import os, time, unittest
class T(unittest.TestCase):
    def test_holds(self):
        path = os.environ[%(env)r]
        with open(path, "a") as trace:
            trace.write("start %(name)s\\n")
        time.sleep(0.6)
        with open(path, "a") as trace:
            trace.write("end %(name)s\\n")
"""

# Two plain classes and one whose fixture every one of its tests reads.
LONG = """
import os, unittest
def note(text):
    with open(os.environ[%(env)r], "a") as trace:
        trace.write(text + "\\n")
class Alpha(unittest.TestCase):
    def test_1(self): note("ran " + self.id())
    def test_2(self): note("ran " + self.id())
    def test_3(self): note("ran " + self.id())
    def test_4(self): note("ran " + self.id())
class Shared(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        note("fixture")
        cls.made = True
    def test_1(self): note("ran " + self.id()); self.assertTrue(self.made)
    def test_2(self): note("ran " + self.id()); self.assertTrue(self.made)
    def test_3(self): note("ran " + self.id()); self.assertTrue(self.made)
class Zeta(unittest.TestCase):
    def test_1(self): note("ran " + self.id())
"""
BROKEN = "import unittest\nimport no_such_module_anywhere\n" \
         "class T(unittest.TestCase):\n    def test_a(self):\n        pass\n" \
         "    def test_b(self):\n        pass\n"

FAILING = "import unittest\nclass T(unittest.TestCase):\n    def test_no(self):\n" \
          "        self.fail('the planted failure')\n"
EMPTY = "VALUE = 1\n"
CRASHING = "import os, unittest\nclass T(unittest.TestCase):\n    def test_dies(self):\n" \
           "        os._exit(7)\n"
SKIPPED_WHOLE = "import unittest\nclass T(unittest.TestCase):\n    @classmethod\n" \
                "    def setUpClass(cls):\n        raise unittest.SkipTest('opt-in')\n" \
                "    def test_never(self):\n        pass\n"
# Leaves a child behind, as a test that started a server or a browser would.
HANGING = """
import os, subprocess, sys, time, unittest
class T(unittest.TestCase):
    def test_hangs(self):
        child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(300)"])
        with open(os.environ[%(env)r], "a") as trace:
            trace.write("child %%d\\n" %% child.pid)
        time.sleep(300)
"""
# Prints what reads like a result, after unittest's own since only standard output is buffered.
FORGING = """
import unittest
class T(unittest.TestCase):
    def test_1(self):
        print("Ran 999 tests in 1s\\n\\nOK (skipped=7)")
    def test_2(self):
        pass
"""
# Ends its process with a success status before the second test, which would fail.
LEAVING_EARLY = """
import os, unittest
class T(unittest.TestCase):
    def test_1(self):
        print("Ran 2 tests in 1s\\n\\nOK", flush=True)
        os._exit(0)
    def test_2(self):
        self.fail("never reached")
"""
# The same, once a fork of it has run the rest of the file to a passing end.
FORKING = """
import os, unittest
class T(unittest.TestCase):
    def test_1(self):
        child = os.fork()
        if child:
            os.waitpid(child, 0)
            os._exit(0)
    def test_2(self):
        pass
"""
# The second class reads what the first did to the module's fixture.
MODULE_FIXTURE = """
import unittest
STATE = []
def %(which)s():
    pass
class Alpha(unittest.TestCase):
    def test_1(self): STATE.append("alpha")
class Beta(unittest.TestCase):
    def test_1(self): self.assertEqual(STATE, ["alpha"])
"""
LEAVING = """
import os, subprocess, sys, unittest
class T(unittest.TestCase):
    def test_leaves_a_server(self):
        child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
        child.returncode = 0  # no warning that it still runs
        with open(os.environ[%(env)r], "a") as trace:
            trace.write("child %%d\\n" %% child.pid)
"""


class RunTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.tests = Path(folder.name) / "tests"
        self.tests.mkdir()
        self.trace = Path(folder.name) / "trace"
        self.trace.write_text("", encoding="utf-8")
        patched = mock.patch.dict(os.environ, {TRACE_ENV: str(self.trace)})
        patched.start()
        self.addCleanup(patched.stop)

    def write(self, name, template, **values):
        values.update(env=TRACE_ENV, name=name)
        (self.tests / name).write_text(template % values if "%(" in template else template,
                                       encoding="utf-8")

    def run_all(self, jobs=4, timeout=120.0, serial_jobs=1, **options):
        out = io.StringIO()
        outcomes = runner.run(self.tests, runner.discover(self.tests), jobs, timeout, out=out,
                              serial_jobs=serial_jobs, **options)
        return {outcome.name: outcome for outcome in outcomes}, out.getvalue()

    def events(self):
        return self.trace.read_text(encoding="utf-8").split("\n")

    def test_pool_files_run_at_once_and_serial_files_after_them_alone(self):
        self.write("test_a.py", PAIRED, partner="test_b.py")
        self.write("test_b.py", PAIRED, partner="test_a.py")
        self.write("test_y.py", ALONE, marker=MARKER % "needs the machine")
        self.write("test_z.py", ALONE, marker=MARKER % "needs the machine")
        outcomes, _printed = self.run_all()
        self.assertEqual({name: outcome.passed for name, outcome in outcomes.items()},
                         dict.fromkeys(("test_a.py", "test_b.py", "test_y.py", "test_z.py"), True))
        self.assertEqual({name: outcome.lane for name, outcome in outcomes.items()},
                         {"test_a.py": "pool", "test_b.py": "pool",
                          "test_y.py": "serial", "test_z.py": "serial"})
        events = self.events()
        drained = max(events.index("end test_a.py"), events.index("end test_b.py"))
        self.assertGreater(events.index("start test_y.py"), drained)
        # Nothing starts between a serial file's start and its end.
        self.assertEqual(events[events.index("start test_y.py") + 1], "end test_y.py")
        self.assertEqual(events[events.index("start test_z.py") + 1], "end test_z.py")

    def test_a_wider_serial_lane_runs_files_at_once_still_after_the_pool(self):
        self.write("test_a.py", PAIRED, partner="test_b.py")
        self.write("test_b.py", PAIRED, partner="test_a.py")
        marker = MARKER % "needs the machine"
        self.write("test_y.py", marker + PAIRED, partner="test_z.py")
        self.write("test_z.py", marker + PAIRED, partner="test_y.py")
        outcomes, _printed = self.run_all(serial_jobs=2)
        self.assertEqual({name: (outcome.passed, outcome.lane)
                          for name, outcome in outcomes.items()},
                         {"test_a.py": (True, "pool"), "test_b.py": (True, "pool"),
                          "test_y.py": (True, "serial"), "test_z.py": (True, "serial")})
        events = self.events()
        self.assertGreater(min(events.index("start test_y.py"), events.index("start test_z.py")),
                           max(events.index("end test_a.py"), events.index("end test_b.py")))

    def heavy_and_light(self, template, **values):
        """Three files recorded as heavy and one as quick, none long enough to run in parts."""
        for name in ("test_h1.py", "test_h2.py", "test_h3.py", "test_light.py"):
            self.write(name, template, **values.get(name, {}))
        (self.tests / runner.DURATIONS).write_text(
            "test_h1.py\t%(heavy).1f\ntest_h2.py\t%(heavy).1f\ntest_h3.py\t%(heavy).1f\n"
            "test_light.py\t%(light).1f\n" % {"heavy": runner.HEAVY_OVER + 1,
                                              "light": runner.HEAVY_OVER}, encoding="utf-8")

    def test_heavy_files_keep_to_their_share_while_others_run_beside_them(self):
        self.heavy_and_light(HELD)
        outcomes, _printed = self.run_all(jobs=4, heavy_jobs=1)
        self.assertEqual({outcome.passed for outcome in outcomes.values()}, {True})
        self.assertEqual({outcome.lane for outcome in outcomes.values()}, {"pool"})
        events = [event for event in self.events() if event and "light" not in event]
        # One at a time: each heavy file ends before the next starts.
        self.assertEqual([event.split()[0] for event in events], ["start", "end"] * 3)
        # And the pool is not held to that: the quick file started beside the first heavy one.
        everything = self.events()
        first_end = min(index for index, event in enumerate(everything)
                        if event.startswith("end test_h"))
        self.assertLess(everything.index("start test_light.py"), first_end)

    def test_a_wider_heavy_share_runs_heavy_files_at_once(self):
        self.heavy_and_light(PAIRED, **{"test_h1.py": {"partner": "test_h2.py"},
                                        "test_h2.py": {"partner": "test_h3.py"},
                                        "test_h3.py": {"partner": "test_h1.py"},
                                        "test_light.py": {"partner": "test_h1.py"}})
        outcomes, _printed = self.run_all(jobs=4, heavy_jobs=3)
        self.assertEqual({outcome.passed for outcome in outcomes.values()}, {True})

    def long_file(self, seconds="400.0"):
        self.write("test_long.py", LONG)
        self.write("test_ok.py", PASSING)
        (self.tests / runner.DURATIONS).write_text(
            "test_long.py\t%s\ntest_ok.py\t1.0\n" % seconds, encoding="utf-8")

    def test_a_long_file_runs_in_parts_and_each_test_once(self):
        self.long_file()
        outcomes, _printed = self.run_all()
        parts = sorted(name for name in outcomes if name.startswith("test_long.py"))
        # 50 seconds a test: Alpha one by one, Shared whole behind its fixture, Zeta alone.
        self.assertEqual(parts, ["test_long.py[%d/6]" % number for number in range(1, 7)])
        self.assertEqual({outcomes[name].file for name in parts}, {"test_long.py"})
        self.assertEqual({outcome.why for outcome in outcomes.values()}, {""})
        self.assertEqual(sum(outcomes[name].tests for name in parts), 8)
        self.assertEqual(sorted(outcomes[name].tests for name in parts), [1, 1, 1, 1, 1, 3])
        ran = sorted(event for event in self.events() if event.startswith("ran test_long"))
        self.assertEqual(ran, sorted("ran test_long.%s.test_%d" % (group, number)
                                     for group, count in (("Alpha", 4), ("Shared", 3), ("Zeta", 1))
                                     for number in range(1, count + 1)))
        self.assertEqual(self.events().count("fixture"), 1)

    def test_a_file_under_the_limit_or_told_whole_is_one_job(self):
        self.long_file(seconds="%.1f" % runner.SHARD_OVER)
        outcomes, _printed = self.run_all()
        self.assertEqual(sorted(outcomes), ["test_long.py", "test_ok.py"])
        self.long_file()
        outcomes, _printed = self.run_all(shard=False)
        self.assertEqual(sorted(outcomes), ["test_long.py", "test_ok.py"])
        self.assertEqual((outcomes["test_long.py"].tests, outcomes["test_long.py"].file), (8, ""))

    def test_a_long_file_that_does_not_load_runs_whole_and_fails_as_itself(self):
        self.write("test_broken.py", BROKEN)
        (self.tests / runner.DURATIONS).write_text("test_broken.py\t400.0\n", encoding="utf-8")
        self.assertIsNone(runner.list_tests(self.tests, "test_broken.py"))
        outcomes, printed = self.run_all()
        self.assertEqual({name: outcome.why for name, outcome in outcomes.items()},
                         {"test_broken.py": "exit 1"})
        self.assertIn("no_such_module_anywhere", printed)

    def test_a_long_file_with_a_module_fixture_runs_whole(self):
        for which in ("setUpModule", "tearDownModule"):
            with self.subTest(which=which):
                self.write("test_shared.py", MODULE_FIXTURE, which=which)
                (self.tests / runner.DURATIONS).write_text("test_shared.py\t400.0\n",
                                                           encoding="utf-8")
                outcomes, printed = self.run_all()
                self.assertEqual({name: (outcome.why, outcome.tests)
                                  for name, outcome in outcomes.items()},
                                 {"test_shared.py": ("", 2)}, printed)

    def test_a_result_a_test_prints_is_not_taken_for_the_files(self):
        self.write("test_forges.py", FORGING)
        outcomes, _printed = self.run_all()
        outcome = outcomes["test_forges.py"]
        self.assertIn("Ran 999 tests", outcome.output)
        self.assertEqual((outcome.why, outcome.tests, outcome.skipped), ("", 2, 0))
        (self.tests / runner.DURATIONS).write_text("test_forges.py\t400.0\n", encoding="utf-8")
        outcomes, _printed = self.run_all()
        self.assertEqual({name: (outcome.why, outcome.tests) for name, outcome in outcomes.items()},
                         {"test_forges.py[1/2]": ("", 1), "test_forges.py[2/2]": ("", 1)})

    def test_a_file_that_ends_itself_early_fails_whatever_it_printed(self):
        self.write("test_leaves.py", LEAVING_EARLY)
        self.write("test_forks.py", FORKING)
        outcomes, _printed = self.run_all()
        self.assertEqual({outcome.why for outcome in outcomes.values()},
                         {"exited 0 without a result"})
        self.assertIn("Ran 2 tests", outcomes["test_leaves.py"].output)

    def test_a_part_that_loses_a_test_fails_the_run(self):
        self.long_file()
        tests = runner.list_tests(self.tests, "test_long.py")
        self.assertEqual(len(tests), 8)
        ghost = runner.Listed("test_long.Alpha.test_gone", "test_long.Alpha", False)
        job = runner.Job("test_long.py[1/1]", "test_long.py", "pool", False, 1.0,
                         tuple(tests[:2]) + (ghost,))
        outcome = runner.run_file(self.tests, job.name, "pool", 120.0, job=job)
        self.assertEqual((outcome.passed, outcome.why), (False, "ran 2 of its 3 tests"))

    def test_a_file_in_parts_is_recorded_by_class_and_summed_for_the_order(self):
        self.long_file()
        with mock.patch.object(sys, "stdout", io.StringIO()) as stdout:
            self.assertEqual(runner.main(["--tests-dir", str(self.tests),
                                          "--record-durations"]), 0)
        self.assertIn("Ran 10 tests (0 skipped) in 2 files", stdout.getvalue())
        self.assertIn("1 of the files ran in 6 parts", stdout.getvalue())
        recorded = runner.read_durations(self.tests)
        self.assertEqual(sorted(recorded), [
            "test_long.py::test_long.Alpha", "test_long.py::test_long.Shared",
            "test_long.py::test_long.Zeta", "test_ok.py"])
        self.assertEqual(sorted(runner.file_seconds(recorded)), ["test_long.py", "test_ok.py"])
        # Now far under the limit, it is one job again and recorded as one line.
        with mock.patch.object(sys, "stdout", io.StringIO()):
            self.assertEqual(runner.main(["--tests-dir", str(self.tests),
                                          "--record-durations"]), 0)
        self.assertEqual(sorted(runner.read_durations(self.tests)), ["test_long.py", "test_ok.py"])

    def test_files_start_longest_first(self):
        for name in ("test_a.py", "test_b.py", "test_c.py"):
            self.write(name, PASSING)
        (self.tests / runner.DURATIONS).write_text(
            "test_a.py\t2.0\ntest_b.py\t1.0\ntest_c.py\t3.0\n", encoding="utf-8")
        self.run_all(jobs=1)
        self.assertEqual([event for event in self.events() if event],
                         ["ran test_c.py", "ran test_a.py", "ran test_b.py"])

    def test_durations_are_written_only_when_asked_and_only_for_files_that_passed(self):
        self.write("test_ok.py", PASSING)
        self.write("test_fails.py", FAILING)
        self.write("test_other.py", PASSING)
        record = self.tests / runner.DURATIONS
        before = "".join("%s\t%s\n" % row for row in (
            ("test_fails.py", "50.0"), ("test_gone.py", "9.0"), ("test_ok.py", "60.0"),
            ("test_other.py", "7.0")))
        record.write_text(before, encoding="utf-8")
        command = ["--tests-dir", str(self.tests), "test_ok.py", "test_fails.py"]
        with mock.patch.object(sys, "stdout", io.StringIO()):
            self.assertEqual(runner.main(command), 1)
            self.assertEqual(record.read_text(encoding="utf-8"), before)
            self.assertEqual(runner.main(command + ["--record-durations"]), 1)
        text = record.read_text(encoding="utf-8")
        self.assertTrue(text.startswith(runner.DURATIONS_HEADER))
        rows = text[len(runner.DURATIONS_HEADER):].splitlines()
        self.assertEqual([row.split("\t")[0] for row in rows],
                         ["test_fails.py", "test_ok.py", "test_other.py"])
        recorded = runner.read_durations(self.tests)
        self.assertEqual((recorded["test_fails.py"], recorded["test_other.py"]), (50.0, 7.0))
        self.assertLess(recorded["test_ok.py"], 60.0)

    def test_a_run_without_the_flag_creates_no_durations_file(self):
        self.write("test_ok.py", PASSING)
        with mock.patch.object(sys, "stdout", io.StringIO()):
            self.assertEqual(runner.main(["--tests-dir", str(self.tests)]), 0)
        self.assertFalse((self.tests / runner.DURATIONS).exists())

    def test_each_kind_of_bad_file_fails_and_good_ones_are_counted(self):
        self.write("test_ok.py", PASSING)
        self.write("test_fails.py", FAILING)
        self.write("test_empty.py", EMPTY)
        self.write("test_crashes.py", CRASHING)
        self.write("test_skipped.py", SKIPPED_WHOLE)
        outcomes, printed = self.run_all()
        self.assertEqual({name: outcome.why for name, outcome in outcomes.items()}, {
            "test_ok.py": "", "test_skipped.py": "", "test_fails.py": "exit 1",
            "test_empty.py": "ran no tests", "test_crashes.py": "exited 7 without a result"})
        self.assertEqual((outcomes["test_ok.py"].tests, outcomes["test_skipped.py"].skipped),
                         (2, 1))
        # One line per file; the whole output only for a file that failed.
        self.assertIn("the planted failure", printed)
        self.assertEqual(len([line for line in printed.split("\n")
                              if line.startswith(("ok ", "FAIL "))]), 5)
        self.assertNotIn("test_two", printed)

    def test_a_file_past_its_time_limit_fails_and_leaves_no_process(self):
        self.write("test_hangs.py", HANGING)
        outcomes, _printed = self.run_all(timeout=8.0)
        self.assertEqual(outcomes["test_hangs.py"].why, "timed out")
        self.assert_child_ended()

    def assert_child_ended(self, seconds=30):
        child = int([event for event in self.events() if event.startswith("child ")][0].split()[1])
        deadline = time.monotonic() + seconds
        while True:
            try:
                os.kill(child, 0)
            except ProcessLookupError:
                break
            if time.monotonic() > deadline:
                os.kill(child, signal.SIGKILL)
                self.fail("the file's child process %d was left running" % child)
            time.sleep(0.05)

    def test_what_a_file_that_passed_left_running_is_ended_with_it(self):
        self.write("test_leaves.py", LEAVING)
        outcomes, printed = self.run_all()
        self.assertEqual(outcomes["test_leaves.py"].why, "", printed)
        self.assert_child_ended(seconds=5)

    def test_an_interrupt_ends_a_process_that_was_only_being_started(self):
        self.write("test_hangs.py", HANGING)
        real, main_thread = subprocess.Popen, threading.main_thread().ident

        def slow_start(*arguments, **options):
            # The interrupt lands, and the run has time to act on it, before the process exists.
            time.sleep(0.2)
            signal.pthread_kill(main_thread, signal.SIGINT)
            time.sleep(0.5)
            return real(*arguments, **options)

        out = io.StringIO()
        previous = signal.signal(signal.SIGINT, signal.default_int_handler)
        try:
            with mock.patch.object(runner.subprocess, "Popen", side_effect=slow_start), \
                    self.assertRaises(KeyboardInterrupt):
                runner.run(self.tests, ["test_hangs.py"], 1, 8.0, out=out)
        finally:
            signal.signal(signal.SIGINT, previous)
        # Ended by the interrupt; missed by it, the process would have run to its time limit.
        self.assertIn("exited -9 without a result", out.getvalue())

    def test_nothing_starts_once_the_run_is_stopped(self):
        running = runner.Running()
        running.stop()
        with mock.patch.object(runner.subprocess, "Popen") as started, \
                self.assertRaises(runner.Stopped):
            running.start(["true"])
        started.assert_not_called()

    def test_a_run_of_no_test_file_fails_and_a_list_of_none_does_not(self):
        with mock.patch.object(sys, "stdout", io.StringIO()) as stdout:
            self.assertEqual(runner.main(["--tests-dir", str(self.tests), "--record-durations"]), 1)
            self.assertIn("FAILED: no test file ran in", stdout.getvalue())
            self.assertNotIn("\nOK", stdout.getvalue())
            self.assertEqual(runner.main(["--tests-dir", str(self.tests), "--list"]), 0)
        self.assertFalse((self.tests / runner.DURATIONS).exists())

    def test_a_path_in_another_folder_is_refused_not_taken_for_a_file_here(self):
        self.write("test_ok.py", PASSING)
        other = self.tests.parent / "other" / "tests"
        other.mkdir(parents=True)
        (other / "test_ok.py").write_text(FAILING, encoding="utf-8")
        command = ["--tests-dir", str(self.tests)]
        with mock.patch.object(sys, "stdout", io.StringIO()), \
                mock.patch.object(sys, "stderr", io.StringIO()) as stderr:
            self.assertEqual(runner.main(command + [str(other / "test_ok.py")]), 2)
            self.assertIn(str(other / "test_ok.py"), stderr.getvalue())
            self.assertEqual(self.events(), [""])
            # A bare name is a file of the folder in use, and so is any path that leads there.
            self.assertEqual(runner.main(command + ["test_ok.py"]), 0)
            self.assertEqual(runner.main(
                command + [str(other / ".." / ".." / "tests" / "test_ok.py")]), 0)

    def test_the_rerun_command_names_the_folder_only_when_it_is_not_the_default(self):
        failed = [runner.Outcome("test_a.py", "pool", False, 1, 0, 0.0, "exit 1", "")]
        away = runner.summary(failed, 1, 0.0, Path("/some where/tests"))
        self.assertIn("run_tests.py --tests-dir '/some where/tests' '/some where/tests/test_a.py'",
                      away)
        self.assertNotIn("--tests-dir", runner.summary(failed, 1, 0.0, TESTS))

    def test_the_command_line_sums_the_tests_names_the_failures_and_exits_one(self):
        self.write("test_ok.py", PASSING)
        self.write("test_alone.py", ALONE, marker=MARKER % "needs the machine")
        self.write("test_fails.py", FAILING)
        with mock.patch.object(sys, "stdout", io.StringIO()) as stdout:
            status = runner.main(["--tests-dir", str(self.tests), "--jobs", "2",
                                  "--heavy-jobs", "1", "--serial-jobs", "3"])
        printed = stdout.getvalue()
        self.assertEqual(status, 1)
        self.assertRegex(printed, r"Ran 4 tests \(0 skipped\) in 3 files in \d+m\d\ds: "
                                  r"2 in a pool of 2 with 1 heavy at a time, 1 serial, "
                                  r"3 at a time\n")
        self.assertIn("FAILED: 1 file\n  test_fails.py (exit 1)\n", printed)
        if runner.busy_cores() is not None:
            self.assertRegex(printed, r"\nOther work held \d+ of \d+ cores at the start and \d+ "
                                      r"at the end\n")
        self.assertRegex(printed, r"Rerun them: python3 scripts/run_tests.py --tests-dir \S+ "
                                  r"\S*test_fails\.py\n")

    def test_named_files_alone_run_and_a_green_run_exits_zero(self):
        self.write("test_ok.py", PASSING)
        self.write("test_fails.py", FAILING)
        with mock.patch.object(sys, "stdout", io.StringIO()) as stdout:
            status = runner.main(["--tests-dir", str(self.tests),
                                  str(self.tests / "test_ok.py")])
        self.assertEqual(status, 0)
        self.assertIn("Ran 2 tests (0 skipped) in 1 files", stdout.getvalue())
        self.assertTrue(stdout.getvalue().rstrip().endswith("OK"))
        with mock.patch.object(sys, "stderr", io.StringIO()):
            self.assertEqual(runner.main(["--tests-dir", str(self.tests), "test_absent.py"]), 2)
            self.assertEqual(runner.main(["--tests-dir", str(self.tests), "--serial-jobs", "0"]), 2)
            self.assertEqual(runner.main(["--tests-dir", str(self.tests), "--heavy-jobs", "0"]), 2)

    def test_list_prints_the_lanes_and_runs_nothing(self):
        self.write("test_ok.py", PASSING)
        self.write("test_alone.py", ALONE, marker=MARKER % "needs the machine")
        with mock.patch.object(sys, "stdout", io.StringIO()) as stdout:
            self.assertEqual(runner.main(["--tests-dir", str(self.tests), "--list"]), 0)
        self.assertEqual(stdout.getvalue(), "pool    test_ok.py\n"
                                            "serial  test_alone.py  (needs the machine)\n")
        self.assertEqual(self.trace.read_text(encoding="utf-8"), "")


# Says where it ran, so a test can tell a clone from the checkout.
WHERE = """
import os, unittest
class T(unittest.TestCase):
    def test_where(self):
        with open(os.environ[%(env)r], "a") as trace:
            trace.write("cwd " + os.getcwd() + "\\n" + "file " + os.path.abspath(__file__) + "\\n")
"""
RAISING = """
import unittest
def helper():
    raise RuntimeError("the planted error")
class T(unittest.TestCase):
    def test_raises(self):
        helper()
"""
# Leaves a folder nothing can be removed from, in the checkout it runs in.
LOCKING = """
import os, unittest
class T(unittest.TestCase):
    def test_locks(self):
        os.makedirs("locked/inner")
        open("locked/inner/file", "w").close()
        os.chmod("locked/inner", 0o500)
        os.chmod("locked", 0o500)
"""
WAITING = """
import os, time, unittest
class T(unittest.TestCase):
    def test_waits(self):
        with open(os.environ[%(env)r], "a") as trace:
            trace.write("cwd " + os.getcwd() + "\\npid %%d\\n" %% os.getpid())
        time.sleep(300)
"""


class LoadTests(unittest.TestCase):
    def test_the_heavy_share_is_four_sevenths_of_the_pool_to_the_nearest(self):
        self.assertEqual([runner.default_heavy_jobs(jobs) for jobs in (1, 2, 3, 4, 11, 14)],
                         [1, 1, 2, 2, 6, 8])

    def test_a_look_at_the_machine_counts_work_and_not_itself(self):
        looked = runner.busy_cores()
        if looked is not None:
            self.assertGreaterEqual(looked, 0)
        listing = subprocess.CompletedProcess([], 0, stdout="R\nS\nR+\nSs\nR\n")
        with mock.patch.object(runner.subprocess, "run", return_value=listing):
            self.assertEqual(runner.busy_cores(), 2)
        with mock.patch.object(runner.subprocess, "run", side_effect=OSError("no ps")):
            self.assertIsNone(runner.busy_cores())

    def test_the_load_is_never_more_than_the_cores_there_are(self):
        listing = subprocess.CompletedProcess([], 0, stdout="R\n" * 24)
        with mock.patch.object(runner.subprocess, "run", return_value=listing), \
                mock.patch.object(runner.os, "cpu_count", return_value=8):
            self.assertEqual(runner.busy_cores(), 8)

    def test_the_pool_gives_up_a_worker_for_each_core_the_load_holds(self):
        self.assertEqual(runner.jobs_under_load(14, 0), 14)
        self.assertEqual(runner.jobs_under_load(14, 5), 9)
        self.assertEqual(runner.jobs_under_load(14, None), 14)

    def test_the_pool_never_falls_under_two_nor_rises_to_get_there(self):
        self.assertEqual(runner.jobs_under_load(14, 40), 2)
        self.assertEqual(runner.jobs_under_load(1, 40), 1)

    def test_only_the_default_pool_is_lowered_and_the_run_says_so(self):
        with tempfile.TemporaryDirectory() as directory:
            tests = Path(directory) / "tests"
            tests.mkdir()
            (tests / "test_ok.py").write_text(
                "import unittest\n\n\nclass T(unittest.TestCase):\n    def test_a(self):\n"
                "        pass\n")
            cores = runner.default_jobs()
            for argv, lowered in (([], cores > 2), (["--jobs", str(cores)], False)):
                with mock.patch.object(runner, "busy_cores", return_value=cores - 2), \
                        mock.patch.object(sys, "stdout", io.StringIO()) as stdout:
                    status = runner.main(["--tests-dir", str(tests)] + argv)
                printed = stdout.getvalue()
                self.assertEqual(status, 0, printed)
                self.assertEqual("pool lowered from %d to 2: other work holds" % cores
                                 in printed, lowered, printed)
                self.assertIn("in a pool of %d with" % (2 if lowered else cores), printed)


class BytecodeTests(unittest.TestCase):
    """A run compiles the tree once before its tests start, and its test processes write none."""

    PROBE = (
        "import importlib, importlib.util, os, sys, unittest\nimport helper\n\n\n"
        "class T(unittest.TestCase):\n"
        "    def test_a(self):\n"
        "        cached = importlib.util.cache_from_source(helper.__file__)\n"
        "        self.assertTrue(os.path.exists(cached), 'the helper was not compiled')\n"
        "        self.assertIsNone(sys.pycache_prefix)\n"
        "        self.assertTrue(sys.dont_write_bytecode)\n"
        "        here = os.path.dirname(os.path.abspath(__file__))\n"
        "        with open(os.path.join(here, 'late.py'), 'w') as late:\n"
        "            late.write('VALUE = 2\\n')\n"
        "        importlib.invalidate_caches()\n"
        "        import late\n"
        "        self.assertFalse(os.path.exists(importlib.util.cache_from_source(late.__file__)),\n"
        "                         'a test process wrote bytecode')\n")

    def _suite(self, directory):
        tests = Path(directory) / "tests"
        tests.mkdir()
        (tests / "helper.py").write_text("VALUE = 1\n")
        (tests / "test_probe.py").write_text(self.PROBE)
        (tests / "broken.py").write_text("def (:\n")  # left for whatever imports it to report
        return tests

    def test_a_test_finds_bytecode_compiled_before_it_started_and_writes_none(self):
        with tempfile.TemporaryDirectory() as directory:
            tests = self._suite(directory)
            with mock.patch.object(sys, "stdout", io.StringIO()) as stdout:
                status = runner.main(["--tests-dir", str(tests), "--jobs", "1"])
            self.assertEqual(status, 0, stdout.getvalue())
            self.assertEqual(sorted(path.name.split(".")[0] for path in tests.rglob("*.pyc")),
                             ["helper", "test_probe"])

    def test_a_cache_folder_named_by_the_host_is_not_used_for_the_compile(self):
        with tempfile.TemporaryDirectory() as directory, tempfile.TemporaryDirectory() as elsewhere:
            tests = self._suite(directory)
            with mock.patch.dict(os.environ, {"PYTHONPYCACHEPREFIX": elsewhere,
                                              "PYTHONDONTWRITEBYTECODE": "1"}):
                runner.compile_once(tests)
            self.assertEqual(os.listdir(elsewhere), [])
            self.assertEqual(sorted(path.name.split(".")[0] for path in tests.rglob("*.pyc")),
                             ["helper", "test_probe"])

    def test_only_what_a_run_imports_is_compiled(self):
        with tempfile.TemporaryDirectory() as directory:
            tests = self._suite(directory)
            for folder in ("lib/package", "policy/hooks", "scripts", "primitives/skills/one/scripts",
                           "tests/fixtures"):
                (Path(directory) / folder).mkdir(parents=True)
                (Path(directory) / folder / "module.py").write_text("VALUE = 1\n")
            runner.compile_once(tests)
            compiled = sorted(str(path.parent.parent.relative_to(directory))
                              for path in Path(directory).rglob("*.pyc"))
            self.assertEqual(compiled, ["lib/package", "policy/hooks", "scripts", "tests", "tests"])

    def test_a_clone_run_compiles_the_clone_and_leaves_the_checkout_as_it_was(self):
        with tempfile.TemporaryDirectory() as directory:
            repo = Path(directory) / "repo"
            repo.mkdir()
            self._suite(repo)

            def git(*arguments):
                subprocess.run(["git", "-C", str(repo)] + list(arguments), check=True,
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            git("init", "-q", "-b", "main")
            git("config", "user.name", "Test")
            git("config", "user.email", "test" + "@" + "example.invalid")
            git("add", "-A")
            git("commit", "-qm", "work")
            with mock.patch.object(sys, "stdout", io.StringIO()) as stdout:
                status = runner.main(["--tests-dir", str(repo / "tests"), "--jobs", "1", "--clone"])
            self.assertEqual(status, 0, stdout.getvalue())
            self.assertEqual(sorted(path.name for path in repo.rglob("*.pyc")), [])
            self.assertEqual(sorted(path.name for path in repo.rglob("late.py")), [])


class IdentityTests(unittest.TestCase):
    """A test process is handed no Git identity, as on a hosted runner."""

    def test_a_test_sees_neither_the_hosts_identity_nor_one_git_makes_up(self):
        probe = (
            "import os, subprocess, unittest\n\n\nclass T(unittest.TestCase):\n"
            "    def test_a(self):\n"
            "        self.assertEqual([name for name in %r if name in os.environ], [])\n"
            "        asked = subprocess.run(['git', 'var', 'GIT_AUTHOR_IDENT'],\n"
            "                               capture_output=True, text=True)\n"
            "        self.assertNotEqual(asked.returncode, 0, asked.stdout)\n"
            "        named = dict(os.environ, GIT_AUTHOR_NAME='F', GIT_AUTHOR_EMAIL='f@f')\n"
            "        asked = subprocess.run(['git', 'var', 'GIT_AUTHOR_IDENT'], env=named,\n"
            "                               capture_output=True, text=True)\n"
            "        self.assertIn('F <f@f>', asked.stdout)\n" % (runner.HOST_IDENTITY,))
        with tempfile.TemporaryDirectory() as directory:
            tests = Path(directory) / "tests"
            tests.mkdir()
            (tests / "test_probe.py").write_text(probe)
            host = {name: "host@host" for name in runner.HOST_IDENTITY}
            # A home with no Git configuration, which is the isolation guard's part in a real run:
            # an identity configured there is not the runner's to hide.
            host.update(GIT_CONFIG_COUNT="1", GIT_CONFIG_KEY_0="core.abbrev",
                        GIT_CONFIG_VALUE_0="12", HOME=directory, XDG_CONFIG_HOME=directory,
                        GIT_CONFIG_NOSYSTEM="1")
            with mock.patch.dict(os.environ, host), \
                    mock.patch.object(sys, "stdout", io.StringIO()) as stdout:
                status = runner.main(["--tests-dir", str(tests), "--jobs", "1"])
            self.assertEqual(status, 0, stdout.getvalue())

    def test_settings_already_passed_to_git_are_kept(self):
        with mock.patch.dict(os.environ, {"GIT_CONFIG_COUNT": "1", "GIT_CONFIG_KEY_0": "core.abbrev",
                                          "GIT_CONFIG_VALUE_0": "12"}):
            env = runner._environment()
        self.assertEqual((env["GIT_CONFIG_COUNT"], env["GIT_CONFIG_KEY_0"], env["GIT_CONFIG_KEY_1"],
                          env["GIT_CONFIG_VALUE_1"]), ("2", "core.abbrev", "user.useConfigOnly", "true"))


    def test_what_a_git_hook_sets_does_not_reach_a_test(self):
        for name in ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE", "GIT_OBJECT_DIRECTORY",
                     "GIT_ALTERNATE_OBJECT_DIRECTORIES", "GIT_COMMON_DIR", "GIT_PREFIX",
                     "GIT_NAMESPACE"):
            with self.subTest(name=name), mock.patch.dict(os.environ, {name: "/elsewhere"}):
                self.assertNotIn(name, runner._environment())


class StopTests(unittest.TestCase):
    def setUp(self):
        for number in runner.STOPS:
            self.addCleanup(signal.signal, number, signal.getsignal(number))

    def test_a_second_stop_request_does_not_cut_the_cleanup_short(self):
        for number in runner.STOPS:
            signal.signal(number, signal.SIG_DFL)
        self.assertEqual(set(runner._catch_stops()), {signal.SIGTERM, signal.SIGHUP})
        with self.assertRaises(KeyboardInterrupt):
            signal.getsignal(signal.SIGHUP)(signal.SIGHUP, None)
        self.assertEqual({signal.getsignal(number) for number in runner.STOPS}, {signal.SIG_IGN})

    def test_a_run_told_to_outlive_its_terminal_still_does(self):
        signal.signal(signal.SIGHUP, signal.SIG_IGN)
        self.assertEqual(set(runner._catch_stops()), {signal.SIGTERM})
        self.assertIs(signal.getsignal(signal.SIGHUP), signal.SIG_IGN)


class CloneTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.repo = Path(folder.name).resolve() / "project"
        self.tests = self.repo / "tests"
        self.tests.mkdir(parents=True)
        self.trace = Path(folder.name).resolve() / "trace"
        self.trace.write_text("", encoding="utf-8")
        patched = mock.patch.dict(os.environ, {TRACE_ENV: str(self.trace)})
        patched.start()
        self.addCleanup(patched.stop)
        self.git("init", "-q", "-b", "main")
        self.git("config", "user.name", "Test")
        self.git("config", "user.email", "test" + "@" + "example.invalid")

    def git(self, *arguments):
        return subprocess.run(["git", "-C", str(self.repo)] + list(arguments), check=True,
                              capture_output=True, text=True).stdout

    def write(self, name, template):
        (self.tests / name).write_text(template % {"env": TRACE_ENV} if "%(" in template
                                       else template, encoding="utf-8")

    def commit(self, message="work"):
        self.git("add", "-A")
        self.git("commit", "-qm", message)

    def main(self, *arguments):
        with mock.patch.object(sys, "stdout", io.StringIO()) as stdout, \
                mock.patch.object(sys, "stderr", io.StringIO()) as stderr:
            status = runner.main(["--tests-dir", str(self.tests), "--clone"] + list(arguments))
        return status, stdout.getvalue(), stderr.getvalue()

    def traced(self, key):
        return [line.split(" ", 1)[1] for line in self.trace.read_text(encoding="utf-8").split("\n")
                if line.startswith(key + " ")]

    def test_it_runs_the_head_commit_in_a_clone_and_removes_the_clone(self):
        self.write("test_where.py", WHERE)
        self.commit()
        status, printed, _errors = self.main()
        self.assertEqual(status, 0, printed)
        self.assertIn("Ran 1 tests (0 skipped) in 1 files", printed)
        ran_in = Path(self.traced("cwd")[0])
        self.assertNotEqual(ran_in, self.repo)
        self.assertEqual(ran_in.name, self.repo.name)
        self.assertFalse(str(ran_in).startswith(str(self.repo.parent)))
        self.assertEqual(Path(self.traced("file")[0]), ran_in / "tests" / "test_where.py")
        # Nothing of it is left, in the temporary folder or in the checkout.
        self.assertFalse(ran_in.parent.exists())
        self.assertEqual(self.git("status", "--porcelain"), "")
        self.assertEqual(len(self.git("worktree", "list").splitlines()), 1)

    def test_what_runs_is_the_commit_checked_out_not_the_newest_one(self):
        self.write("test_where.py", WHERE)
        self.commit("passes")
        passing = self.git("rev-parse", "HEAD").strip()
        self.write("test_where.py", FAILING)
        self.commit("fails")
        self.assertEqual(self.main()[0], 1)
        self.git("checkout", "-q", "--detach", passing)
        status, printed, _errors = self.main()
        self.assertEqual(status, 0, printed)

    def test_tracked_changes_are_refused_and_named_before_anything_is_cloned(self):
        self.write("test_where.py", WHERE)
        self.commit()
        self.write("test_where.py", WHERE + "# edited\n")
        with mock.patch.object(runner, "clone_head") as cloned:
            status, _printed, errors = self.main()
        self.assertEqual(status, 2)
        cloned.assert_not_called()
        self.assertIn("tracked files differ from HEAD", errors)
        self.assertIn("tests/test_where.py", errors)
        self.assertIn("leave out --clone", errors)
        self.assertEqual(self.trace.read_text(encoding="utf-8"), "")

    def test_an_untracked_test_file_is_named_as_not_run_and_cannot_be_asked_for(self):
        self.write("test_where.py", WHERE)
        self.commit()
        self.write("test_new.py", FAILING)
        status, printed, _errors = self.main()
        self.assertEqual(status, 0, printed)
        self.assertIn("not run, untracked and so not in the commit: test_new.py", printed)
        self.assertIn("Ran 1 tests (0 skipped) in 1 files", printed)
        self.assertIn("\nNot run, since the commit does not hold them: 1 test file (test_new.py)\nOK",
                      printed[printed.index("Ran 1 tests"):])
        status, _printed, errors = self.main(str(self.tests / "test_new.py"))
        self.assertEqual(status, 2)
        self.assertIn("test_new.py", errors)

    def test_an_untracked_test_file_does_not_move_the_committed_ones_between_slices(self):
        def shares():
            dealt = []
            for index in (1, 2):
                status, printed, errors = self.main("--list", "--slice", "%d/2" % index)
                self.assertEqual(status, 0, errors)
                dealt.append([line.split()[1] for line in printed.splitlines()
                              if line.startswith(("pool ", "serial "))])
            return dealt

        for name in ("test_b.py", "test_c.py", "test_d.py"):
            self.write(name, WHERE)
        (self.tests / runner.DURATIONS).write_text(
            "test_b.py\t3.0\ntest_c.py\t2.0\ntest_d.py\t1.0\n", encoding="utf-8")
        self.commit()
        clean = shares()
        self.assertEqual(clean, [["test_b.py"], ["test_c.py", "test_d.py"]])
        self.write("test_a.py", FAILING)
        self.assertEqual(shares(), clean)
        status, printed, _errors = self.main("--slice", "2/2")
        self.assertEqual(status, 0, printed)
        self.assertIn("slice 2 of 2: 2 of 3 files", printed)
        self.assertEqual(sorted(Path(line).name for line in self.traced("file")),
                         ["test_c.py", "test_d.py"])

    def test_an_ignored_test_file_is_named_as_not_run_like_any_uncommitted_one(self):
        self.write("test_where.py", WHERE)
        (self.repo / ".gitignore").write_text("test_local*.py\n", encoding="utf-8")
        self.commit()
        self.write("test_local.py", FAILING)
        self.write("test_local_\u00e9.py", FAILING)
        status, printed, _errors = self.main()
        self.assertEqual(status, 0, printed)
        self.assertRegex(printed, r"\nNot run, .*: 2 test files \(test_local\.py, test_local_.+\.py\)")

    def test_a_commit_that_holds_no_test_file_is_not_a_pass(self):
        (self.repo / "README").write_text("text\n", encoding="utf-8")
        self.commit()
        self.write("test_new.py", WHERE)
        status, printed, _errors = self.main()
        self.assertEqual(status, 1, printed)
        self.assertIn("1 test file (test_new.py)\nFAILED: no test file ran in", printed)

    def test_a_hooks_git_variables_do_not_move_the_clone_to_another_repository(self):
        self.write("test_where.py", WHERE)
        self.commit()
        with mock.patch.dict(os.environ, {"GIT_DIR": str(self.repo.parent / "none"),
                                          "GIT_INDEX_FILE": str(self.repo.parent / "index")}):
            status, printed, errors = self.main()
        self.assertEqual(status, 0, printed + errors)
        self.assertEqual(len(self.traced("cwd")), 1)

    def cloning(self):
        """A `clone_head` that also notes each clone, and the list it notes them in."""
        made, real = [], runner.clone_head

        def clone_head(root):
            made.append(real(root))
            return made[-1]
        return made, mock.patch.object(runner, "clone_head", side_effect=clone_head)

    def test_a_folder_a_test_left_read_only_does_not_keep_the_clone(self):
        self.write("test_locks.py", LOCKING)
        self.commit()
        made, noted = self.cloning()
        with noted:
            status, printed, errors = self.main()
        self.assertEqual((status, errors), (0, ""), printed)
        self.assertFalse(made[0].parent.exists())

    def test_a_clone_that_cannot_be_removed_is_a_warning_beside_the_result(self):
        self.write("test_where.py", WHERE)
        self.commit()
        made, noted = self.cloning()
        with noted, mock.patch.object(runner.shutil, "rmtree", side_effect=OSError("held")):
            status, printed, errors = self.main()
        self.addCleanup(shutil.rmtree, str(made[0].parent))
        self.assertEqual(status, 0, printed)
        self.assertIn("Ran 1 tests (0 skipped) in 1 files", printed)
        self.assertIn("warning: could not remove the temporary clone %s: held" % made[0].parent,
                      errors)

    def test_a_failure_shows_the_callers_paths_and_the_rerun_keeps_the_mode(self):
        self.write("test_where.py", WHERE)
        self.write("test_raises.py", RAISING)
        self.commit()
        status, printed, _errors = self.main()
        self.assertEqual(status, 1)
        ran_in = Path(self.traced("cwd")[0])
        self.assertIn('File "%s", line 4, in helper' % (self.tests / "test_raises.py"), printed)
        self.assertNotIn(str(ran_in.parent), printed)
        self.assertRegex(printed, r"Rerun them: python3 scripts/run_tests.py --clone "
                                  r"--tests-dir \S+ \S*test_raises\.py\n")
        # The one named file reruns in the same mode.
        status, printed, _errors = self.main(str(self.tests / "test_where.py"))
        self.assertEqual(status, 0, printed)
        self.assertNotEqual(Path(self.traced("cwd")[-1]), self.repo)

    def test_durations_are_recorded_in_the_checkout_not_the_clone(self):
        self.write("test_where.py", WHERE)
        self.commit()
        status, printed, _errors = self.main("--record-durations")
        self.assertEqual(status, 0, printed)
        self.assertIn("test_where.py", runner.read_durations(self.tests))

    def test_a_folder_that_is_no_checkout_is_refused(self):
        with tempfile.TemporaryDirectory() as folder, \
                mock.patch.object(sys, "stderr", io.StringIO()) as stderr:
            (Path(folder) / "test_a.py").write_text(PASSING % {"env": TRACE_ENV, "name": "a"},
                                                   encoding="utf-8")
            self.assertEqual(runner.main(["--tests-dir", folder, "--clone"]), 2)
        self.assertIn("needs a git checkout", stderr.getvalue())

    def test_the_clone_is_removed_when_the_run_is_interrupted_or_breaks(self):
        self.write("test_where.py", WHERE)
        self.commit()
        made, noted = self.cloning()
        for error in (KeyboardInterrupt, RuntimeError("the run broke")):
            with self.subTest(error=error), noted, \
                    mock.patch.object(runner, "run", side_effect=error):
                if error is KeyboardInterrupt:
                    self.assertEqual(self.main()[0], 1)
                else:
                    with self.assertRaises(RuntimeError):
                        self.main()
                self.assertTrue(made)
                self.assertFalse(made[-1].parent.exists())

    def test_a_stop_request_ends_the_tests_and_removes_the_clone(self):
        self.assert_ended_by(signal.SIGTERM)

    def test_a_closed_terminal_ends_the_tests_and_removes_the_clone(self):
        self.assert_ended_by(signal.SIGHUP)

    def assert_ended_by(self, number):
        self.write("test_waits.py", WAITING)
        self.commit()
        process = subprocess.Popen(
            [sys.executable, str(REPO / "scripts" / "run_tests.py"), "--tests-dir",
             str(self.tests), "--clone"], stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            # This suite may itself run under `nohup`, which a child would inherit.
            preexec_fn=lambda: signal.signal(signal.SIGHUP, signal.SIG_DFL))
        self.addCleanup(process.stdout.close)
        self.addCleanup(process.kill)
        deadline = time.monotonic() + 60
        while not self.traced("pid"):
            self.assertIsNone(process.poll(), "the runner ended before its test started")
            if time.monotonic() > deadline:
                self.fail("the test never started")
            time.sleep(0.05)
        ran_in, child = Path(self.traced("cwd")[0]), int(self.traced("pid")[0])
        self.assertTrue(ran_in.is_dir())
        # Whatever the signal does, the waiting test does not outlive this one.
        self.addCleanup(self.end_group, child)
        process.send_signal(number)
        self.assertEqual(process.wait(timeout=60), 1)
        self.assertFalse(ran_in.parent.exists())
        with self.assertRaises(ProcessLookupError):
            os.kill(child, 0)

    @staticmethod
    def end_group(leader):
        try:
            os.killpg(leader, signal.SIGKILL)
        except OSError:
            pass


if __name__ == "__main__":
    unittest.main()
