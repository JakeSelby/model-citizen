"""The Studio Overview and a draft apply never launch `claude doctor`; `citizen doctor` does."""
import contextlib
import io
import os
import shutil
import stat
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from test_harness import harness, TempHome
from harness_core import keychain


class OverviewClientDoctorTests(TempHome):
    def setUp(self):
        super().setUp()
        os.environ.pop("HARNESS_QUIET", None)
        self.bin = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.bin, ignore_errors=True)
        executable = self.bin / "claude"
        executable.write_text("#!/bin/sh\ntouch '%s'\necho fine\n" % (self.bin / "launched"),
                              encoding="utf-8")
        executable.chmod(executable.stat().st_mode | stat.S_IXUSR)

    def environment(self):
        # Off macOS no keychain gate applies, so only the caller decides whether it launches.
        path = str(self.bin) + os.pathsep + os.environ["PATH"]
        return patch.dict(os.environ, {"PATH": path}), \
            patch.object(harness, "_version_of", return_value="stub"), \
            patch.object(keychain.platform, "system", return_value="Linux")

    def test_the_overview_doctor_lines_launch_no_client(self):
        env, version, system = self.environment()
        with env, version, system:
            lines = harness._studio_doctor_lines()
        self.assertFalse((self.bin / "launched").exists())
        line = next(line.strip() for line in lines if "claude doctor" in line)
        self.assertEqual(line, "claude doctor: not run here, because it launches the client; "
                               "run it yourself to check the client")
        self.assertNotIn("fine", lines)

    def test_the_note_reads_as_informational_in_the_overview(self):
        env, version, system = self.environment()
        with env, version, system:
            checks = harness.overview_core.doctor_checks(harness._studio_doctor_lines())
        note = next(check for check in checks if check["message"].startswith("claude doctor"))
        self.assertEqual((note["status"], note["fix"]), ("informational", None))

    def test_a_draft_apply_doctor_launches_no_client(self):
        env, version, system = self.environment()
        with env, version, system:
            lines = harness._draft_apply_operations([]).doctor()
        self.assertFalse((self.bin / "launched").exists())
        self.assertTrue(any(line.strip().startswith("claude doctor: not run here")
                            for line in lines))

    def test_the_terminal_doctor_still_runs_the_client_doctor(self):
        env, version, system = self.environment()
        buffer = io.StringIO()
        with env, version, system, contextlib.redirect_stdout(buffer):
            harness.cmd_doctor(harness.argparse.Namespace())
        self.assertTrue((self.bin / "launched").exists())
        self.assertIn("    fine", buffer.getvalue())


if __name__ == "__main__":
    unittest.main()
