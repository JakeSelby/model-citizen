"""An orphan whose command group has no established identity keeps its slot while that group lives."""
import json
import os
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

SLEEP = "import time; time.sleep(30)"


def wait_for(read, predicate, timeout=8.0):
    deadline = time.monotonic() + timeout
    value = read()
    while time.monotonic() < deadline:
        if predicate(value):
            return value
        time.sleep(0.03)
        value = read()
    raise AssertionError("condition did not become true; last value: " + repr(value))


class CapacityGroupTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name).resolve()
        self.catalog = self.root / "suites.json"
        suite = {"version": 1, "parameters": {}, "expected_duration_seconds": 1,
                 "timeout_seconds": 20, "targets": ["installed"]}
        self.catalog.write_text(json.dumps({"schema_version": 1, "suites": [
            dict(suite, id="slow", argv=[sys.executable, "-c", SLEEP], cost_class="free"),
            dict(suite, id="quick", argv=[sys.executable, "-c", "pass"], cost_class="free"),
            dict(suite, id="paid-suite", argv=[sys.executable, "-c", SLEEP],
                 cost_class="spends_usage", cases=["case-one"])]}))
        self.supervisor = runs.RunSupervisor(self.root / "studio", self.catalog, 1,
                                             target_service=FixtureTargetService())
        self.addCleanup(self.supervisor.close)
        self.addCleanup(self.reap_workers)

    @staticmethod
    def reap_workers():
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline and any(
                process.poll() is None for process in runs._DETACHED_WORKERS.values()):
            time.sleep(0.02)
        for pid, process in list(runs._DETACHED_WORKERS.items()):
            if process.poll() is not None:
                runs._DETACHED_WORKERS.pop(pid, None)

    def held_group(self, process):
        self.addCleanup(lambda: process.poll() is None
                        and runs.terminate_owned_group(process.pid, process=process))
        return process

    def created(self, suite="slow"):
        with mock.patch.object(self.supervisor, "_admit_locked"):
            if suite != "paid-suite":
                return self.supervisor.start(suite, {}, "installed", "current")["run_id"]
            preview = self.supervisor.spend_preview(suite, {}, "installed", "current",
                                                    "0.2", "1", "api_credit")
            return self.supervisor.start(
                suite, {}, "installed", "current",
                confirmed=preview["confirmation_token"], max_budget_usd="0.2",
                spend_cap_usd="1", pricing_source="api_credit")["run_id"]

    def unidentified_orphan(self, suite="slow"):
        """Run the worker to an identity failure whose command group survives its stop."""
        run_id = self.created(suite)
        with self.supervisor.lock():
            record = self.supervisor._read(run_id)
            record.update(status="admitted", admission_token="a" * 32)
            self.supervisor._write(record)
            record.update(status="starting", runner_pid=os.getpid(),
                          runner_identity=runs.process_identity(os.getpid()))
            self.supervisor._write(record)
        launched = []
        real_popen = subprocess.Popen

        def capture(*args, **kwargs):
            launched.append(self.held_group(real_popen(*args, **kwargs)))
            return launched[-1]

        with mock.patch.object(run_worker.subprocess, "Popen", side_effect=capture), \
             mock.patch.object(run_worker, "process_identity", return_value=None), \
             mock.patch.object(run_worker, "terminate_owned_group", return_value=False):
            self.assertEqual(run_worker.execute(self.supervisor, run_id, "a" * 32), 1)
        return run_id, launched[0]

    def queued_quick_run(self):
        run_id = self.supervisor.start("quick", {}, "installed", "current")["run_id"]
        self.addCleanup(lambda: wait_for(lambda: self.supervisor.show(run_id),
                                         lambda item: item["status"] in runs.TERMINAL))
        return run_id

    def test_an_unidentified_command_group_holds_its_slot_until_it_disappears(self):
        run_id, command = self.unidentified_orphan()
        held = self.supervisor._read(run_id)
        self.assertEqual((held["status"], held["capacity_reserved"], held["capacity_group"]),
                         ("orphaned", True, command.pid))
        self.assertNotIn("command_pid", held)
        self.assertTrue(runs._group_exists(command.pid))
        queued = self.queued_quick_run()
        real_killpg = os.killpg
        sent = []

        def probe(pgid, number):
            sent.append((pgid, number))
            return real_killpg(pgid, number)

        with mock.patch.object(runs.os, "killpg", side_effect=probe):
            self.supervisor.reconcile_and_drain()
        self.assertEqual(self.supervisor.show(queued)["status"], "queued")
        self.assertTrue(self.supervisor._read(run_id)["capacity_reserved"])
        self.assertTrue(runs.terminate_owned_group(command.pid, process=command))
        with mock.patch.object(runs.os, "killpg", side_effect=probe):
            self.supervisor.reconcile_and_drain()
        # The group was never identified, so the supervisor may only probe it with signal 0.
        self.assertEqual({number for pgid, number in sent if pgid == command.pid}, {0})
        released = self.supervisor._read(run_id)
        self.assertNotIn("capacity_reserved", released)
        self.assertNotIn("capacity_group", released)
        self.assertNotEqual(self.supervisor.show(queued)["status"], "queued")

    def test_an_unidentified_paid_command_is_charged_once_when_its_group_disappears(self):
        run_id, command = self.unidentified_orphan("paid-suite")
        self.supervisor.reconcile_and_drain()
        held = self.supervisor._read(run_id)
        self.assertEqual((held["status"], held["capacity_group"]), ("orphaned", command.pid))
        self.assertNotIn("spend_actual", held)
        self.assertTrue(runs.terminate_owned_group(command.pid, process=command))
        self.supervisor.reconcile_and_drain()
        self.supervisor.reconcile_and_drain()
        final = self.supervisor._read(run_id)
        self.assertEqual((final["spend_actual"], final["spend_basis"], final["usage_ledger_state"]),
                         (1.0, "cap", "recorded"))
        self.assertNotIn("capacity_reserved", final)
        self.assertNotIn("capacity_group", final)
        self.assertEqual(final["reason"].count("spend assumed"), 1)
        rows = (self.root / "usage.jsonl").read_text(encoding="utf-8").splitlines()
        self.assertEqual(len(rows), 1)

    def test_an_unidentified_runner_group_holds_its_slot_until_it_disappears(self):
        real_popen = subprocess.Popen
        runners = []

        def substitute(command, **kwargs):
            if "harness_core.studio.run_worker" not in command:
                return real_popen(command, **kwargs)
            runners.append(self.held_group(real_popen(
                [sys.executable, "-c", SLEEP], stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)))
            return runners[-1]

        real_identity = runs.process_identity

        def unidentified(pid):
            return None if any(runner.pid == pid for runner in runners) else real_identity(pid)

        with mock.patch.object(runs.subprocess, "Popen", side_effect=substitute), \
             mock.patch.object(runs, "process_identity", side_effect=unidentified):
            run_id = self.supervisor.start("slow", {}, "installed", "current")["run_id"]
        held = self.supervisor._read(run_id)
        self.assertEqual((held["status"], held["capacity_group"]), ("orphaned", runners[0].pid))
        self.assertNotIn("runner_pid", held)
        self.assertNotIn("started_at", held)
        queued = self.queued_quick_run()
        self.supervisor.reconcile_and_drain()
        self.assertEqual(self.supervisor.show(queued)["status"], "queued")
        self.assertTrue(runs.terminate_owned_group(runners[0].pid, process=runners[0]))
        self.supervisor.reconcile_and_drain()
        released = self.supervisor._read(run_id)
        self.assertNotIn("capacity_group", released)
        self.assertNotIn("spend_actual", released)
        self.assertNotEqual(self.supervisor.show(queued)["status"], "queued")

    def test_the_public_record_never_shows_the_capacity_group(self):
        run_id, command = self.unidentified_orphan()
        self.assertTrue(self.supervisor.show(run_id)["capacity_reserved"])
        self.assertNotIn("capacity_group", self.supervisor.show(run_id))
        for record in self.supervisor.list():
            self.assertNotIn("capacity_group", record)
        self.assertTrue(runs.terminate_owned_group(command.pid, process=command))

    def test_the_validator_allows_the_group_only_on_a_reservation_without_a_command(self):
        run_id, command = self.unidentified_orphan()
        held = self.supervisor._read(run_id)
        self.assertTrue(runs.terminate_owned_group(command.pid, process=command))
        runs.RunSupervisor._validate_record(dict(held), run_id)
        unreserved = {name: value for name, value in held.items()
                      if name != "capacity_reserved"}
        with_command = dict(held, command_pid=command.pid, command_identity="ps:fixture")
        for label, invalid in (("no reservation", unreserved), ("with command", with_command)):
            with self.subTest(label), self.assertRaisesRegex(
                    runs.RunError, "only a reservation without a command identity"):
                runs.RunSupervisor._validate_record(dict(invalid), run_id)
        for value in (0, -1, 2 ** 31, True, "123", 1.5):
            with self.subTest(value=value), self.assertRaisesRegex(
                    runs.RunError, "invalid capacity_group"):
                runs.RunSupervisor._validate_record(dict(held, capacity_group=value), run_id)

    def test_a_command_pid_or_start_time_marks_the_command_started(self):
        self.assertFalse(runs.command_started({}))
        self.assertTrue(runs.command_started({"started_at": "2026-01-01T00:00:00Z"}))
        self.assertTrue(runs.command_started({"command_pid": 4242}))
        # A runner's group is not a command: a runner orphan may never have launched one.
        self.assertFalse(runs.command_started({"capacity_group": 4242}))

    def test_releasing_a_reservation_drops_its_group_and_nothing_else_moves_it(self):
        reserved = {"run_id": "r", "status": "orphaned", "reason": "fixture orphan",
                    "completed_at": "2026-01-01T00:00:00Z", "capacity_reserved": True,
                    "capacity_group": 4242}
        released = {name: value for name, value in reserved.items()
                    if name not in ("capacity_reserved", "capacity_group")}
        charged = dict(released, spend_actual=1.0, spend_basis="cap",
                       usage_ledger_state="pending",
                       reason="fixture orphan; spend assumed at the 1 USD cap")
        for current in (released, charged):
            with self.subTest(sorted(current)):
                self.assertTrue(run_store._legal_transition(reserved, current))
        ungrouped = {name: value for name, value in reserved.items() if name != "capacity_group"}
        for label, previous, current in (
                ("released but group kept", reserved, dict(released, capacity_group=4242)),
                ("group changed while held", reserved, dict(reserved, capacity_group=4343)),
                ("group dropped while held", reserved, ungrouped),
                ("group gained while held", ungrouped, reserved),
                ("group gained at release", ungrouped, dict(released, capacity_group=4242))):
            with self.subTest(label):
                self.assertFalse(run_store._legal_transition(previous, current))


if __name__ == "__main__":
    unittest.main()
