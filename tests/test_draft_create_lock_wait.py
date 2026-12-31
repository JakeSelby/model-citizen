# SPDX-License-Identifier: MIT
"""A test's create may queue for the repository's create lock without spending its own timeout."""
from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

import draft_support

sys.path.insert(0, str(draft_support.ROOT / "lib"))
from harness_core.studio import drafts

# Stands in for `citizen draft create`: it takes the same lock and makes no draft.
QUEUED_CREATE = """
import sys
from pathlib import Path
sys.path.insert(0, %r)
from harness_core.studio import drafts
with drafts.create_lock(Path.cwd()):
    print("created")
""" % str(draft_support.ROOT / "lib")


class CreateLockWaitTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.repo = Path(os.path.realpath(temporary.name)) / "repo"
        subprocess.run(["git", "init", "-q", str(self.repo)], check=True, capture_output=True)
        self.cli = Path(temporary.name) / "create.py"

    def _create(self, script: str, timeout: float):
        self.cli.write_text(script, encoding="utf-8")
        return draft_support.create_draft(
            self, draft_support.draft_name("lock-wait-"), dict(os.environ), timeout=timeout,
            missing_ok=True, repo=self.repo, cli=self.cli)

    def test_a_create_queued_behind_another_outlasts_its_own_timeout(self):
        held = threading.Event()

        def hold() -> None:
            with drafts.create_lock(self.repo):
                held.set()
                time.sleep(3)

        holder = threading.Thread(target=hold)
        holder.start()
        self.addCleanup(holder.join)
        self.assertTrue(held.wait(30))
        created = self._create(QUEUED_CREATE, timeout=1)
        self.assertEqual((created.returncode, created.stdout), (0, "created\n"), created.stderr)

    def test_a_create_that_hangs_is_still_stopped(self):
        with mock.patch.object(draft_support, "CREATE_LOCK_WAIT_SECONDS", 0.5):
            with self.assertRaises(subprocess.TimeoutExpired):
                self._create("import time; time.sleep(600)\n", timeout=0.5)

    def test_the_allowance_covers_the_wait_the_product_permits(self):
        self.assertGreaterEqual(draft_support.CREATE_LOCK_WAIT_SECONDS, drafts.CREATE_LOCK_TIMEOUT)
        self.assertGreater(draft_support.DRAFT_DISCARD_HANG_GUARD_SECONDS, drafts.CREATE_LOCK_TIMEOUT)


if __name__ == "__main__":
    unittest.main()
