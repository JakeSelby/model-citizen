# SPDX-License-Identifier: MIT
"""A registration claim that fails after its marker was linked leaves no claim behind, and an
existing claim is never removed by a refused one."""
from __future__ import annotations

import os
import sys
import tempfile
import unittest
import uuid
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "lib"))

from harness_core.studio import draft_registration, draft_tests  # noqa: E402


class ClaimFailureTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name) / "state"
        self.root.mkdir(mode=0o700)
        self.identity = str(uuid.uuid4())

    def test_a_directory_sync_failure_after_the_link_releases_the_claim(self):
        real = os.fsync
        calls = []

        def directory_sync_fails(descriptor):
            calls.append(descriptor)
            if len(calls) == 2:  # the file is synced first, then the directory after the link
                raise OSError("sync failed")
            return real(descriptor)

        with mock.patch.object(draft_registration.os, "fsync", side_effect=directory_sync_fails):
            with self.assertRaises(draft_tests.DraftTestError) as caught:
                draft_registration.claim(self.root, self.identity)
        self.assertEqual(caught.exception.code, "draft_test_registration_failed")
        self.assertIsNone(draft_registration.used_by(self.root, self.identity))
        draft_registration.claim(self.root, self.identity)
        self.assertEqual(draft_registration.used_by(self.root, self.identity),
                         draft_registration.PENDING)

    def test_a_refused_second_claim_keeps_the_first(self):
        draft_registration.claim(self.root, self.identity)
        with self.assertRaises(draft_tests.DraftTestError) as caught:
            draft_registration.claim(self.root, self.identity)
        self.assertEqual(caught.exception.code, "draft_test_registration_used")
        self.assertEqual(draft_registration.used_by(self.root, self.identity),
                         draft_registration.PENDING)


if __name__ == "__main__":
    unittest.main()
