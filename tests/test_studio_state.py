"""The Studio state store's descriptor, mode and record-shape guards."""
from __future__ import annotations

import errno
import json
import os
import stat
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "lib"))

from harness_core.studio import state_root  # noqa: E402
from harness_core.studio import state as studio_state  # noqa: E402
from harness_core.studio.state import StateError, Store  # noqa: E402


class StoreGuardTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = state_root(Path(os.path.realpath(self.tmp.name)) / "home")

    def test_ui_preferences_are_mode_0600_even_under_a_closed_umask(self):
        with Store(self.root) as store:
            previous = os.umask(0o777)
            try:
                store.write_ui_preferences({"color_scheme": "dark"})
            finally:
                os.umask(previous)
            self.assertEqual(stat.S_IMODE((self.root / "ui-preferences.json").stat().st_mode), 0o600)
            self.assertEqual(store.read_ui_preferences(), {"color_scheme": "dark"})

    def test_a_non_string_color_scheme_is_a_state_error_on_read_and_write(self):
        with Store(self.root) as store:
            with self.assertRaisesRegex(StateError, "preferences are invalid"):
                store.write_ui_preferences({"color_scheme": []})
            path = self.root / "ui-preferences.json"
            path.write_text(json.dumps({"color_scheme": []}))
            path.chmod(0o600)
            with self.assertRaisesRegex(StateError, "preferences are invalid"):
                store.read_ui_preferences()

    def test_a_failed_flock_closes_its_descriptor(self):
        closed = []
        real_close = os.close

        def tracking_close(fd):
            closed.append(fd)
            real_close(fd)

        with Store(self.root) as store:
            with mock.patch.object(studio_state.fcntl, "flock", side_effect=OSError(errno.ENOLCK, "no locks")), \
                    mock.patch.object(studio_state.os, "close", tracking_close):
                with self.assertRaises(OSError):
                    store.acquire()
            self.assertEqual(len(closed), 1)

    def test_a_named_pipe_is_refused_without_waiting_for_a_writer(self):
        with Store(self.root) as store:
            for name, read in (("instance.json", store.read),
                               ("ui-preferences.json", store.read_ui_preferences)):
                os.mkfifo(str(self.root / name), 0o600)
                outcome = []

                def attempt():
                    try:
                        read()
                    except StateError as exc:
                        outcome.append(exc)

                worker = threading.Thread(target=attempt, daemon=True)
                worker.start()
                worker.join(5)
                if worker.is_alive():
                    # Unblock the stuck open so the thread can finish, then fail.
                    os.close(os.open(str(self.root / name), os.O_WRONLY | os.O_NONBLOCK))
                    self.fail(name + " read waited on a named pipe")
                self.assertEqual(len(outcome), 1, name)


if __name__ == "__main__":
    unittest.main()
