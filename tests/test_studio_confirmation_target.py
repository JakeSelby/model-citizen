"""A paid confirmation can bind the built target's content, and `start` refuses a different one."""
import concurrent.futures
import json
import os
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

import test_harness  # noqa: F401  (puts lib/ on the import path)
from harness_core.studio import runs
from studio_target_support import FixtureTargetService


class GitTargetService:
    """Builds a one-file git checkout; every build is a new commit, as a worktree snapshot is."""

    def __init__(self):
        self.content = "previewed\n"
        self.builds = 0
        self.repository = None

    def build(self, kind, ref, destination):
        value = FixtureTargetService().build(kind, ref, destination)
        source = Path(value["source_path"])
        self.builds += 1
        stamp = "2026-01-01T00:00:%02d+00:00" % self.builds
        environment = dict(os.environ, GIT_AUTHOR_DATE=stamp, GIT_COMMITTER_DATE=stamp)
        (source / "tracked.txt").write_text(self.content, encoding="utf-8")
        for argv in (["init", "-q"], ["add", "tracked.txt"],
                     ["-c", "user.name=Test", "-c", "user.email=test",
                      "commit", "-qm", "snapshot"]):
            subprocess.run(["git", "-C", str(source)] + argv, check=True, env=environment)
        value["revision"] = subprocess.run(
            ["git", "-C", str(source), "rev-parse", "HEAD"], capture_output=True, text=True,
            check=True).stdout.strip()
        return value


class ConfirmationTargetTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name).resolve()
        self.catalog = self.root / "suites.json"
        self.catalog.write_text(json.dumps({
            "schema_version": 1,
            "suites": [{
                "id": "paid-suite", "version": 1,
                "argv": [sys.executable, "-c", "raise SystemExit(0)"],
                "parameters": {}, "cost_class": "spends_usage",
                "expected_duration_seconds": 1, "timeout_seconds": 20,
                "targets": ["installed"], "cases": ["case-one"],
            }],
        }), encoding="utf-8")

    def supervisor(self, service):
        supervisor = runs.RunSupervisor(self.root / "studio", self.catalog, 1,
                                        target_service=service)
        self.addCleanup(supervisor.close)
        return supervisor

    @staticmethod
    def preview(supervisor, **bound):
        return supervisor.spend_preview("paid-suite", {}, "installed", "current",
                                        0.2, 1.0, "api_credit", **bound)

    @staticmethod
    def start(supervisor, token):
        with mock.patch.object(supervisor, "_admit_locked"):
            return supervisor.start("paid-suite", {}, "installed", "current", confirmed=token,
                                    max_budget_usd=0.2, spend_cap_usd=1.0,
                                    pricing_source="api_credit")

    def previewed_identity(self, service):
        built = service.build("installed", "current", self.root / "preview-build")
        return runs.built_target_identity(built)

    def confirmation(self, supervisor, token):
        path = supervisor.state_root / "confirmations" / supervisor._confirmation_name(token)
        return json.loads(path.read_text(encoding="utf-8")) if path.exists() else None

    def test_unchanged_content_launches_although_the_commit_id_differs(self):
        service = GitTargetService()
        supervisor = self.supervisor(service)
        identity = self.previewed_identity(service)
        token = self.preview(supervisor, target_identity=identity)["confirmation_token"]

        started = self.start(supervisor, token)

        self.assertEqual(started["status"], "queued")
        self.assertEqual(self.confirmation(supervisor, token), None)
        self.assertEqual(service.builds, 2)

    def test_changed_content_is_refused_without_a_run_and_the_token_stays_usable(self):
        service = GitTargetService()
        supervisor = self.supervisor(service)
        identity = self.previewed_identity(service)
        token = self.preview(supervisor, target_identity=identity)["confirmation_token"]
        self.assertEqual(self.confirmation(supervisor, token)["target_identity"], identity)
        service.content = "changed after the preview\n"

        with self.assertRaisesRegex(runs.RunError,
                                    r"^target changed since the preview; preview again$"):
            self.start(supervisor, token)

        self.assertEqual(supervisor.list(), [])
        self.assertEqual(os.listdir(str(supervisor.state_root / "preparations")), [])
        self.assertEqual(os.listdir(str(supervisor.targets_dir)), [])
        self.assertIsNotNone(self.confirmation(supervisor, token))
        service.content = "previewed\n"
        self.assertEqual(self.start(supervisor, token)["status"], "queued")

    def test_a_stalled_identity_check_does_not_hold_the_supervisor_lock(self):
        service = GitTargetService()
        supervisor = self.supervisor(service)
        token = self.preview(
            supervisor, target_identity=self.previewed_identity(service))["confirmation_token"]
        original = runs.built_target_identity
        entered, release, listed = threading.Event(), threading.Event(), threading.Event()

        def stalled(prepared):
            entered.set()
            if not release.wait(timeout=30):
                raise AssertionError("the test did not release the held identity check")
            return original(prepared)

        # The run store belongs to the thread that opened it, so each thread has a supervisor.
        def start():
            own = runs.RunSupervisor(self.root / "studio", self.catalog, 1, target_service=service)
            try:
                return self.start(own, token)
            finally:
                own.close()

        def observe():
            own = runs.RunSupervisor(self.root / "studio", self.catalog, 1, target_service=service)
            try:
                own.list()
                listed.set()
            finally:
                own.close()

        with mock.patch.object(runs, "built_target_identity", side_effect=stalled), \
                concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
            try:
                starting = pool.submit(start)
                self.assertTrue(entered.wait(timeout=20))
                observing = pool.submit(observe)
                self.assertTrue(listed.wait(timeout=10),
                                "another caller waited for the lock behind the identity check")
            finally:
                release.set()
            observing.result(timeout=20)
            self.assertEqual(starting.result(timeout=20)["status"], "queued")

    def test_a_confirmation_bound_while_the_target_builds_is_refused(self):
        service = GitTargetService()
        supervisor = self.supervisor(service)
        token = self.preview(supervisor)["confirmation_token"]
        path = supervisor.state_root / "confirmations" / supervisor._confirmation_name(token)
        original = service.build

        def binding_build(*args):
            built = original(*args)
            value = json.loads(path.read_text(encoding="utf-8"))
            value["target_identity"] = {"tree": "a" * 40, "config_digest": "a" * 64}
            path.write_text(json.dumps(value), encoding="utf-8")
            return built

        with mock.patch.object(service, "build", side_effect=binding_build), \
                self.assertRaisesRegex(runs.RunError, "target changed since the preview"):
            self.start(supervisor, token)
        self.assertEqual(supervisor.list(), [])

    def test_a_confirmation_without_a_target_identity_keeps_its_shape_and_behaviour(self):
        supervisor = self.supervisor(FixtureTargetService())
        token = self.preview(supervisor)["confirmation_token"]
        self.assertEqual(set(self.confirmation(supervisor, token)),
                         {"schema_version", "request_digest", "created_at"})

        with mock.patch.object(runs, "built_target_identity") as identity:
            started = self.start(supervisor, token)

        identity.assert_not_called()
        self.assertEqual(started["status"], "queued")

    def test_a_malformed_target_identity_is_refused_at_issue_and_at_check(self):
        supervisor = self.supervisor(FixtureTargetService())
        with self.assertRaisesRegex(runs.RunError, "target identity is invalid"):
            self.preview(supervisor, target_identity={"tree": "not-a-tree",
                                                      "config_digest": "a" * 64})
        token = self.preview(supervisor)["confirmation_token"]
        path = supervisor.state_root / "confirmations" / supervisor._confirmation_name(token)
        value = json.loads(path.read_text(encoding="utf-8"))
        value["target_identity"] = {"tree": "a" * 40}
        path.write_text(json.dumps(value), encoding="utf-8")
        with self.assertRaisesRegex(runs.RunError, "does not match the exact displayed request"):
            self.start(supervisor, token)

    def test_an_unreadable_built_source_cannot_satisfy_a_bound_confirmation(self):
        built = FixtureTargetService().build("installed", "current", self.root / "not-git")
        with self.assertRaisesRegex(runs.RunError, "run target identity is unavailable"):
            runs.built_target_identity(built)
        self.assertIsNone(runs.built_target_identity({"revision": "a" * 40}))


if __name__ == "__main__":
    unittest.main()
