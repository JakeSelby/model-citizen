"""A run worker fails only a run it owns, and never frees a slot its command still holds."""
import json
import os
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from test_harness import harness  # noqa: F401  (puts lib/ on the import path)
from harness_core.studio import run_worker, runs
from studio_target_support import FixtureTargetService


class RunWorkerOwnershipTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name).resolve()
        self.catalog = self.root / "suites.json"
        self.state = self.root / "state"
        self.catalog.write_text(json.dumps({"schema_version": 1, "suites": [{
            "id": "fixture", "version": 1,
            "argv": [sys.executable, "-c", "import time; time.sleep(30)"],
            "parameters": {}, "cost_class": "free", "expected_duration_seconds": 1,
            "timeout_seconds": 60, "targets": ["installed"],
        }]}))
        self.supervisor = runs.RunSupervisor(self.state, self.catalog, 1,
                                             target_service=FixtureTargetService())
        self.addCleanup(self.supervisor.close)
        with mock.patch.object(self.supervisor, "_admit_locked"):
            self.run_id = self.supervisor.start("fixture", {}, "installed", "current")["run_id"]

    def starting(self, runner_pid):
        token = "a" * 32
        with self.supervisor.lock():
            record = self.supervisor._read(self.run_id)
            record["status"] = "admitted"
            record["admission_token"] = token
            self.supervisor._write(record)
            record["status"] = "starting"
            record["runner_pid"] = runner_pid
            record["runner_identity"] = runs.process_identity(runner_pid)
            self.supervisor._write(record)
        return token

    def worker_main(self, token):
        arguments = ["--state-root", str(self.state), "--catalog", str(self.catalog),
                     "--run-id", self.run_id, "--max-running", "1", "--admission-token", token]
        with mock.patch.object(run_worker, "execute",
                               side_effect=runs.RunError("fixture read failure")):
            return run_worker.main(arguments)

    def test_a_worker_without_the_handoff_cannot_fail_the_run(self):
        self.starting(os.getppid())
        self.assertEqual(self.worker_main("b" * 32), 2)
        self.assertEqual(self.supervisor.show(self.run_id)["status"], "starting")

    def test_the_worker_holding_the_handoff_still_records_its_failure(self):
        token = self.starting(os.getppid())
        self.assertEqual(self.worker_main(token), 2)
        record = self.supervisor.show(self.run_id)
        self.assertEqual(record["status"], "failed")
        self.assertIn("fixture read failure", record["reason"])

    def test_a_command_that_survives_a_failed_running_write_keeps_its_slot(self):
        token = self.starting(os.getpid())
        launched = []
        real_popen = subprocess.Popen
        original_write = self.supervisor._write

        def capture(*args, **kwargs):
            process = real_popen(*args, **kwargs)
            launched.append(process)
            return process

        def fail_running(record):
            if record.get("status") == "running":
                raise runs.RunError("fixture state failure")
            return original_write(record)

        def reap():
            for process in launched:
                try:
                    os.killpg(process.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
                process.wait(timeout=5)

        self.addCleanup(reap)
        with mock.patch.object(run_worker.subprocess, "Popen", side_effect=capture), \
                mock.patch.object(self.supervisor, "_write", side_effect=fail_running), \
                mock.patch.object(run_worker, "terminate_owned_group", return_value=False):
            self.assertEqual(run_worker.execute(self.supervisor, self.run_id, token), 1)
        record = self.supervisor._read(self.run_id)
        self.assertEqual(record["status"], "orphaned")
        self.assertIs(record.get("capacity_reserved"), True)
        self.assertEqual(record["command_pid"], launched[0].pid)
        self.supervisor.reconcile_and_drain()
        self.assertIs(self.supervisor._read(self.run_id).get("capacity_reserved"), True)
        reap()
        deadline = time.monotonic() + 5
        while runs._group_exists(launched[0].pid) and time.monotonic() < deadline:
            time.sleep(0.02)
        self.supervisor.reconcile_and_drain()
        self.assertNotIn("capacity_reserved", self.supervisor._read(self.run_id))


if __name__ == "__main__":
    unittest.main()
