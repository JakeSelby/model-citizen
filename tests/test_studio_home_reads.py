# SPDX-License-Identifier: MIT
"""Home's slow reads: a failed refresh is not retried per request, nor rerun within one report."""
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_studio_security  # noqa: E402,F401  (puts lib on the path)
from harness_core.studio import attention, home as studio_home  # noqa: E402


class HomeReadTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        studio_home.clear_cache()
        self.addCleanup(studio_home.clear_cache)

    def test_a_stale_value_whose_refresh_just_failed_starts_no_new_refresh(self):
        key = ("drift", str(self.home))
        now = time.monotonic()
        studio_home._CACHE[key] = (now - studio_home.READ_TTL - 1, {"status": "current"})
        studio_home._ERRORS[key] = (now, OSError("doctor failed"))
        with mock.patch.object(studio_home, "warm") as warm:
            self.assertEqual(studio_home._cached("drift", self.home, key), {"status": "current"})
        warm.assert_not_called()
        studio_home._ERRORS[key] = (now - studio_home.ERROR_TTL - 1, OSError("doctor failed"))
        with mock.patch.object(studio_home, "warm") as warm:
            studio_home._cached("drift", self.home, key)
        warm.assert_called_once()

    def test_one_waiting_report_runs_a_failing_read_once_and_a_later_one_retries(self):
        runs = []

        def failing(home):
            runs.append(home)
            raise OSError("doctor timed out")
        with mock.patch.dict(studio_home._READS, {"drift": failing}, clear=True), \
                mock.patch.object(attention, "sources"), \
                mock.patch.object(attention, "queue", return_value={}), \
                mock.patch.object(studio_home, "digest", return_value={}):
            first = studio_home.report(self.home)
            self.assertEqual(len(runs), 1)
            self.assertEqual((first["drift"]["status"], first["drift"]["message"]),
                             ("failed", "doctor timed out"))
            studio_home.report(self.home)
            self.assertEqual(len(runs), 2)


if __name__ == "__main__":
    unittest.main()
