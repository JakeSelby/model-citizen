"""Studio lifecycle control: the handshake's failure shapes and the record-identity checks."""
from __future__ import annotations

import http.client
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "lib"))

from harness_core.studio import lifecycle as studio_lifecycle  # noqa: E402
from harness_core.studio import state_root  # noqa: E402
from harness_core.studio.state import PROTOCOL_VERSION, SCHEMA_VERSION, Store  # noqa: E402


def record(pid=111, epoch="epoch"):
    return {"schema_version": SCHEMA_VERSION, "protocol_version": PROTOCOL_VERSION,
            "pid": pid, "pid_start": "start", "port": 49152,
            "host": "0" * 32 + ".localhost:49152",
            "url": "http://" + "0" * 32 + ".localhost:49152/",
            "control_credential": "credential", "instance_epoch": epoch}


class HandshakeTests(unittest.TestCase):
    def test_a_truncated_response_is_a_failed_handshake(self):
        for failure in (http.client.IncompleteRead(b"{"), http.client.BadStatusLine("")):
            connection = mock.Mock()
            connection.getresponse.return_value.status = 200
            connection.getresponse.return_value.read.side_effect = failure
            with mock.patch.object(studio_lifecycle.http.client, "HTTPConnection",
                                   return_value=connection):
                with self.assertRaises(studio_lifecycle.InstanceError):
                    studio_lifecycle._request(record(), "/health")


class RecordIdentityTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = state_root(Path(os.path.realpath(self.tmp.name)) / "home")

    def test_stop_reports_success_when_a_replacement_holds_the_lock(self):
        old = record()
        with Store(self.root) as store:
            store.write(old)
        with Store(self.root) as replacement:
            lock = replacement.acquire()
            self.addCleanup(os.close, lock)
            with mock.patch.object(studio_lifecycle, "current", return_value=old), \
                    mock.patch.object(studio_lifecycle, "_request"), \
                    mock.patch.object(studio_lifecycle, "_process_running", return_value=False):
                self.assertEqual(studio_lifecycle.stop(self.root), {"stopped": True, "pid": 111})

    def test_stop_still_reports_a_live_instance_that_holds_its_lock(self):
        old = record()
        with Store(self.root) as store:
            store.write(old)
        with Store(self.root) as holder:
            lock = holder.acquire()
            self.addCleanup(os.close, lock)
            with mock.patch.object(studio_lifecycle, "current", return_value=old), \
                    mock.patch.object(studio_lifecycle, "_request"), \
                    mock.patch.object(studio_lifecycle, "STOP_TIMEOUT", 0.1), \
                    mock.patch.object(studio_lifecycle, "_process_running", return_value=True):
                with self.assertRaisesRegex(studio_lifecycle.InstanceError, "did not stop"):
                    studio_lifecycle.stop(self.root)

    def test_removal_rereads_the_record_under_the_lock(self):
        with Store(self.root) as store:
            store.write(record(pid=222, epoch="replacement"))
            self.assertTrue(studio_lifecycle._remove_record(store, record()))
            self.assertEqual(store.read()["instance_epoch"], "replacement")
            self.assertTrue(studio_lifecycle._remove_record(store, record(pid=222, epoch="replacement")))
            self.assertIsNone(store.read())


if __name__ == "__main__":
    unittest.main()
