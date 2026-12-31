"""The run-token shape check, the discard guard's failure reporting and the cleanup of a create
that was killed part-way, in ``draft_support``."""
from __future__ import annotations

import json
import os
import shlex
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

import draft_support

ROOT = draft_support.ROOT
# How long an interrupted create may take to reach the step it is killed at; a hang guard.
REACHED_SECONDS = 120
# How long a killed create's git may take to be gone. Well under the 120 seconds after which the
# create itself gives up on a git command, or a create that was never killed would pass too.
DEAD_SECONDS = 30
# What the create's ``git -C <repo> worktree add -b <branch> <path> <base>`` has done when it is
# killed: made the branch only, half the checkout, or all of it, with no draft state in any case.
KILLED_AFTER = {
    "branch": 'git_ branch "$6" "$8"',
    "checkout": 'git_ worktree add --quiet --no-checkout -b "$6" "$7" "$8" && '
                'git_ worktree lock --reason initializing "$7"',
    "worktree": 'git_ worktree add --quiet -b "$6" "$7" "$8"',
}
STALLING_GIT = """#!/bin/sh
real=%(git)s repo=$2
git_() { "$real" -C "$repo" "$@"; }
[ "$3 $4" = "worktree add" ] || exec "$real" "$@"
{ %(step)s; } >/dev/null 2>&1 || exit 1
echo $$ > %(marker)s.part && mv %(marker)s.part %(marker)s
exec sleep 600
"""
CREATE_IN_A_TEST_PROCESS = """
import os, sys, unittest, draft_support
test = unittest.FunctionTestCase(None)
draft_support.create_draft(test, sys.argv[1], dict(os.environ), timeout=600)
"""


def isolated_environment(test: unittest.TestCase) -> dict:
    temporary = tempfile.TemporaryDirectory()
    test.addCleanup(temporary.cleanup)
    home = Path(os.path.realpath(temporary.name)) / "home"
    config = home / ".config" / "agent-harness" / "config.json"
    config.parent.mkdir(parents=True)
    config.write_bytes((ROOT / "config.example.json").read_bytes())
    env = {key: value for key, value in os.environ.items() if not key.startswith("HARNESS_")}
    env.update({
        "HOME": str(home),
        "HARNESS_HOME": str(home),
        "HARNESS_WORKTREE_ROOT": str(Path(temporary.name) / "worktrees"),
    })
    return env


class RunTokenShapeTests(unittest.TestCase):
    def test_a_minted_token_passes(self):
        token = draft_support.new_run_token()
        self.assertEqual(draft_support.check_token(token), token)

    def test_a_trailing_newline_is_refused(self):
        token = draft_support.new_run_token()
        for bad in (token + "\n", token + "\r\n", "\n" + token, token + " "):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                draft_support.check_token(bad)

    def test_draft_name_refuses_a_token_with_a_trailing_newline(self):
        with self.assertRaises(ValueError):
            draft_support.draft_name("guard-", draft_support.new_run_token() + "\n")


class DiscardFailureReportingTests(unittest.TestCase):
    def setUp(self):
        self.env = isolated_environment(self)
        # Never created: discarding it fails, which stands in for any failed discard.
        self.name = draft_support.draft_name("guard-absent-")

    @staticmethod
    def _stop():
        raise subprocess.TimeoutExpired("studio", 10)

    def test_a_failed_discard_is_reported_when_stopping_raised_first(self):
        with self.assertRaises(AssertionError) as caught:
            draft_support.discard_draft(self, self.name, self.env, stop=self._stop, attempts=1)
        self.assertIn("TimeoutExpired", str(caught.exception))
        self.assertIsInstance(caught.exception.__cause__, subprocess.TimeoutExpired)

    def test_a_failed_discard_without_a_stop_error_is_a_plain_assertion(self):
        with self.assertRaises(AssertionError) as caught:
            draft_support.discard_draft(self, self.name, self.env, attempts=1)
        self.assertNotIn("stopping the writer", str(caught.exception))


