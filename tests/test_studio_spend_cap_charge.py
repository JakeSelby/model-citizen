"""A paid run that ends with no readable spend result is charged its whole-run cap."""
import contextlib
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

from test_harness import harness  # noqa: F401  (puts lib/ on the path)
from harness_core.studio import run_store, run_worker, runs
from studio_target_support import FixtureTargetService


class SpendCapChargeTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name).resolve()
        self.catalog = self.root / "suites.json"
        self.catalog.write_text(json.dumps({"schema_version": 1, "suites": [{
            "id": "paid-suite", "version": 1,
            "argv": [sys.executable, "-c", "import time; time.sleep(30)"],
            "parameters": {}, "cost_class": "spends_usage", "expected_duration_seconds": 1,
            "timeout_seconds": 20, "targets": ["installed"], "cases": ["case-one"]}]}))
        self.supervisor = runs.RunSupervisor(self.root / "studio", self.catalog, 1,
                                             target_service=FixtureTargetService())
        self.addCleanup(self.supervisor.close)

    def created(self):
        preview = self.supervisor.spend_preview("paid-suite", {}, "installed", "current",
                                                "0.2", "1", "api_credit")
        with mock.patch.object(self.supervisor, "_admit_locked"):
            return self.supervisor.start(
                "paid-suite", {}, "installed", "current",
                confirmed=preview["confirmation_token"], max_budget_usd="0.2",
                spend_cap_usd="1", pricing_source="api_credit")["run_id"]

    def process(self):
        process = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"],
                                   start_new_session=True)
        self.addCleanup(lambda: process.poll() is None
                        and runs.terminate_owned_group(process.pid, process=process))
        return process, runs.process_identity(process.pid)

    def gone(self):
        process, identity = self.process()
        self.assertTrue(runs.terminate_owned_group(process.pid, process=process))
        return process.pid, identity

    def running(self, run_id, runner, command, started=True):
        """Walk a created run to running (or starting) under the given runner and command."""
        with self.supervisor.lock():
            record = self.supervisor._read(run_id)
            record.update(status="admitted", admission_token="a" * 32)
            self.supervisor._write(record)
            record.update(status="starting", runner_pid=runner[0], runner_identity=runner[1])
            self.supervisor._write(record)
            if started:
                record.pop("admission_token")
                record.update(status="running", command_pid=command[0],
                              command_identity=command[1], started_at=runs.utc_now())
                self.supervisor._write(record)
            return record

    def reserved_orphan(self, run_id, command, started=True):
        record = self.running(run_id, command, command, started)
        with self.supervisor.lock():
            record.pop("admission_token", None)
            record.update(status="orphaned", completed_at=runs.utc_now(),
                          reason="fixture orphan", capacity_reserved=True)
            if not started:
                record.pop("runner_pid")
                record.pop("runner_identity")
            self.supervisor._write(record)

    def report(self, run_id, spend):
        path = self.root / "studio" / "runs" / run_id / "spend-result.json"
        path.write_text(json.dumps({
            "schema_version": 1, "run_id": run_id, "spend_usd": spend, "stop_reason": None,
            "cases": [{"id": "case-one", "status": "completed", "spend_usd": spend}]}))
        path.chmod(0o600)

    def assert_charged(self, run_id, status):
        final = self.supervisor.show(run_id)
        self.assertEqual((final["status"], final["spend_actual"], final["spend_basis"]),
                         (status, 1.0, "cap"))
        self.assertEqual(final["usage_ledger_state"], "recorded")
        self.assertIn("spend assumed at the 1 USD cap", final["reason"])
        self.assertNotIn("capacity_reserved", final)
        return final

    def test_a_recovered_orphan_whose_group_is_gone_is_charged_its_cap(self):
        run_id = self.created()
        self.running(run_id, self.gone(), self.gone())
        self.supervisor.reconcile_and_drain()
        final = self.assert_charged(run_id, "orphaned")
        self.assertIn("supervisor or command identity was not recoverable", final["reason"])

    def test_a_recovered_orphan_keeps_a_readable_result(self):
        run_id = self.created()
        self.running(run_id, self.gone(), self.gone())
        self.report(run_id, 0.25)
        self.supervisor.reconcile_and_drain()
        final = self.supervisor.show(run_id)
        self.assertEqual((final["status"], final["spend_actual"]), ("orphaned", 0.25))
        self.assertNotIn("spend_basis", final)
        self.assertEqual(final["usage_ledger_state"], "recorded")

    def test_releasing_a_reservation_settles_the_spend_in_the_same_write(self):
        for release in ("_recover_locked", "_admit_locked"):
            with self.subTest(release=release):
                run_id = self.created()
                process, identity = self.process()
                self.reserved_orphan(run_id, (process.pid, identity))
                with self.supervisor.lock():
                    getattr(self.supervisor, release)()
                held = self.supervisor.show(run_id)
                self.assertTrue(held["capacity_reserved"])
                self.assertNotIn("spend_actual", held)
                self.assertTrue(runs.terminate_owned_group(process.pid, process=process))
                with self.supervisor.lock():
                    getattr(self.supervisor, release)()
                self.assert_charged(run_id, "orphaned")
                history = self.supervisor.history.get(run_id)
                self.assertEqual(history["spend"]["basis"], "cap")

    def test_a_reserved_orphan_that_never_started_is_released_without_a_charge(self):
        run_id = self.created()
        process, identity = self.process()
        self.reserved_orphan(run_id, (process.pid, identity), started=False)
        with self.supervisor.lock():
            self.supervisor._recover_locked()
        final = self.supervisor.show(run_id)
        self.assertNotIn("capacity_reserved", final)
        for name in ("spend_actual", "spend_basis", "usage_ledger_state"):
            self.assertNotIn(name, final)

    def test_cancelling_an_unrecoverable_run_whose_group_is_gone_charges_its_cap(self):
        run_id = self.created()
        self.running(run_id, self.gone(), self.gone())
        self.supervisor.cancel(run_id)
        final = self.assert_charged(run_id, "orphaned")
        self.assertIn("run ownership could not be recovered", final["reason"])

    def test_a_cancel_before_the_command_starts_charges_nothing(self):
        run_id = self.created()
        self.supervisor.cancel(run_id)
        final = self.supervisor.show(run_id)
        self.assertEqual(final["status"], "cancelled")
        self.assertNotIn("spend_actual", final)

    def test_an_identity_failure_after_spawn_charges_its_cap_once_stopped(self):
        run_id = self.created()
        self.running(run_id, (os.getpid(), runs.process_identity(os.getpid())), None,
                     started=False)
        with mock.patch.object(run_worker, "process_identity", return_value=None):
            self.assertEqual(run_worker.execute(self.supervisor, run_id, "a" * 32), 1)
        final = self.assert_charged(run_id, "failed")
        self.assertIn("suite process identity could not be established", final["reason"])

    def refuse_the_running_write(self):
        original = self.supervisor._write

        def write(record):
            if record.get("status") == "running":
                raise runs.RunError("fixture state failure")
            return original(record)
        return mock.patch.object(self.supervisor, "_write", side_effect=write)

    def test_a_command_stopped_after_a_failed_running_write_charges_its_cap(self):
        run_id = self.created()
        self.running(run_id, (os.getpid(), runs.process_identity(os.getpid())), None,
                     started=False)
        with self.refuse_the_running_write(), self.assertRaises(runs.RunError):
            run_worker.execute(self.supervisor, run_id, "a" * 32)
        final = self.assert_charged(run_id, "failed")
        self.assertIn("run worker failed: fixture state failure", final["reason"])
        self.assertIn("started_at", final)

    def test_a_command_that_survives_a_failed_running_write_is_charged_at_release(self):
        run_id = self.created()
        self.running(run_id, (os.getpid(), runs.process_identity(os.getpid())), None,
                     started=False)
        launched = []
        real_popen = subprocess.Popen

        def capture(*args, **kwargs):
            launched.append(real_popen(*args, **kwargs))
            return launched[-1]

        def reap():
            for process in launched:
                with contextlib.suppress(ProcessLookupError):
                    os.killpg(process.pid, signal.SIGKILL)
                process.wait(timeout=5)

        self.addCleanup(reap)
        with mock.patch.object(run_worker.subprocess, "Popen", side_effect=capture), \
                self.refuse_the_running_write(), \
                mock.patch.object(run_worker, "terminate_owned_group", return_value=False):
            self.assertEqual(run_worker.execute(self.supervisor, run_id, "a" * 32), 1)
        held = self.supervisor._read(run_id)
        self.assertEqual((held["status"], held.get("capacity_reserved")), ("orphaned", True))
        self.assertNotIn("spend_actual", held)
        reap()
        deadline = time.monotonic() + 5
        while runs._group_exists(launched[0].pid) and time.monotonic() < deadline:
            time.sleep(0.02)
        self.supervisor.reconcile_and_drain()
        self.assert_charged(run_id, "orphaned")

    def test_a_worker_failure_after_the_command_started_charges_its_cap(self):
        run_id = self.created()
        self.running(run_id, self.gone(), self.gone())
        self.supervisor.fail(run_id, "run worker failed: fixture")
        final = self.assert_charged(run_id, "failed")
        self.assertTrue(final["reason"].startswith("run worker failed: fixture; "))
        rows = [json.loads(line) for line in
                (self.root / "usage.jsonl").read_text(encoding="utf-8").splitlines()]
        self.assertEqual([(row["run_id"], row["spend_usd"], row["spend_basis"]) for row in rows],
                         [(run_id, 1.0, "cap")])

    def test_a_worker_failure_after_the_command_started_keeps_a_readable_result(self):
        run_id = self.created()
        self.running(run_id, self.gone(), self.gone())
        self.report(run_id, 0.25)
        self.supervisor.fail(run_id, "run worker failed: fixture")
        final = self.supervisor.show(run_id)
        self.assertEqual((final["status"], final["spend_actual"], final["usage_ledger_state"]),
                         ("failed", 0.25, "recorded"))
        self.assertNotIn("spend_basis", final)

    def test_a_worker_failure_before_the_command_started_charges_nothing(self):
        run_id = self.created()
        self.running(run_id, self.gone(), None, started=False)
        self.supervisor.fail(run_id, "run worker failed: fixture")
        final = self.supervisor.show(run_id)
        self.assertEqual(final["status"], "failed")
        for name in ("spend_actual", "spend_basis", "usage_ledger_state"):
            self.assertNotIn(name, final)
        self.assertFalse((self.root / "usage.jsonl").exists())

    def test_a_worker_failure_with_a_live_group_charges_once_at_release(self):
        run_id = self.created()
        process, identity = self.process()
        self.running(run_id, self.gone(), (process.pid, identity))
        self.supervisor.fail(run_id, "run worker failed: fixture")
        held = self.supervisor.show(run_id)
        self.assertEqual((held["status"], held["capacity_reserved"]), ("orphaned", True))
        self.assertNotIn("spend_actual", held)
        self.assertTrue(runs.terminate_owned_group(process.pid, process=process))
        self.supervisor.reconcile_and_drain()
        self.supervisor.reconcile_and_drain()
        final = self.assert_charged(run_id, "orphaned")
        self.assertEqual(final["reason"].count("spend assumed"), 1)
        rows = (self.root / "usage.jsonl").read_text(encoding="utf-8").splitlines()
        self.assertEqual(len(rows), 1)

    def test_the_spend_basis_is_only_cap_and_only_beside_actual_paid_spend(self):
        run_id = self.created()
        self.running(run_id, self.gone(), self.gone())
        self.supervisor.reconcile_and_drain()
        charged = self.supervisor._read(run_id)
        runs.RunSupervisor._validate_record(dict(charged), run_id)
        reported = {name: value for name, value in charged.items() if name != "spend_basis"}
        runs.RunSupervisor._validate_record(dict(reported), run_id)
        without_spend = {name: value for name, value in charged.items()
                         if name not in ("spend_actual", "usage_ledger_state")}
        free = {name: value for name, value in charged.items() if name != "usage_ledger_state"}
        free.update(cost_class="free", spend_estimate=None, spend_cap=None,
                    pricing_identity=None)
        free["canonical_run_digest"] = run_store._canonical_run_digest(free)
        runs.RunSupervisor._validate_record(
            {name: value for name, value in free.items() if name != "spend_basis"}, run_id)
        for label, invalid in (("other value", dict(charged, spend_basis="estimate")),
                               ("no actual spend", without_spend), ("free run", free)):
            with self.subTest(label), self.assertRaises(runs.RunError):
                runs.RunSupervisor._validate_record(dict(invalid), run_id)


if __name__ == "__main__":
    unittest.main()
