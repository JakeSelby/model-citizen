"""An error that leaves a run start once the run exists names that run."""
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from test_harness import harness  # noqa: F401  (puts lib/ on the path)
from harness_core.studio import runs, targets
from studio_target_support import FixtureTargetService


class StartErrorNamesRunTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name).resolve()
        self.state = self.root / "studio"
        catalog = self.root / "suites.json"
        catalog.write_text(json.dumps({"schema_version": 1, "suites": [{
            "id": "fixture", "version": 1, "argv": [sys.executable, "-c", "pass"],
            "parameters": {}, "cost_class": "free", "expected_duration_seconds": 1,
            "timeout_seconds": 60, "targets": ["installed"]}]}))
        self.supervisor = runs.RunSupervisor(self.state, catalog, 1,
                                             target_service=FixtureTargetService())
        self.addCleanup(self.supervisor.close)

    def failed_start(self, name, error, kind=None):
        with mock.patch.object(self.supervisor, name, side_effect=error), \
                self.assertRaises(kind or type(error)) as raised:
            self.supervisor.start("fixture", {}, "installed", "current")
        return raised.exception

    def test_an_error_after_the_run_is_written_carries_its_id(self):
        error = self.failed_start("_admit_locked", runs.RunError("fixture admission failure"))
        self.assertEqual([path.name for path in (self.state / "runs").iterdir()],
                         [error.run_id])
        self.assertEqual(self.supervisor._read(error.run_id)["status"], "queued")

    def test_any_kind_of_error_after_the_write_carries_the_id(self):
        error = self.failed_start("_remove_preparation_locked", OSError("fixture I/O failure"))
        self.assertEqual(self.supervisor._read(error.run_id)["run_id"], error.run_id)

    def test_an_error_after_the_write_committed_carries_the_id(self):
        real_write = self.supervisor._write

        def write_then_fail(record):
            real_write(record)
            raise OSError("fixture failure after the commit")
        error = self.failed_start("_write", write_then_fail, OSError)
        self.assertEqual(self.supervisor._read(error.run_id)["status"], "queued")

    def test_a_refused_target_build_carries_no_id(self):
        with mock.patch.object(self.supervisor.target_service, "build",
                               side_effect=targets.TargetError("fixture build failed")), \
                self.assertRaises(runs.RunError) as raised:
            self.supervisor.start("fixture", {}, "installed", "current")
        self.assertFalse(hasattr(raised.exception, "run_id"))
        self.assertEqual(list((self.state / "runs").iterdir()), [])

    def test_a_failed_run_write_carries_no_id(self):
        error = self.failed_start("_write", runs.RunError("fixture durable write failed"))
        self.assertFalse(hasattr(error, "run_id"))


if __name__ == "__main__":
    unittest.main()
