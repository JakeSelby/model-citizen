"""The free-suite child entry starts without a runpy warning in the live log."""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from test_harness import REPO


class FreeSuiteEntryTests(unittest.TestCase):
    def _run_entry(self, *arguments):
        with tempfile.TemporaryDirectory() as temporary:
            profile = os.path.realpath(temporary)
            root = Path(profile) / "checkout"
            (root / "tests").mkdir(parents=True)
            (root / "bin").mkdir()
            (root / "bin" / "harness").write_text("#!/usr/bin/env python3\n", encoding="utf-8")
            (root / "tests" / "test_entry_sample.py").write_text(
                "import unittest\n\n"
                "class EntryTests(unittest.TestCase):\n"
                "    def test_passes(self):\n"
                "        self.assertTrue(True)\n", encoding="utf-8")
            environment = dict(os.environ)
            library = str(REPO / "lib")
            environment.update({"HOME": profile, "HARNESS_HOME": profile,
                                "PYTHONDONTWRITEBYTECODE": "1",
                                "PYTHONWARNINGS": "default"})
            environment["PYTHONPATH"] = library + (
                os.pathsep + environment["PYTHONPATH"] if environment.get("PYTHONPATH") else "")
            return subprocess.run(
                [sys.executable, "-m", "harness_core.studio.free_suites", *arguments,
                 "--root", str(root)],
                cwd=str(root), env=environment, capture_output=True, text=True,
                timeout=60, check=False)

    def test_discovery_child_prints_no_runtime_warning(self):
        completed = self._run_entry("discover-json")
        self.assertEqual(completed.returncode, 0, completed.stderr)
        self.assertNotIn("RuntimeWarning", completed.stderr)
        cases = json.loads(completed.stdout)
        self.assertEqual([case["test_name"] for case in cases], ["test_passes"])

    def test_suite_child_prints_no_runtime_warning(self):
        completed = self._run_entry("unit-tests")
        self.assertNotIn("RuntimeWarning", completed.stderr)
        self.assertNotIn("found in sys.modules", completed.stderr)
        self.assertEqual(completed.returncode, 0, completed.stderr)
        self.assertIn("test_passes", completed.stderr)


if __name__ == "__main__":
    unittest.main()