class CreateDraftTests(unittest.TestCase):
    def setUp(self):
        self.env = isolated_environment(self)
        self._new_name()

    def _new_name(self):
        self.name = draft_support.draft_name("guard-create-")
        # This test's own safety net: a failure here must not leak what it proves is removed.
        self.addCleanup(draft_support.remove_remains, self.name)

    def _run_inner(self, body):
        """Run ``body(inner)`` as a test of its own, cleanups included."""
        inner = unittest.FunctionTestCase(lambda: body(inner))
        result = unittest.TestResult()
        inner.run(result)
        return result

    def _assert_nothing_left(self, name):
        self.assertFalse(draft_support.draft_branch_exists(name), "draft/%s leaked" % name)
        self.assertFalse(draft_support.draft_worktree_registered(name), "%s worktree leaked" % name)
        self.assertIsNone(draft_support._draft_worktree(name, ROOT))

    def _assert_dead(self, pid):
        deadline = time.monotonic() + DEAD_SECONDS
        while time.monotonic() < deadline:
            try:
                os.kill(pid, 0)
            except ProcessLookupError:
                return
            time.sleep(0.05)
        self.fail("the git the killed create started is still running")

    def _stalling_git(self, step):
        """A folder whose ``git`` stops after ``step`` of a create, and the file it then writes."""
        base = Path(self.env["HOME"]).parent / self.name
        base.mkdir()
        marker, stub = base / "reached", base / "git"
        stub.write_text(STALLING_GIT % {
            "git": shlex.quote(shutil.which("git")), "step": KILLED_AFTER[step],
            "marker": shlex.quote(str(marker))}, encoding="utf-8")
        stub.chmod(0o755)
        return base, marker

    def _interrupt(self, step, home_gone):
        name = self.name
        base, marker = self._stalling_git(step)
        existed = []

        class TimesOutWhenReached(subprocess.Popen):
            """The create's timeout expires once its git has reached the step, on any machine."""

            def communicate(self, input=None, timeout=None):
                if "create" not in self.args:
                    return super().communicate(input, timeout)
                deadline = time.monotonic() + REACHED_SECONDS
                while not marker.exists() and self.poll() is None and time.monotonic() < deadline:
                    time.sleep(0.05)
                existed.append(marker.exists() and draft_support.draft_branch_exists(name))
                raise subprocess.TimeoutExpired(self.args, timeout)

        def body(inner):
            with tempfile.TemporaryDirectory() as temporary:
                root = temporary if home_gone else str(base / "worktrees")
                env = dict(self.env, HARNESS_WORKTREE_ROOT=root,
                           PATH=str(base) + os.pathsep + self.env["PATH"])
                draft_support.create_draft(inner, self.name, env, timeout=30)

        with mock.patch.object(subprocess, "Popen", TimesOutWhenReached):
            result = self._run_inner(body)
        self.assertEqual(existed, [True], "the create was not killed after its branch existed")
        self.assertEqual(result.failures, [])
        self.assertEqual(len(result.errors), 1, result.errors)
        self.assertIn("TimeoutExpired", result.errors[0][1])
        self._assert_nothing_left(name)
        self._assert_dead(int(marker.read_text(encoding="utf-8")))

    def test_a_create_killed_part_way_leaves_no_branch_or_working_tree(self):
        for step in KILLED_AFTER:
            with self.subTest(killed_after=step):
                self._new_name()
                self._interrupt(step, home_gone=False)

    def test_a_killed_create_is_removed_after_its_home_is_gone(self):
        self._interrupt("worktree", home_gone=True)

    def test_a_create_ends_with_the_test_process_it_belongs_to(self):
        base, marker = self._stalling_git("worktree")
        env = dict(self.env, PATH=str(base) + os.pathsep + self.env["PATH"])
        env[draft_support.RUN_TOKEN_ENV] = draft_support.RUN_TOKEN
        # As the runner starts and stops a test file: a session of its own, killed as a group.
        owner = subprocess.Popen([sys.executable, "-c", CREATE_IN_A_TEST_PROCESS, self.name],
                                 cwd=ROOT / "tests", env=env, start_new_session=True)
        try:
            deadline = time.monotonic() + REACHED_SECONDS
            while not marker.exists() and owner.poll() is None and time.monotonic() < deadline:
                time.sleep(0.05)
            self.assertTrue(marker.exists(), "the create never reached its git")
        finally:
            if owner.poll() is None:
                os.killpg(owner.pid, signal.SIGKILL)
            owner.wait()
        stalled = int(marker.read_text(encoding="utf-8"))
        try:
            self._assert_dead(stalled)
        except AssertionError:
            os.killpg(os.getpgid(stalled), signal.SIGKILL)
            raise

    def test_a_finished_draft_that_cannot_be_discarded_is_reported_and_still_removed(self):
        name = self.name

        def body(inner):
            created = draft_support.create_draft(inner, self.name, self.env, timeout=30)
            self.assertEqual(created.returncode, 0, created.stderr or created.stdout)
            admin = subprocess.run(
                ["git", "-C", json.loads(created.stdout)["path"], "rev-parse", "--git-dir"],
                capture_output=True, text=True, check=True).stdout.strip()
            next(Path(admin).rglob("state.json")).unlink()

        result = self._run_inner(body)
        self.assertEqual(result.errors, [])
        self.assertEqual(len(result.failures), 1, result.failures)
        self.assertIn("not-found", result.failures[0][1])
        self._assert_nothing_left(name)

    def test_removal_takes_only_the_exact_name_and_only_from_this_run(self):
        name = self.name
        longer =name + "-other"
        self.addCleanup(draft_support.remove_remains, longer)
        for branch in (name, longer):
            subprocess.run(["git", "-C", str(ROOT), "branch", "draft/" + branch, "HEAD"],
                           capture_output=True, text=True, check=True)
        draft_support.remove_remains(name)
        self.assertFalse(draft_support.draft_branch_exists(name))
        self.assertTrue(draft_support.draft_branch_exists(longer))
        foreign = draft_support.draft_name("guard-create-", draft_support.new_run_token())
        for refused in (foreign, "guard-create-", ""):
            with self.subTest(refused=refused), self.assertRaises(ValueError):
                draft_support.remove_remains(refused)

    def _remove_while_locked(self, refusals):
        """Remove a branch whose first ``refusals`` deletions meet a held ref lock, counting
        the deletions in ``self.tried``."""
        subprocess.run(["git", "-C", str(ROOT), "branch", "draft/" + self.name, "HEAD"],
                       capture_output=True, text=True, check=True)
        real, tried = subprocess.run, []

        def run(command, **options):
            if "-D" in command:
                tried.append(command)
                if len(tried) <= refusals:
                    return subprocess.CompletedProcess(command, 1, "", "cannot lock ref")
            return real(command, **options)

        with mock.patch.object(draft_support, "REMOVE_ATTEMPTS", 3), \
                mock.patch.object(subprocess, "run", run):
            try:
                draft_support.remove_remains(self.name)
            finally:
                self.tried = len(tried)

    def test_a_removal_that_works_on_any_attempt_is_no_failure(self):
        for refusals in (0, 2):
            with self.subTest(refusals=refusals):
                self._new_name()
                self._remove_while_locked(refusals)
                self.assertEqual(self.tried, refusals + 1)
                self._assert_nothing_left(self.name)

    def test_a_removal_that_never_works_is_reported_with_its_reason(self):
        with self.assertRaisesRegex(AssertionError, "cannot lock ref"):
            self._remove_while_locked(refusals=3)
        self.assertEqual(self.tried, 3)
        self.assertTrue(draft_support.draft_branch_exists(self.name))

    def test_a_create_refuses_a_name_of_another_run(self):
        with mock.patch.object(draft_support, "RUN_TOKEN", draft_support.new_run_token()), \
                self.assertRaises(ValueError):
            draft_support.create_draft(self, self.name, self.env, timeout=30)


if __name__ == "__main__":
    unittest.main()
