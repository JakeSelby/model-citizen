"""The guard that keeps Studio tests out of the user's real home works (#1211).

`isolation` fails any Studio test that opens, lists or stats a path under the account's real home
outside this checkout, its Git directory and the interpreter, on the test's own thread or one it
started, in any test order. A registration test once discovered evaluator packs beside the
checkout and so read `~/repos/model-citizen-evals`. Subprocess reads are not covered. These tests
prove each part of the guard bites, and clear their own deliberate records so they pass.

Run: python3 -m unittest discover -s tests
"""
import contextlib
import os
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import isolation  # noqa: E402
from test_harness import REPO  # noqa: E402,F401  (puts lib/ on the path)
from harness_core.studio import packs  # noqa: E402

HOME = os.path.realpath(isolation.REAL_HOME)
ME = os.path.basename(__file__)


class StudioHomeGuardTests(unittest.TestCase):
    def setUp(self):
        self.before = len(isolation.STUDIO_HOME_TOUCHES)

    def recorded(self):
        return [row[:3] for row in isolation.STUDIO_HOME_TOUCHES[self.before:]]

    def tearDown(self):
        del isolation.STUDIO_HOME_TOUCHES[self.before:]  # the deliberate reads, cleared

    @contextlib.contextmanager
    def synthetic_home(self):
        """A home holding a checkout and one more registered working tree, guarded as the real
        ones are, so a check that needs the checkout under the home runs wherever it really is."""
        with tempfile.TemporaryDirectory() as tmp:
            home = os.path.join(os.path.realpath(tmp), "home")
            checkout = os.path.join(home, "repos", "checkout")
            tree = os.path.join(home, "worktrees", "other")
            for folder in (checkout, tree):
                os.makedirs(folder)
            with mock.patch.multiple(isolation, _HOME=home, CHECKOUT=checkout,
                                     ALLOWED_ROOTS=(checkout,)), \
                    mock.patch.dict(isolation._environment, {
                        "worktrees": frozenset((checkout, tree)),
                        "worktrees_at": time.monotonic()}):
                yield home, checkout, tree

    def paths(self):
        return [row[2] for row in self.recorded()]

    def test_a_fixture_read_is_not_recorded(self):
        with tempfile.TemporaryDirectory() as tmp:
            os.listdir(tmp)
            (Path(tmp) / "fixture.json").write_text("{}", encoding="utf-8")
            os.path.exists(os.path.join(tmp, "fixture.json"))
        os.path.isfile(os.path.join(isolation.CHECKOUT, "AGENTS.md"))
        self.assertEqual(self.recorded(), [])

    def test_a_listing_and_a_stat_probe_of_the_real_home_are_recorded(self):
        os.listdir(isolation.REAL_HOME)
        probe = os.path.join(isolation.REAL_HOME, ".studio-guard-probe")
        for check in (os.path.exists, os.path.isdir, os.path.isfile):
            check(probe)
        Path(probe).exists()
        events = {(test, event, path) for test, event, path in self.recorded()}
        self.assertIn((ME, "os.listdir", HOME), events)
        for event in ("os.path.exists", "os.path.isdir", "os.path.isfile"):
            self.assertIn((ME, event, os.path.join(HOME, ".studio-guard-probe")), events)

    def test_a_read_on_a_thread_the_test_started_is_attributed_to_it(self):
        # No frame from this file runs on either thread: the outer one only starts the inner
        # one, which only lists the home, so attribution must pass from thread to thread.
        inner = threading.Timer(0, os.listdir, args=(isolation.REAL_HOME,))
        outer = threading.Thread(target=inner.start)
        outer.start()
        outer.join()
        inner.join()
        self.assertIn((ME, "os.listdir", HOME), self.recorded())

    def test_pack_discovery_beside_a_checkout_under_the_home_is_recorded(self):
        with self.synthetic_home() as (_home, checkout, _tree):
            parent = os.path.dirname(checkout)
            os.makedirs(os.path.join(parent, "model-citizen-evals"))
            with mock.patch.dict(os.environ, {packs.PACKS_ENV: ""}):
                packs.candidates(Path(checkout))
        self.assertIn(parent, self.paths())

    def test_a_studio_test_that_reads_the_real_home_fails_in_any_order(self):
        class Leaky(unittest.TestCase):
            def test_leak(self):
                os.listdir(isolation.REAL_HOME)

        Leaky.__module__ = __name__  # a Studio test module, as the guard reads it
        result = unittest.TestResult()
        Leaky("test_leak").run(result)
        self.assertEqual(len(result.failures), 1)
        self.assertIn("read the real home outside its fixtures", result.failures[0][1])
        self.assertIn(HOME, result.failures[0][1])

    def test_a_stat_of_the_environment_passes_but_reading_beside_the_checkout_does_not(self):
        with self.synthetic_home() as (_home, checkout, tree):
            parent = os.path.dirname(checkout)
            os.path.isdir(tree)  # a registered working tree: an existence probe only
            os.lstat(parent)  # an ancestor of the checkout
            self.assertEqual(self.recorded(), [])
            absent = os.path.join(parent, ".studio-guard-absent")
            with self.assertRaises(OSError):
                open(absent, "rb").close()
        self.assertIn((ME, "open", absent), self.recorded())

    def test_a_link_in_a_fixture_is_judged_by_where_it_leads(self):
        with self.synthetic_home() as (home, checkout, _tree):
            secret = os.path.join(home, "secret")
            os.mkdir(secret)
            link = os.path.join(checkout, "fixture-link")
            os.symlink(secret, link)
            os.listdir(link)
            os.listdir(checkout)  # the checkout itself stays exempt
        self.assertEqual(self.paths(), [secret])

    def test_a_checkout_that_holds_the_home_grants_nothing(self):
        with self.synthetic_home() as (home, _checkout, _tree):
            with mock.patch.multiple(isolation, CHECKOUT=os.path.dirname(home),
                                     ALLOWED_ROOTS=()):
                os.listdir(home)
        self.assertEqual(self.paths(), [home])

    def test_an_expired_worktree_snapshot_is_re_read_before_it_exempts(self):
        with self.synthetic_home() as (_home, _checkout, tree):
            isolation._environment["worktrees_at"] -= isolation._WORKTREE_REFRESH + 1
            listed = mock.Mock(stdout="", returncode=0)
            with mock.patch.object(isolation.subprocess, "run", return_value=listed) as run:
                os.path.isdir(tree)
        self.assertEqual(run.call_count, 1)
        self.assertEqual(set(self.paths()), {tree})

    def test_a_tree_registered_inside_the_refresh_window_is_listed_before_it_is_recorded(self):
        with self.synthetic_home() as (home, checkout, tree):
            fresh = os.path.join(home, "worktrees", "fresh")
            os.makedirs(fresh)
            listing = "".join("worktree %s\n\n" % item for item in (checkout, tree, fresh))
            listed = mock.Mock(stdout=listing, returncode=0)
            with mock.patch.object(isolation.subprocess, "run", return_value=listed) as run:
                os.path.isdir(fresh)
        self.assertEqual(self.recorded(), [])
        self.assertEqual(run.call_count, 1)

    def test_an_unregistered_path_beside_a_new_tree_is_still_recorded(self):
        with self.synthetic_home() as (home, checkout, tree):
            fresh = os.path.join(home, "worktrees", "fresh")
            stranger = os.path.join(home, "worktrees", "stranger")
            for folder in (fresh, stranger):
                os.makedirs(folder)
            listing = "".join("worktree %s\n\n" % item for item in (checkout, tree, fresh))
            listed = mock.Mock(stdout=listing, returncode=0)
            with mock.patch.object(isolation.subprocess, "run", return_value=listed):
                os.path.isdir(fresh)
                os.path.isdir(stranger)
        self.assertEqual(set(self.paths()), {stranger})

    def test_a_path_that_misses_again_inside_the_interval_runs_git_once(self):
        with self.synthetic_home() as (home, checkout, tree):
            probe = os.path.join(home, ".studio-guard-probe")
            listing = "".join("worktree %s\n\n" % item for item in (checkout, tree))
            listed = mock.Mock(stdout=listing, returncode=0)
            with mock.patch.object(isolation.subprocess, "run", return_value=listed) as run:
                for _ in range(5):
                    os.path.exists(probe)
        self.assertEqual(run.call_count, 1)
        self.assertEqual([path for _test, event, path in self.recorded()
                          if event == "os.path.exists"], [probe] * 5)

    def test_a_failed_listing_keeps_the_last_good_snapshot_and_its_age(self):
        with self.synthetic_home() as (_home, _checkout, tree):
            isolation._environment["worktrees_at"] -= isolation._WORKTREE_REFRESH + 1
            snapshot = dict(isolation._environment)
            failed = mock.Mock(stdout="", returncode=128)
            with mock.patch.object(isolation.subprocess, "run", return_value=failed):
                os.path.isdir(tree)  # past its interval, so it grants nothing
            kept = (isolation._environment["worktrees"], isolation._environment["worktrees_at"])
        self.assertEqual(kept, (snapshot["worktrees"], snapshot["worktrees_at"]))
        self.assertEqual(set(self.paths()), {tree})

    def test_a_listing_that_times_out_leaves_a_fresh_snapshot_granting(self):
        with self.synthetic_home() as (home, _checkout, tree):
            probe = os.path.join(home, ".studio-guard-probe")
            timeout = isolation.subprocess.TimeoutExpired(["git"], 10)
            with mock.patch.object(isolation.subprocess, "run", side_effect=timeout):
                os.path.exists(probe)  # a miss: the fresh listing fails
                os.path.isdir(tree)
        self.assertEqual(set(self.paths()), {probe})

    def test_a_path_like_object_returning_bytes_is_recorded(self):
        class BytesPath:
            def __init__(self, path):
                self.path = os.fsencode(path)

            def __fspath__(self):
                return self.path

        with self.synthetic_home() as (home, _checkout, _tree):
            probe = os.path.join(home, ".studio-guard-probe")
            os.path.exists(BytesPath(probe))
        self.assertIn((ME, "os.path.exists", probe), self.recorded())
        self.assertEqual(set(self.paths()), {probe})

    def test_a_relative_stat_under_a_directory_descriptor_is_recorded(self):
        with self.synthetic_home() as (home, checkout, _tree):
            probe = os.path.join(home, ".studio-guard-probe")
            with open(probe, "w"):
                pass
            del isolation.STUDIO_HOME_TOUCHES[self.before:]  # the setup write, not the probe
            descriptor = os.open(home, os.O_RDONLY)
            try:
                with mock.patch("os.getcwd", return_value=checkout):
                    os.stat(".studio-guard-probe", dir_fd=descriptor)
            finally:
                os.close(descriptor)
        self.assertIn((ME, "os.stat", probe), self.recorded())

    def test_a_read_inside_a_measured_block_is_judged_when_the_block_ends(self):
        probe = os.path.join(isolation.REAL_HOME, ".studio-guard-probe")

        def reads(tmp):
            os.listdir(isolation.REAL_HOME)
            os.path.exists(probe)
            Path(probe).is_file()
            os.listdir(tmp)  # a fixture read: held like the rest, and found harmless

        with tempfile.TemporaryDirectory() as tmp:
            reads(tmp)
            at_once = sorted(set(self.recorded()))
            del isolation.STUDIO_HOME_TOUCHES[self.before:]
            with isolation.measured():
                reads(tmp)
                self.assertEqual(self.recorded(), [], "held, not judged, inside the block")
        self.assertIn((ME, "os.listdir", HOME), at_once)
        self.assertIn((ME, "os.path.exists", os.path.join(HOME, ".studio-guard-probe")), at_once)
        self.assertEqual(sorted(set(self.recorded())), at_once,
                         "the block records what the same reads record outside it")

    def test_a_measured_block_resolves_no_path_until_it_ends(self):
        probe = os.path.join(isolation.REAL_HOME, ".studio-guard-probe")
        resolved = []
        real = os.path.realpath

        def counting(path, *args, **kwargs):
            resolved.append(path)
            return real(path, *args, **kwargs)

        with mock.patch.object(isolation.os.path, "realpath", counting):
            with isolation.measured():
                for _ in range(50):
                    os.path.exists(probe)
                    os.lstat(isolation.REAL_HOME)
                self.assertEqual(resolved, [], "the guard resolved a path inside the block")
            self.assertTrue(resolved)
            held = [row for row in self.recorded() if row[1] == "os.path.exists"]
            judged = len(resolved)
            os.path.exists(probe)  # outside the block every read is resolved as it is made
            self.assertGreater(len(resolved), judged)
        self.assertEqual(held, [(ME, "os.path.exists", os.path.join(HOME, ".studio-guard-probe"))],
                         "fifty repeats of one read are judged once")

    def test_a_measured_block_that_raises_still_judges_and_then_stands_aside(self):
        with self.assertRaises(RuntimeError):
            with isolation.measured():
                os.listdir(isolation.REAL_HOME)
                raise RuntimeError("the measured work failed")
        self.assertIn((ME, "os.listdir", HOME), self.recorded())
        self.assertIsNone(isolation._held)
        del isolation.STUDIO_HOME_TOUCHES[self.before:]
        os.listdir(isolation.REAL_HOME)  # after the block: judged at once, as before it
        self.assertEqual(self.recorded(), [(ME, "os.listdir", HOME)])

    def test_nested_measured_blocks_are_judged_by_the_outermost(self):
        with isolation.measured():
            with isolation.measured():
                os.listdir(isolation.REAL_HOME)
            self.assertEqual(self.recorded(), [], "the inner block ended inside the outer one")
            self.assertIsNotNone(isolation._held)
        self.assertEqual(self.recorded(), [(ME, "os.listdir", HOME)])
        self.assertIsNone(isolation._held)

    def test_a_thread_started_inside_a_measured_block_keeps_its_test_and_owner(self):
        with isolation.measured():
            inner = threading.Timer(0, os.listdir, args=(isolation.REAL_HOME,))
            outer = threading.Thread(target=inner.start)
            outer.start()
            outer.join()
            inner.join()
        rows = isolation.STUDIO_HOME_TOUCHES[self.before:]
        self.assertEqual(rows, [(ME, "os.listdir", HOME, self.id())])

    def test_a_relative_read_inside_a_measured_block_is_judged_from_where_it_was_made(self):
        with self.synthetic_home() as (home, checkout, _tree):
            here = os.getcwd()
            with isolation.measured():
                os.chdir(home)
                try:
                    os.path.exists(".studio-guard-probe")
                finally:
                    os.chdir(here)
        self.assertIn((ME, "os.path.exists", os.path.join(home, ".studio-guard-probe")),
                      self.recorded())
        self.assertEqual(set(self.paths()), {os.path.join(home, ".studio-guard-probe")})

    def test_a_studio_test_that_reads_the_real_home_inside_a_measured_block_fails(self):
        class Leaky(unittest.TestCase):
            def test_leak(self):
                with isolation.measured():
                    os.listdir(isolation.REAL_HOME)

        Leaky.__module__ = __name__  # a Studio test module, as the guard reads it
        result = unittest.TestResult()
        Leaky("test_leak").run(result)
        self.assertEqual(len(result.failures), 1)
        self.assertIn("read the real home outside its fixtures", result.failures[0][1])
        self.assertIn(HOME, result.failures[0][1])

    def test_a_measured_block_left_open_is_closed_judged_and_fails_its_test(self):
        blocks = []  # held here: a block nothing refers to is closed as it is collected

        class Careless(unittest.TestCase):
            def test_leaves_it_open(self):
                blocks.append(isolation.measured())
                blocks[0].__enter__()
                os.listdir(isolation.REAL_HOME)

        Careless.__module__ = __name__
        result = unittest.TestResult()
        Careless("test_leaves_it_open").run(result)
        self.assertIsNone(isolation._held, "the block outlived the test that opened it")
        self.assertEqual(isolation._held_depth, 0)
        messages = sorted(message.strip().splitlines()[-1] for _test, message in result.failures)
        self.assertEqual(len(messages), 2, messages)
        self.assertIn("measured block of the isolation guard still open", messages[0])
        self.assertIn("read the real home outside its fixtures", messages[1])
        self.assertIn(HOME, messages[1])
        os.listdir(isolation.REAL_HOME)  # the next read is judged at once
        self.assertIn((ME, "os.listdir", HOME), self.recorded())

    def test_no_allowed_root_holds_the_home_itself(self):
        for root in isolation.ALLOWED_ROOTS:
            self.assertFalse(HOME == root or HOME.startswith(root.rstrip(os.sep) + os.sep), root)


if __name__ == "__main__":
    unittest.main()
