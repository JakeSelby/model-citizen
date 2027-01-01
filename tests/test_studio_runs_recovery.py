"""Run recovery tolerates interrupted writers, and malformed catalogs and output fail cleanly."""
import json
import os
import sys
import tempfile
import time
import unittest
import uuid
from pathlib import Path
from unittest import mock

from test_harness import harness  # noqa: F401  (puts lib/ on the import path)
from harness_core.studio import runs
from studio_target_support import FixtureTargetService
from test_studio_runs import wait_for


class StudioRunRecoveryTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name).resolve()
        self.catalog_path = self.root / "suites.json"
        self.state = self.root / "state"
        self.write_catalog([self.suite()])

    def tearDown(self):
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline and any(
                process.poll() is None for process in runs._DETACHED_WORKERS.values()):
            time.sleep(0.02)
        for pid, process in list(runs._DETACHED_WORKERS.items()):
            if process.poll() is not None:
                runs._DETACHED_WORKERS.pop(pid, None)

    def write_catalog(self, suites):
        self.catalog_path.write_text(json.dumps({"schema_version": 1, "suites": suites}))

    @staticmethod
    def suite(script="pass", **changes):
        value = {
            "id": "fixture", "version": 1, "argv": [sys.executable, "-c", script],
            "parameters": {}, "cost_class": "free", "expected_duration_seconds": 1,
            "timeout_seconds": 30, "targets": ["installed"],
        }
        value.update(changes)
        return value

    def supervisor(self):
        supervisor = runs.RunSupervisor(self.state, self.catalog_path, 1,
                                        target_service=FixtureTargetService())
        self.addCleanup(supervisor.close)
        return supervisor

    def dead_reservation(self, run_id):
        path = self.state / "preparations" / (run_id + ".json")
        path.write_text(json.dumps({
            "schema_version": 1, "run_id": run_id, "owner_pid": 99999999,
            "owner_identity": "dead-owner", "queue_sequence": 999,
            "created_at": "2026-09-28T00:00:00Z", "confirmation_token": None,
            "request_digest": None,
        }), encoding="utf-8")
        path.chmod(0o600)
        return path

    def test_an_abandoned_reservation_temporary_is_removed_and_others_still_refused(self):
        supervisor = self.supervisor()
        preparations = self.state / "preparations"
        abandoned = preparations / ("." + str(uuid.uuid4()) + ".json." + uuid.uuid4().hex)
        abandoned.write_text("{", encoding="utf-8")
        self.assertEqual(supervisor.list(), [])
        self.assertFalse(abandoned.exists())
        stray = preparations / "unexpected.txt"
        stray.write_text("", encoding="utf-8")
        with self.assertRaisesRegex(runs.RunError, "unsafe entry"):
            supervisor.list()

    def test_a_dead_preparation_with_an_empty_run_directory_is_cleaned_up(self):
        supervisor = self.supervisor()
        with mock.patch.object(supervisor, "_admit_locked"):
            kept = supervisor.start("fixture", {}, "installed", "current")
        run_id = str(uuid.uuid4())
        (self.state / "runs" / run_id).mkdir(mode=0o700)
        (self.state / "targets" / run_id).mkdir()
        reservation = self.dead_reservation(run_id)
        listed = supervisor.list()
        self.assertEqual([item["run_id"] for item in listed], [kept["run_id"]])
        self.assertFalse((self.state / "runs" / run_id).exists())
        self.assertFalse((self.state / "targets" / run_id).exists())
        self.assertFalse(reservation.exists())

    def test_a_cache_write_failure_after_the_authority_commit_keeps_the_run(self):
        supervisor = self.supervisor()
        real = runs._atomic_json
        failed = []

        def flaky(directory_fd, name, value):
            if name == "run.json" and not failed:
                failed.append(name)
                raise OSError("fixture cache write failure")
            return real(directory_fd, name, value)

        with mock.patch.object(runs, "_atomic_json", side_effect=flaky), \
                mock.patch.object(supervisor, "_admit_locked"), \
                self.assertRaisesRegex(OSError, "fixture cache write failure"):
            supervisor.start("fixture", {}, "installed", "current")
        run_id = next((self.state / "runs").iterdir()).name
        self.assertTrue((self.state / "targets" / run_id).is_dir())
        with mock.patch.object(supervisor, "_admit_locked"):
            listed = supervisor.list()
        self.assertEqual([(item["run_id"], item["status"]) for item in listed],
                         [(run_id, "queued")])
        self.assertTrue((self.state / "runs" / run_id / "run.json").is_file())
        self.assertEqual(list((self.state / "preparations").iterdir()), [])
        self.assertEqual(supervisor.history.get(run_id)["run_id"], run_id)

    def test_polling_unchanged_runs_writes_nothing_to_the_index(self):
        supervisor = self.supervisor()
        with mock.patch.object(supervisor, "_admit_locked"):
            created = supervisor.start("fixture", {}, "installed", "current")
            supervisor.list()
            before = supervisor.history.connection.total_changes
            for _ in range(3):
                supervisor.show(created["run_id"])
                supervisor.list()
        self.assertEqual(supervisor.history.connection.total_changes, before)

    def test_read_only_list_skips_a_run_removed_during_the_scan(self):
        supervisor = self.supervisor()
        with mock.patch.object(supervisor, "_admit_locked"):
            first = supervisor.start("fixture", {}, "installed", "current")
            second = supervisor.start("fixture", {}, "installed", "current")
        real = runs._open_readonly_directory

        def vanish(parent_fd, name):
            if name == second["run_id"]:
                raise FileNotFoundError(name)
            return real(parent_fd, name)

        with mock.patch.object(runs, "_open_readonly_directory", side_effect=vanish):
            listed = runs.read_only_list(self.state)
        self.assertEqual([item["run_id"] for item in listed], [first["run_id"]])

    def test_malformed_catalog_members_are_catalog_errors(self):
        for changes in ({"targets": [{}]}, {"cases": [[]]},
                        {"parameters": {"name": {"kind": "pattern", "pattern": "[a-z]+",
                                                 "values": None}},
                         "argv": [sys.executable, "-c", "pass", "{param:name}"]}):
            with self.subTest(changes=changes):
                self.write_catalog([self.suite(**changes)])
                with self.assertRaises(runs.RunError):
                    runs.SuiteCatalog.load(self.catalog_path)
        self.write_catalog([self.suite(
            parameters={"name": {"kind": "pattern", "pattern": "[a-z]+"}},
            argv=[sys.executable, "-c", "pass", "{param:name}"])])
        self.assertIsNotNone(runs.SuiteCatalog.load(self.catalog_path).get("fixture"))

    def test_output_cursor_resumes_past_a_stray_continuation_byte(self):
        script = "import sys; sys.stdout.buffer.write(b'A\\x80B\\xe2\\x82\\xacC'); sys.stdout.flush()"
        self.write_catalog([self.suite(script=script)])
        supervisor = self.supervisor()
        created = supervisor.start("fixture", {}, "installed", "current")
        wait_for(lambda: supervisor.show(created["run_id"]),
                 lambda item: item["status"] in runs.TERMINAL)
        chunks, cursor = [], 0
        for _ in range(10):
            value = supervisor.read_output(created["run_id"], "stdout", cursor=cursor, limit=1)
            chunks.append(value["chunk"])
            cursor = value["next_cursor"]
            if value["eof"]:
                break
        self.assertEqual("".join(chunks), "A�B€C")
        for inside in (4, 5):
            with self.subTest(cursor=inside), \
                    self.assertRaisesRegex(runs.RunError, "UTF-8 boundary"):
                supervisor.read_output(created["run_id"], "stdout", cursor=inside, limit=1)


if __name__ == "__main__":
    unittest.main()
