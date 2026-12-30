# SPDX-License-Identifier: MIT
"""The parallel test runner loses no test file, keeps its serial lane apart and fails loudly.

`scripts/run_tests.py` runs each test file in a process of its own. These checks hold it to
that: every file is scheduled exactly once, a file that asserts a time limit has declared the
serial lane, the serial lane starts only after the pool has drained, each lane starts its longest
file first, and a file that fails, crashes, hangs or runs nothing fails the run.

Run: python3 -m unittest discover -s tests -p test_run_tests.py
"""
import importlib.util
import inspect
import io
import os
import re
import sys
import tempfile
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
    def judged(self, code, output):
        return runner.judge("test_x.py", "pool", code, output, 0.0)

    def test_a_clean_run_counts_its_tests_and_skips(self):
        outcome = self.judged(0, "...s\n-----\nRan 4 tests in 0.010s\n\nOK (skipped=1)\n")
        self.assertEqual((outcome.passed, outcome.tests, outcome.skipped), (True, 4, 1))

    def test_a_failing_run_fails_and_still_counts(self):
        outcome = self.judged(1, "Ran 3 tests in 0.1s\n\nFAILED (failures=1, skipped=2)\n")
        self.assertEqual((outcome.passed, outcome.tests, outcome.skipped, outcome.why),
                         (False, 3, 2, "exit 1"))

    def test_a_file_that_ran_nothing_fails_whatever_its_exit_status(self):
        for code, verdict in ((0, "OK"), (5, "NO TESTS RAN")):
            with self.subTest(code=code):
                outcome = self.judged(code, "Ran 0 tests in 0.000s\n\n%s\n" % verdict)
                self.assertEqual((outcome.passed, outcome.why), (False, "ran no tests"))

    def test_a_file_that_skips_itself_whole_passes_with_no_tests(self):
        outcome = self.judged(0, "s\nRan 0 tests in 0.000s\n\nOK (skipped=1)\n")
        self.assertEqual((outcome.passed, outcome.tests, outcome.skipped), (True, 0, 1))

    def test_no_result_line_is_a_crash_and_no_exit_status_is_a_timeout(self):
        self.assertEqual(self.judged(-9, "Killed\n").why, "exited -9 without a result")
        self.assertEqual(self.judged(None, "Ran 2 tests in 0.1s\n\nOK\n").why, "timed out")
        # The last result line wins: a test may print one of its own first.
        self.assertEqual(self.judged(0, "Ran 9 tests in 1s\nRan 2 tests in 0.1s\n\nOK\n").tests, 2)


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

    def run_all(self, jobs=4, timeout=120.0, serial_jobs=1):
        out = io.StringIO()
        outcomes = runner.run(self.tests, runner.discover(self.tests), jobs, timeout, out=out,
                              serial_jobs=serial_jobs)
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
            ("test_fails.py", "500.0"), ("test_gone.py", "9.0"), ("test_ok.py", "600.0"),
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
        self.assertEqual((recorded["test_fails.py"], recorded["test_other.py"]), (500.0, 7.0))
        self.assertLess(recorded["test_ok.py"], 600.0)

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
        child = int([event for event in self.events() if event.startswith("child ")][0].split()[1])
        deadline = time.monotonic() + 30
        while True:
            try:
                os.kill(child, 0)
            except ProcessLookupError:
                break
            if time.monotonic() > deadline:
                self.fail("the hung file's child process %d was left running" % child)
            time.sleep(0.05)

    def test_the_command_line_sums_the_tests_names_the_failures_and_exits_one(self):
        self.write("test_ok.py", PASSING)
        self.write("test_alone.py", ALONE, marker=MARKER % "needs the machine")
        self.write("test_fails.py", FAILING)
        with mock.patch.object(sys, "stdout", io.StringIO()) as stdout:
            status = runner.main(["--tests-dir", str(self.tests), "--jobs", "2",
                                  "--serial-jobs", "3"])
        printed = stdout.getvalue()
        self.assertEqual(status, 1)
        self.assertRegex(printed, r"Ran 4 tests \(0 skipped\) in 3 files in \d+m\d\ds: "
                                  r"2 in a pool of 2, 1 serial, 3 at a time\n")
        self.assertIn("FAILED: 1 file\n  test_fails.py (exit 1)\n", printed)
        self.assertRegex(printed, r"Rerun them: python3 scripts/run_tests.py \S*test_fails\.py\n")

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

    def test_list_prints_the_lanes_and_runs_nothing(self):
        self.write("test_ok.py", PASSING)
        self.write("test_alone.py", ALONE, marker=MARKER % "needs the machine")
        with mock.patch.object(sys, "stdout", io.StringIO()) as stdout:
            self.assertEqual(runner.main(["--tests-dir", str(self.tests), "--list"]), 0)
        self.assertEqual(stdout.getvalue(), "pool    test_ok.py\n"
                                            "serial  test_alone.py  (needs the machine)\n")
        self.assertEqual(self.trace.read_text(encoding="utf-8"), "")


if __name__ == "__main__":
    unittest.main()
