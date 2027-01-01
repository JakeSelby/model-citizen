# SPDX-License-Identifier: MIT
"""The transcript index on malformed content, unreadable files, same-second turns and warms."""
import datetime as dt
import json
import sys
import threading
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_studio_periods as base  # noqa: E402
from test_studio_transcripts import NOW, Transcripts, prompt, reply  # noqa: E402
from harness_core.studio import transcripts  # noqa: E402


def at_ms(ms):
    return (NOW - dt.timedelta(days=1) + dt.timedelta(milliseconds=ms)).strftime(
        "%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"


class RobustnessTests(unittest.TestCase):
    def setUp(self):
        self.home = base.Home(self)
        self.files = Transcripts(self.home)

    def sessions(self, days=30):
        return transcripts.sessions(self.home.root, days=days, now=NOW)

    def test_assistant_content_that_is_not_a_list_is_skipped_and_its_usage_kept(self):
        bad = reply(1, "m1")
        bad["message"]["content"] = 1
        self.files.write("s1", [prompt(0), bad, reply(2, "m2")])
        found = self.sessions()[0]
        self.assertEqual([c["message_id"] for c in found["calls"]], ["m1", "m2"])

    def test_an_unreadable_subagent_file_is_not_cached_and_is_read_again(self):
        self.files.write("s1", [prompt(0), reply(1, "m1")],
                         subagents={"x": [reply(2, "sub", sidechain=True)]})
        real = transcripts._read

        def failing(path, state, agent_id):
            return False if agent_id is not None else real(path, state, agent_id)
        with mock.patch.object(transcripts, "_read", side_effect=failing):
            self.assertEqual(len(self.sessions()[0]["calls"]), 1)
        self.assertEqual(list(transcripts.cache_dir(self.home.root).glob("*.json")), [])
        self.assertEqual(len(self.sessions()[0]["calls"]), 2)

    def test_two_turns_inside_one_second_each_keep_their_call(self):
        entries = [prompt(0), reply(0, "m1"), prompt(0), reply(0, "m2")]
        for entry, ms in zip(entries, (100, 200, 300, 400)):
            entry["timestamp"] = at_ms(ms)
        self.files.write("s1", entries)
        found = self.sessions()[0]
        self.assertEqual([(c["message_id"], c["turn"]) for c in found["calls"]],
                         [("m1", 0), ("m2", 1)])
        self.assertEqual([t["calls"] for t in found["turns"]], [1, 1])
        self.assertNotIn("_at", found["calls"][0])
        self.assertEqual(found["calls"][0]["ts"], at_ms(0)[:-5] + "Z")

    def test_an_index_cached_before_the_turn_correction_is_built_again(self):
        entries = [prompt(0), reply(0, "m1"), prompt(0), reply(0, "m2")]
        for entry, ms in zip(entries, (100, 200, 300, 400)):
            entry["timestamp"] = at_ms(ms)
        self.files.write("s1", entries)
        with mock.patch.object(transcripts, "CACHE_VERSION", 1):
            self.sessions()
        cached, = transcripts.cache_dir(self.home.root).glob("*.json")
        data = json.loads(cached.read_text(encoding="utf-8"))
        for call in data["session"]["calls"]:
            call["turn"] = 1  # what version 1 stored for this transcript
        cached.write_text(json.dumps(data), encoding="utf-8")
        self.assertEqual([c["turn"] for c in self.sessions()[0]["calls"]], [0, 1])


class WarmQueueTests(unittest.TestCase):
    def setUp(self):
        self.home = base.Home(self)

    def test_a_wider_window_asked_for_mid_warm_is_warmed_after_the_pass(self):
        gate = threading.Event()
        windows = []

        def fake(home, days, now):
            windows.append(days)
            if len(windows) == 1:
                gate.wait(5)
            return []
        with mock.patch.object(transcripts, "sessions", side_effect=fake):
            self.assertTrue(transcripts.warm(self.home.root, days=7, now=NOW))
            self.assertFalse(transcripts.warm(self.home.root, days=30, now=NOW))
            self.assertFalse(transcripts.warm(self.home.root, days=3, now=NOW))
            thread = transcripts._WARMING.get(str(self.home.root))
            gate.set()
            thread.join(10)
        self.assertEqual(windows, [7, 30])
        self.assertFalse(transcripts.warming(self.home.root))


if __name__ == "__main__":
    unittest.main()
