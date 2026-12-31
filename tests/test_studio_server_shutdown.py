# SPDX-License-Identifier: MIT
"""Studio shutdown frees the instance lock and closes the server even when cleanup fails."""
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_studio_security  # noqa: E402,F401  (puts lib on the path)
from harness_core.studio import server  # noqa: E402


class ShutdownTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.lock = os.open(os.path.join(tmp.name, "lock"), os.O_RDWR | os.O_CREAT, 0o600)
        self.store = mock.Mock()
        self.store.acquire.return_value = self.lock
        self.store.write.side_effect = server.StopRequested()

    def closed(self):
        try:
            os.fstat(self.lock)
        except OSError:
            return True
        os.close(self.lock)
        return False

    def test_a_failed_state_removal_still_frees_the_lock(self):
        self.store.remove.side_effect = OSError("directory sync failed")
        with mock.patch.object(server, "bind", side_effect=RuntimeError("no port")):
            with self.assertRaises(OSError):
                server.run(Path("."), self.store, 0)
        self.assertTrue(self.closed())

    def test_a_failed_launcher_removal_still_closes_the_server_and_frees_the_lock(self):
        fake = mock.MagicMock()
        fake.server_address = ("127.0.0.1", 1)
        fake.sessions.pending_forms.return_value = [".bootstrap-x.html"]
        self.store.remove_private.side_effect = OSError("unlink failed")
        with mock.patch.object(server, "bind", return_value=(fake, False)), \
                mock.patch.object(server, "_process_identity", return_value="start"):
            with self.assertRaises(OSError):
                server.run(Path("."), self.store, 0)
        fake.server_close.assert_called_once()
        self.store.remove.assert_called_once()
        self.assertTrue(self.closed())


if __name__ == "__main__":
    unittest.main()
