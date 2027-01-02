# SPDX-License-Identifier: MIT
"""Activity reaches back by date and command text, and through the rotated decision files."""
from __future__ import annotations

import datetime as dt
import json
import os
import shlex
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "lib"))

from harness_core.studio import activity  # noqa: E402

FIRST = dt.datetime(2026, 8, 1, tzinfo=dt.timezone.utc)


def decision(index, when, answer="allow", command=None, **fields):
    return dict({"kind": "decision", "decision_id": "decision-%06d" % index,
                 "point": "grade-bash", "module": "hooks/grade-bash",
                 "deterministic_answer": answer, "input": command or "command-%d" % index,
                 "session_id": "session-a", "ts": when.strftime("%Y-%m-%dT%H:%M:%SZ")}, **fields)


class ReachCase(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.home = Path(temporary.name) / "home"
        self.state = self.home / ".local" / "state" / "agent-harness"
        self.state.mkdir(parents=True)
        self.log = self.state / "decisions.jsonl"

    def write(self, name, rows):
        (self.state / name).write_text(
            "".join(json.dumps(row, sort_keys=True) + "\n" for row in rows), encoding="utf-8")

    def query(self, **values):
        return activity.query(self.state, values)

    def every_page(self, **values):
        """Every page's entries, oldest page last, and the last page."""
        entries, cursor = [], ""
        for _ in range(500):
            page = self.query(cursor=cursor, **values)
            entries.extend(page["entries"])
            cursor = page["next_cursor"]
            if not cursor:
                return entries, page
        self.fail("the pages never ended")

    @staticmethod
    def commands(entries):
        return [entry["command"] for entry in entries]

    @staticmethod
    def message(page):
        return page["sources"][0]["message"]


class RotatedFileTests(ReachCase):
    def seed(self):
        """Nine rows an hour apart, three to a file, newest in the live one."""
        rows = [decision(n, FIRST + dt.timedelta(hours=n)) for n in range(9)]
        self.write("decisions.jsonl.2", rows[:3])
        self.write("decisions.jsonl.1", rows[3:6])
        self.write("decisions.jsonl", rows[6:])
        return rows

    def test_pages_cross_every_file_without_a_gap_or_a_repeat(self):
        rows = self.seed()
        for limit in range(1, 11):
            with self.subTest(limit=limit):
                entries, last = self.every_page(limit=limit)
                self.assertEqual(self.commands(entries), [row["input"] for row in reversed(rows)])
                self.assertEqual(len({entry["id"] for entry in entries}), len(rows))
                self.assertIn("oldest kept row, 2026-08-01", self.message(last))
                self.assertEqual(last["oldest"], "2026-08-01T00:00:00Z")

    def test_confirmations_merge_across_the_files(self):
        self.seed()
        (self.state / activity.CONFIRMATIONS).write_text("".join(json.dumps({
            "event": "studio.person-confirmed", "id": "confirmed-%d" % n,
            "ts": (FIRST + dt.timedelta(hours=n, minutes=30)).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "detail": {"command": "confirm-%d" % n}}) + "\n" for n in (0, 4, 7)), encoding="utf-8")
        for limit in (1, 2, 5, 25):
            with self.subTest(limit=limit):
                entries, _last = self.every_page(limit=limit)
                stamps = [entry["timestamp"] for entry in entries]
                self.assertEqual(len(entries), 12)
                self.assertEqual(stamps, sorted(stamps, reverse=True))
        days = self.query(search="confirm-4")
        self.assertEqual(self.commands(days["entries"]), ["confirm-4"])

    def test_a_cursor_keeps_its_place_when_the_log_rotates_between_pages(self):
        rows = self.seed()
        for before in ("with older files", "with the live file alone"):
            with self.subTest(before):
                if before.endswith("alone"):
                    for number in ("1", "2", "3"):
                        (self.state / ("decisions.jsonl." + number)).unlink(missing_ok=True)
                    self.write("decisions.jsonl", rows[6:])
                first = self.query(limit=2)
                for number in (2, 1):
                    older = self.state / ("decisions.jsonl.%d" % number)
                    if older.exists():
                        os.replace(older, self.state / ("decisions.jsonl.%d" % (number + 1)))
                os.replace(self.log, self.state / "decisions.jsonl.1")
                self.write("decisions.jsonl", [decision(50, FIRST + dt.timedelta(days=9))])
                second = self.query(limit=1, cursor=first["next_cursor"])
                self.assertEqual(self.commands(second["entries"]), ["command-6"])

    def test_a_cursor_into_a_deleted_file_is_refused_not_restarted(self):
        self.seed()
        cursor = self.query(limit=8)["next_cursor"]
        (self.state / "decisions.jsonl.2").unlink()
        with self.assertRaisesRegex(activity.ActivityError, "gone"):
            self.query(cursor=cursor)

    def test_a_just_rotated_log_with_no_live_file_still_reads(self):
        self.seed()
        self.log.unlink()
        self.assertEqual(self.commands(self.query(limit=1)["entries"]), ["command-5"])

    def test_a_rotated_file_that_cannot_be_read_is_named(self):
        self.seed()
        original = activity._open_ledger

        def refuse(path):
            if path.name == "decisions.jsonl.1":
                raise PermissionError("denied")
            return original(path)

        with mock.patch.object(activity, "_open_ledger", refuse):
            page = self.query()
        self.assertEqual(page["sources"][0]["status"], "partial")
        self.assertIn("Could not read decisions.jsonl.1.", self.message(page))
        self.assertEqual(len(page["entries"]), 6)

    def test_an_unlistable_folder_is_a_partial_read_that_claims_no_end(self):
        self.seed()
        with mock.patch.object(activity.os, "listdir", side_effect=PermissionError("denied")):
            page = self.query()
        self.assertEqual(len(page["entries"]), 3)
        self.assertEqual((page["sources"][0]["status"], page["end"]), ("partial", ""))
        self.assertIn("Could not read the list of rotated files.", self.message(page))
        self.assertNotIn("oldest", self.message(page))

    def rotate(self, index):
        for number in (3, 2, 1):
            older = self.state / ("decisions.jsonl.%d" % number)
            if older.exists():
                os.replace(older, self.state / ("decisions.jsonl.%d" % (number + 1)))
        os.replace(self.log, self.state / "decisions.jsonl.1")
        self.write("decisions.jsonl", [decision(index, FIRST + dt.timedelta(days=9))])

    def test_a_rotation_between_two_opens_hides_no_file(self):
        self.seed()
        original, rotations = activity._open_ledger, []

        def racing(path):
            if path.name == "decisions.jsonl.2" and not rotations:
                rotations.append(True)
                self.rotate(50)
            return original(path)

        with mock.patch.object(activity, "_open_ledger", racing):
            page = self.query()
        self.assertEqual(len(page["entries"]), 10)
        self.assertEqual((page["sources"][0]["status"], page["end"]), ("current", "oldest"))

    def test_a_log_that_never_stops_rotating_is_a_partial_read(self):
        self.seed()
        original, names = activity._open_ledger, iter(range(60, 90))

        def racing(path):
            if path.name == "decisions.jsonl.1":
                self.rotate(next(names))
            return original(path)

        with mock.patch.object(activity, "_open_ledger", racing):
            page = self.query()
        self.assertEqual((page["sources"][0]["status"], page["end"]), ("partial", ""))
        self.assertIn("kept rotating", self.message(page))

    def test_files_that_start_with_the_same_row_are_both_read(self):
        first = json.dumps(decision(0, FIRST)) + "\n"
        for start in ("\n", first):
            with self.subTest(start=start[:5]):
                (self.state / "decisions.jsonl.1").write_text(
                    start + json.dumps(decision(1, FIRST)) + "\n", encoding="utf-8")
                self.log.write_text(start + json.dumps(decision(2, FIRST)) + "\n", encoding="utf-8")
                entries, _last = self.every_page(limit=1)
                self.assertEqual([c for c in self.commands(entries) if c != "command-0"],
                                 ["command-2", "command-1"])

    def test_an_earlier_releases_cursor_still_means_the_live_file(self):
        self.seed()
        offset = len((self.log.read_bytes()).split(b"\n", 1)[0]) + 1
        for cursor in ("v1:%d" % offset, "v2:%d:0" % offset):
            with self.subTest(cursor):
                self.assertEqual(self.commands(self.query(cursor=cursor)["entries"])[:2],
                                 ["command-6", "command-5"])
        self.log.unlink()
        with self.assertRaises(activity.ActivityError):
            self.query(cursor="v1:%d" % offset)

    def test_a_cursor_issued_past_an_unreadable_file_stays_in_its_own(self):
        self.seed()
        (self.state / "decisions.jsonl.2").unlink()
        original = activity._open_ledger

        def refuse(path):
            if path.name == "decisions.jsonl.1":
                raise PermissionError("denied")
            return original(path)

        with mock.patch.object(activity, "_open_ledger", refuse):
            first = self.query(limit=2)
        second = self.query(cursor=first["next_cursor"])
        self.assertEqual(self.commands(second["entries"]),
                         ["command-6", "command-5", "command-4", "command-3"])
        self.assertEqual((second["sources"][0]["status"], second["end"]), ("current", "oldest"),
                         "the file is older than the cursor, so the second page read it")

    def test_a_later_page_remembers_a_file_an_earlier_one_passed_unread(self):
        self.seed()
        original = activity._open_ledger

        def refuse(path):
            if path.name == "decisions.jsonl.1":
                raise PermissionError("denied")
            return original(path)

        with mock.patch.object(activity, "_open_ledger", refuse):
            page = self.query(limit=4)
        self.assertEqual(self.commands(page["entries"])[-1], "command-2")
        seen = 0
        while page["next_cursor"]:
            page = self.query(limit=1, cursor=page["next_cursor"])
            seen += 1
            self.assertEqual((page["sources"][0]["status"], page["end"]), ("partial", ""))
            self.assertIn("An earlier page could not read some decisions", self.message(page))
            self.assertNotIn("oldest", self.message(page))
        self.assertEqual(seen, 2)

    def test_a_read_that_fails_part_way_never_claims_the_end(self):
        self.seed()
        confirmations = self.state / activity.CONFIRMATIONS
        confirmations.write_text("".join(json.dumps({
            "event": "studio.person-confirmed", "id": "c%d" % n, "ts": "2026-07-01T00:00:00Z",
            "detail": {}}) + "\n" for n in range(9)), encoding="utf-8")
        original = activity._reverse_lines
        calls = []

        def failing(stream, end):
            calls.append(stream)
            if len(calls) == 2:
                raise OSError("disk")
            return original(stream, end)

        with mock.patch.object(activity, "_reverse_lines", failing):
            page = self.query(limit=5)
        self.assertEqual((page["sources"][0]["status"], page["end"]), ("failed", ""))
        self.assertTrue(page["next_cursor"].startswith("v3:x:0:"), page["next_cursor"])
        while page["next_cursor"]:
            page = self.query(limit=5, cursor=page["next_cursor"])
        self.assertEqual(page["end"], "", "a later page cannot know the lost rows were read")

    def test_every_ledger_file_is_closed(self):
        self.seed()
        opened = []
        original = activity._open_ledger

        def track(path):
            opened.append(original(path))
            return opened[-1]

        with mock.patch.object(activity, "_open_ledger", track):
            self.query()
            with self.assertRaises(activity.ActivityError):
                self.query(cursor="v3:abcabcabcabc:1:0")
        self.assertEqual(len(opened), 6)
        self.assertTrue(all(ledger.stream.closed for ledger in opened))


class DateAndSearchTests(ReachCase):
    DAYS = 35
    PER_DAY = 400

    def seed(self):
        """35 days in two files: one refusal on day 1 and the same on each of the last five."""
        rows = []
        for day in range(self.DAYS):
            for n in range(self.PER_DAY):
                refused = n == 10 and (day == 0 or day >= self.DAYS - 5)
                rows.append(decision(
                    len(rows), FIRST + dt.timedelta(days=day, seconds=n * 200),
                    answer="deny" if refused else "allow",
                    command="DROP DATABASE day%d" % day if refused else None))
        split = 20 * self.PER_DAY
        self.write("decisions.jsonl.1", rows[:split])
        self.write("decisions.jsonl", rows[split:])

    def test_a_date_reaches_the_first_day_in_one_page(self):
        self.seed()
        page = self.query(until="2026-08-01", outcome="refused")
        self.assertEqual(self.commands(page["entries"]), ["DROP DATABASE day0"])
        self.assertEqual(page["next_cursor"], "")
        self.assertIn("oldest kept row, 2026-08-01", self.message(page))

    def test_a_date_starts_near_its_day_instead_of_reading_everything_newer(self):
        self.seed()
        with mock.patch.object(activity, "_row", wraps=activity._row) as read:
            page = self.query(until="2026-08-10", limit=5)
        self.assertEqual([entry["timestamp"][:10] for entry in page["entries"]], ["2026-08-10"] * 5)
        self.assertLess(read.call_count, self.PER_DAY * 2)

    def test_both_days_are_included_whole_and_nothing_older_is_offered(self):
        self.seed()
        entries, last = self.every_page(since="2026-08-03", until="2026-08-04", limit=100)
        self.assertEqual(len(entries), 2 * self.PER_DAY)
        self.assertEqual({entry["timestamp"][:10] for entry in entries}, {"2026-08-03", "2026-08-04"})
        self.assertIn("first day asked for", self.message(last))

    def test_search_finds_old_command_text_in_any_case(self):
        self.seed()
        page = self.query(search="drop database DAY0")
        self.assertEqual(self.commands(page["entries"]), ["DROP DATABASE day0"])
        self.assertEqual(self.query(search="never recorded")["entries"], [])

    def test_an_outcome_alone_reads_the_whole_log(self):
        self.seed()
        self.assertEqual(len(self.query(outcome="refused")["entries"]), 6)

    def test_a_date_outside_the_log_is_empty(self):
        self.seed()
        self.assertEqual(self.query(until="2026-07-31")["entries"], [])
        late = self.query(since="2026-12-01")
        self.assertEqual((late["entries"], late["next_cursor"]), ([], ""))

    def test_rows_slightly_out_of_order_at_midnight_are_kept(self):
        midnight = FIRST + dt.timedelta(days=1)
        self.write("decisions.jsonl", [
            decision(1, midnight + dt.timedelta(seconds=2)),
            decision(2, midnight - dt.timedelta(seconds=1)),
            decision(3, midnight + dt.timedelta(seconds=3))])
        self.assertEqual(self.commands(self.query(until="2026-08-01")["entries"]), ["command-2"])
        self.assertEqual(self.commands(self.query(since="2026-08-02")["entries"]),
                         ["command-3", "command-1"])

    def test_one_out_of_order_row_does_not_end_a_date(self):
        stamps = ("2026-08-02T00:00:01Z", "2026-08-01T23:54:59Z", "2026-08-02T00:00:03Z")
        self.write("decisions.jsonl", [decision(n, FIRST, ts=ts) for n, ts in enumerate(stamps)])
        page = self.query(since="2026-08-02")
        self.assertEqual(self.commands(page["entries"]), ["command-2", "command-0"])

    def test_one_row_dated_ahead_does_not_hide_the_rows_after_it(self):
        rows = [decision(n, FIRST + dt.timedelta(minutes=n)) for n in range(4000)]
        ahead = (FIRST + dt.timedelta(days=90)).strftime("%Y-%m-%dT%H:%M:%SZ")
        for n in range(0, 4000, 50):
            rows[n]["ts"] = ahead
        self.write("decisions.jsonl", rows)
        entries, _last = self.every_page(until="2026-08-02", limit=100)
        self.assertEqual(len(entries), len([row for row in rows[:2880] if row["ts"] != ahead]))

    def test_the_oldest_day_is_not_taken_from_a_first_row_dated_ahead(self):
        stamps = ("2026-10-30T00:00:00Z", "2026-08-01T00:00:00Z", "2026-08-02T00:00:00Z")
        self.write("decisions.jsonl", [decision(n, FIRST, ts=ts) for n, ts in enumerate(stamps)])
        page = self.query(until="2026-08-02")
        self.assertEqual(self.commands(page["entries"]), ["command-2", "command-1"])
        self.assertEqual((page["oldest"], page["end"]), ("2026-08-01T00:00:00Z", "oldest"))
        self.assertIn("oldest kept row, 2026-08-01", self.message(page))

    def test_the_end_is_the_kept_boundary_when_the_first_day_predates_it(self):
        self.seed()
        self.assertEqual(self.query(since="2026-07-01", outcome="refused")["end"], "oldest")
        self.assertEqual(self.query(since="2026-08-20", outcome="refused")["end"], "since")
        self.assertEqual(self.query(limit=1)["end"], "", "older rows remain")

    def test_undated_and_malformed_rows_do_not_stop_a_date(self):
        rows = [decision(n, FIRST + dt.timedelta(minutes=n)) for n in range(3000)]
        lines = [json.dumps(row) for row in rows]
        lines[1000:1000] = ["not json", "", json.dumps({"kind": "decision"})] * 200
        self.log.write_text("\n".join(lines) + "\n", encoding="utf-8")
        entries, _last = self.every_page(until="2026-08-01", limit=100)
        self.assertEqual(len(entries), 1440)

    def test_bad_dates_are_refused(self):
        for values in ({"since": "yesterday"}, {"until": "2026-02-30"}, {"until": "2026-08-01T00:00"},
                       {"since": "2026-08-02", "until": "2026-08-01"}):
            with self.subTest(values), self.assertRaises(activity.ActivityError):
                self.query(**values)

    def test_the_cli_takes_the_same_options_and_the_page_prints_them(self):
        self.seed()
        page = self.query(until="2026-08-01", search="drop database", limit=1)
        words = shlex.split(page["command"])
        self.assertEqual(words, ["citizen", "activity", "--json", "--limit", "1",
                                 "--until", "2026-08-01", "--search", "drop database"])
        env = dict(os.environ, HOME=str(self.home), HARNESS_HOME=str(self.home))
        done = subprocess.run([sys.executable, str(ROOT / "bin" / "harness")] + words[1:],
                              env=env, capture_output=True, text=True, timeout=30)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(json.loads(done.stdout)["entries"], page["entries"])
        dashed = shlex.split(self.query(search="--force")["command"])
        done = subprocess.run([sys.executable, str(ROOT / "bin" / "harness")] + dashed[1:],
                              env=env, capture_output=True, text=True, timeout=30)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(json.loads(done.stdout)["filters"]["search"], "--force")
        refused = subprocess.run([sys.executable, str(ROOT / "bin" / "harness"), "activity",
                                  "--since", "soon"], env=env, capture_output=True, text=True, timeout=30)
        self.assertEqual(refused.returncode, 2)
        self.assertIn("YYYY-MM-DD", refused.stderr)


if __name__ == "__main__":
    unittest.main()
