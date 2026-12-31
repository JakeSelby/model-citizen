"""Run history appends never leave an intent that recovery cannot finish."""
import json
import os
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from test_harness import harness  # noqa: F401  (puts lib/ on the import path)
from harness_core.studio import run_store, runs
from studio_target_support import FixtureTargetService


class RunStoreDurabilityTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name).resolve()
        self.state = self.root / "state"

    def open_directory(self, path):
        descriptor = os.open(str(path), os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        self.addCleanup(os.close, descriptor)
        return descriptor

    def test_a_line_already_present_is_synced_before_recovery_trusts_it(self):
        self.root.joinpath("history").mkdir()
        directory = self.open_directory(self.root / "history")
        line = b'{"line":1}\n'
        path = self.root / "history" / "ledger.jsonl"
        path.write_bytes(line)
        path.chmod(0o600)
        synced = []

        def record(descriptor):
            # The file's descriptor is closed by the time the append returns: read it here.
            synced.append(os.fstat(descriptor).st_ino)

        with mock.patch.object(run_store, "_sync", side_effect=record):
            run_store._ensure_append(directory, "ledger.jsonl", 0, line)
        self.assertEqual(synced, [path.stat().st_ino, os.fstat(directory).st_ino],
                         "the ledger file is synced first, then its directory")

    def supervisor(self):
        catalog = self.root / "suites.json"
        catalog.write_text(json.dumps({"schema_version": 1, "suites": [{
            "id": "fixture", "version": 1, "argv": [sys.executable, "-c", "pass"],
            "parameters": {}, "cost_class": "free", "expected_duration_seconds": 1,
            "timeout_seconds": 10, "targets": ["installed"],
        }]}))
        supervisor = runs.RunSupervisor(self.state, catalog,
                                        target_service=FixtureTargetService())
        self.addCleanup(supervisor.close)
        return supervisor

    def queued(self, supervisor, count=1):
        with mock.patch.object(supervisor, "_admit_locked"):
            return [supervisor.start("fixture", {}, "installed", "current")["run_id"]
                    for _ in range(count)]

    def test_an_append_beyond_the_authority_limit_is_refused_before_its_intent(self):
        supervisor = self.supervisor()
        run_id = self.queued(supervisor, 10)[0]
        authority = (self.state / run_store.AUTHORITY_NAME).stat().st_size
        sidecar = (self.state / "runs" / run_id / run_store.SIDECAR_NAME).stat().st_size
        self.assertLess(2 * sidecar + 64, authority)
        record = supervisor._read(run_id)
        record["status"] = "cancelled"
        record["completed_at"] = runs.utc_now()
        with mock.patch.object(run_store, "MAX_SOURCE_BYTES", authority + 16):
            with self.assertRaisesRegex(runs.RunError, "size limit"):
                supervisor._write(record)
            self.assertFalse((self.state / run_store.APPEND_INTENT_NAME).exists())
            self.assertEqual(supervisor._read(run_id)["status"], "queued")
            self.assertEqual(len(supervisor._records()), 10)

    def test_an_intent_larger_than_one_record_still_recovers(self):
        supervisor = self.supervisor()
        run_id = self.queued(supervisor)[0]
        record = supervisor._read(run_id)
        record["status"] = "cancelled"
        record["completed_at"] = runs.utc_now()
        record["reason"] = '"' * (1536 * 1024)
        with mock.patch.object(run_store, "_apply_append_intent",
                               side_effect=run_store.RunStoreError("simulated stop")):
            with self.assertRaises(runs.RunError):
                supervisor._write(record)
        intent = self.state / run_store.APPEND_INTENT_NAME
        self.assertGreater(intent.stat().st_size, run_store.MAX_RECORD_BYTES)
        recovered = supervisor._read(run_id)
        self.assertFalse(intent.exists())
        self.assertEqual(recovered["status"], "cancelled")
        self.assertEqual(recovered["reason"], record["reason"])

    def test_a_failed_migration_rolls_back_its_schema_changes(self):
        self.state.mkdir(mode=0o700)
        path = self.state / run_store.DATABASE_NAME
        connection = sqlite3.connect(str(path))
        connection.execute(
            "CREATE TABLE runs (run_id TEXT PRIMARY KEY, source_kind TEXT NOT NULL, "
            "source_path TEXT NOT NULL, suite_id TEXT NOT NULL, status TEXT NOT NULL, "
            "record_json TEXT NOT NULL, source_digest TEXT, indexed_at TEXT)")
        connection.execute("INSERT INTO runs(run_id,source_kind,source_path,suite_id,status,"
                           "record_json) VALUES('legacy','legacy','old','legacy','succeeded','[')")
        connection.execute("PRAGMA user_version=2")
        connection.commit()
        connection.close()
        with self.assertRaisesRegex(run_store.RunStoreError, "corrupt record"):
            run_store.RunStore(self.state)
        connection = sqlite3.connect(str(path))
        columns = [row[1] for row in connection.execute("PRAGMA table_info(runs)")]
        self.assertNotIn("created_at", columns)
        self.assertEqual(connection.execute("PRAGMA user_version").fetchone()[0], 2)
        record = {"schema_version": 1, "run_id": "legacy",
                  "source": {"kind": "legacy", "path": "old"},
                  "suite": {"id": "legacy", "version": 1}, "status": "succeeded"}
        connection.execute("UPDATE runs SET record_json=?", (json.dumps(record),))
        connection.commit()
        connection.close()
        store = run_store.RunStore(self.state)
        self.addCleanup(store.close)
        self.assertEqual(store.connection.execute("PRAGMA user_version").fetchone()[0], 3)
        self.assertEqual(store.get("legacy"), record)


if __name__ == "__main__":
    unittest.main()
