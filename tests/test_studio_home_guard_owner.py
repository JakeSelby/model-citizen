"""The guard charges a home read to the test that owns it, even after that test has finished.

A thread a Studio test starts can read the real home after the test returns. The guard must
still fail something for it, naming the test that started the thread: the next test to finish,
Studio or not, or the end of the run when no test follows. Each proof drives an inner suite and
result, so the deliberate failure lands there and this file stays green.

Run: python3 -m unittest discover -s tests
"""
import os
import sys
import threading
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import isolation  # noqa: E402


class LateTouchTests(unittest.TestCase):
    def setUp(self):
        self.before = len(isolation.STUDIO_HOME_TOUCHES)
        self.release = threading.Event()
        self.threads = []

    def tearDown(self):
        self.release.set()
        for thread in self.threads:
            thread.join(10)
        del isolation.STUDIO_HOME_TOUCHES[self.before:]  # the deliberate reads, cleared

    def starter(self):
        """A Studio test whose thread lists the real home only once `release` is set."""
        release, threads = self.release, self.threads

        class Starter(unittest.TestCase):
            def test_start(self):
                def late():
                    release.wait(10)
                    os.listdir(isolation.REAL_HOME)
                thread = threading.Thread(target=late)
                thread.start()
                threads.append(thread)

        Starter.__module__ = __name__  # a Studio test module, as the guard reads it
        return Starter("test_start")

    def follower(self):
        """An unrelated test that lets the thread read, then waits for it."""
        release, threads = self.release, self.threads

        class Unrelated(unittest.TestCase):
            def test_unrelated(self):
                release.set()
                threads[0].join(10)

        Unrelated.__module__ = "unrelated_tests"  # no Studio module, as the guard reads it
        return Unrelated("test_unrelated")

    def test_a_read_after_its_test_finished_fails_the_next_test_naming_the_owner(self):
        starter, follower = self.starter(), self.follower()
        result = unittest.TestResult()
        unittest.TestSuite([starter, follower]).run(result)
        self.assertEqual([test.id() for test, _ in result.failures], [follower.id()])
        message = result.failures[0][1]
        self.assertIn(starter.id(), message)
        self.assertIn(os.path.realpath(isolation.REAL_HOME), message)

    def test_a_read_after_the_last_test_fails_the_end_of_run_sweep(self):
        starter = self.starter()
        result = unittest.TestResult()
        result.startTestRun()
        unittest.TestSuite([starter]).run(result)
        self.assertEqual(result.failures, [])
        self.release.set()
        self.threads[0].join(10)
        result.stopTestRun()
        self.assertEqual(len(result.failures), 1)
        self.assertIn(starter.id(), result.failures[0][1])

    def finished_run(self, thread_class, target):
        """The result of an outermost run whose one Studio test leaves `target` running."""
        threads = self.threads

        class Starter(unittest.TestCase):
            def test_start(self):
                thread = thread_class(target=target, name="left-running")
                threads.append(thread)
                thread.start()

        Starter.__module__ = __name__  # a Studio test module, as the guard reads it
        starter = Starter("test_start")
        result = unittest.TestResult()
        # No test counts as running, so the guard takes this for the end of the whole run.
        with mock.patch.object(isolation, "_running", []):
            result.startTestRun()
            unittest.TestSuite([starter]).run(result)
            self.assertEqual(result.failures, [])
            result.stopTestRun()
        return starter, result

    def test_a_read_made_after_the_run_stops_fails_the_run_naming_the_owner(self):
        release = self.release

        class ReadsOnceJoined(threading.Thread):
            def join(self, timeout=None):
                release.set()  # so the read cannot happen before the guard waits for it
                super().join(timeout)

        def late():
            release.wait(10)
            os.listdir(isolation.REAL_HOME)

        starter, result = self.finished_run(ReadsOnceJoined, late)
        self.assertEqual(len(result.failures), 1)
        self.assertFalse(result.wasSuccessful())
        self.assertIn(starter.id(), result.failures[0][1])
        self.assertIn(os.path.realpath(isolation.REAL_HOME), result.failures[0][1])

    def test_a_worker_a_worker_starts_is_waited_for_too(self):
        release, threads = self.release, self.threads

        class ReadsOnceJoined(threading.Thread):
            def join(self, timeout=None):
                release.set()
                super().join(timeout)

        def late():
            release.wait(10)
            os.listdir(isolation.REAL_HOME)

        def starts_another():
            second = ReadsOnceJoined(target=late)
            threads.append(second)
            second.start()

        starter, result = self.finished_run(threading.Thread, starts_another)
        self.assertEqual(len(result.failures), 1)
        self.assertIn(starter.id(), result.failures[0][1])

    def test_a_worker_that_never_finishes_fails_the_run_naming_its_owner(self):
        with mock.patch.object(isolation, "WORKER_JOIN_SECONDS", 0.1):
            starter, result = self.finished_run(threading.Thread, self.release.wait)
        self.assertEqual(len(result.failures), 1)
        self.assertFalse(result.wasSuccessful())
        self.assertIn("%s: left-running" % starter.id(), result.failures[0][1])

    def test_a_read_inside_a_nested_test_still_fails_the_enclosing_test(self):
        class Inner(unittest.TestCase):
            def test_inner(self):
                os.listdir(isolation.REAL_HOME)

        class Outer(unittest.TestCase):
            def test_outer(self):
                unittest.TestSuite([Inner("test_inner")]).run(unittest.TestResult())

        Inner.__module__ = Outer.__module__ = __name__  # Studio test modules, as the guard reads it
        outer = Outer("test_outer")
        result = unittest.TestResult()
        unittest.TestSuite([outer]).run(result)
        self.assertEqual([test.id() for test, _ in result.failures], [outer.id()])
        self.assertIn(os.path.realpath(isolation.REAL_HOME), result.failures[0][1])

    def test_a_late_read_seen_by_a_nested_test_still_fails_the_enclosing_test(self):
        starter, follower = self.starter(), self.follower()
        inner_result = unittest.TestResult()

        class Outer(unittest.TestCase):
            def test_outer(self):
                unittest.TestSuite([follower]).run(inner_result)

        Outer.__module__ = "unrelated_tests"
        outer = Outer("test_outer")
        result = unittest.TestResult()
        unittest.TestSuite([starter, outer]).run(result)
        self.assertEqual(len(inner_result.failures), 1)
        self.assertIn(starter.id(), inner_result.failures[0][1])
        self.assertEqual([test.id() for test, _ in result.failures], [outer.id()])
        self.assertIn(starter.id(), result.failures[0][1])

    def test_a_row_carries_the_id_of_the_test_that_owns_it(self):
        os.listdir(isolation.REAL_HOME)
        rows = isolation.STUDIO_HOME_TOUCHES[self.before:]
        self.assertTrue(rows)
        self.assertEqual({row[3] for row in rows}, {self.id()})


if __name__ == "__main__":
    unittest.main()
