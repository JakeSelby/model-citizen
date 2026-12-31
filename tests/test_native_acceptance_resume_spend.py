"""A resumed budgeted round charges the per-run cap for a turn whose spend was never read."""
import contextlib
import errno
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from test_native_acceptance import CLIENT, MODULE
from harness_core.studio import native_acceptance as studio_native
from harness_core.studio import spend_guard

CASES = ["cost-posture", "installation"]
COMMIT = "a" * 40
MODEL = "claude-haiku-4-5"


class Killed(BaseException):
    """The runner died inside a native turn, before the case could write its row."""


def reply(cost):
    payload = {"result": "ok", "is_error": False}
    if cost is not None:
        payload["total_cost_usd"] = cost
    return subprocess.CompletedProcess([], 0, json.dumps(payload), "")


class ResumeSpendTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        self.progress = self.root / "native-round.partial.jsonl"
        self.limits = []

    def main(self, maximum, cap, outcomes, turns=1, names=CASES, version="9.9.9"):
        """One budgeted process; each native turn takes the next of `outcomes`."""
        left = list(outcomes)
        self.limits = []

        def client(argv, **_kwargs):
            self.limits.append(argv[argv.index("--max-budget-usd") + 1])
            outcome = left.pop(0)
            if isinstance(outcome, BaseException):
                raise outcome
            return outcome

        def case(home):
            for _turn in range(turns):
                home.session("test", tools=())
            return "observed"

        self.result = self.root / "spend-result.json"
        environment = {"CITIZEN_STUDIO_RESULT": str(self.result),
                       "CITIZEN_STUDIO_RUN_ID": "run-id"}
        with mock.patch.dict(os.environ, environment), \
                mock.patch.object(MODULE, "run", side_effect=getattr(self, "client", client)), \
                mock.patch.object(MODULE, "keychain"), \
                mock.patch.object(MODULE, "host_mismatch", return_value=""), \
                mock.patch.object(MODULE, "client_version", return_value=version), \
                mock.patch.object(MODULE, "git", side_effect=lambda *args:
                                  "" if args[0] == "status" else COMMIT), \
                mock.patch.dict(MODULE.CASES, {name: (case, "stub") for name in CASES}), \
                contextlib.redirect_stdout(io.StringIO()), \
                contextlib.redirect_stderr(io.StringIO()) as err:
            code = MODULE.main(["--client", CLIENT, "--cases", ",".join(names), "--model", MODEL,
                                "--home-confirmed", CLIENT, "--progress", str(self.progress),
                                "--max-budget-usd", maximum, "--spend-cap", cap])
        return code, err.getvalue()

    def rows(self):
        lines = [json.loads(line) for line in self.progress.read_text().splitlines()]
        return [line for line in lines if "case" in line]

    def settled(self):
        descriptor = os.open(str(self.root), os.O_RDONLY)
        try:
            return spend_guard.read_result(descriptor, "run-id", ["native-acceptance"])
        finally:
            os.close(descriptor)

    def test_an_attempt_of_unknown_cost_is_charged_its_cap_on_resume(self):
        code, _err = self.main("0.4", "1", [reply(None)])
        self.assertEqual(code, 2)
        self.assertFalse(self.result.exists())
        # 1.00 less the 0.40 assumed leaves 0.60: a full turn, then only what remains.
        code, _err = self.main("0.4", "1", [reply(0.35), reply(0.1)])
        self.assertEqual(code, 0)
        self.assertEqual(self.limits, ["0.4", "0.25"])

    def test_the_row_marks_the_assumed_amount_and_keeps_what_was_reported(self):
        self.main("0.4", "1", [reply(0.08), reply(None)], turns=2)
        row = self.rows()[0]
        self.assertEqual((row["spend_usd"], row["spend_reported_usd"], row["spend_basis"]),
                         (0.48, 0.08, "cap"))
        self.assertIn("spend assumed at the 0.4 USD cap because no spend result was readable",
                      row["observation"])
        selection = mock.Mock(client=CLIENT, cases=CASES, model=MODEL, source_commit=COMMIT)
        with mock.patch.object(studio_native, "cli_equivalent", return_value=""):
            cases = studio_native.progress_snapshot(self.root, self.progress, selection)["cases"]
        self.assertEqual([(case["spend_usd"], case["spend_basis"]) for case in cases],
                         [(0.48, "cap"), (None, None)])

    def test_a_resume_that_cannot_cover_one_more_cap_is_refused_and_settles_at_zero(self):
        self.main("0.4", "0.7", [reply(0.08), reply(None)], turns=2)
        code, err = self.main("0.4", "0.7", [])
        self.assertEqual((code, self.limits), (2, []))
        self.assertIn("resume needs 0.4 USD for one more run and 0.22 USD of the 0.7 USD spend cap "
                      "is left; 0.4 USD of earlier spend is assumed at the cap", err)
        self.assertEqual(self.settled()["spend_usd"], 0)
        code, _err = self.main("0.4", "2", [reply(0.1)] * 2)
        self.assertEqual((code, self.limits), (0, ["0.4", "0.4"]))

    def test_a_turn_a_kill_interrupted_is_charged_through_every_later_resume(self):
        with self.assertRaises(Killed):
            self.main("0.4", "1", [reply(0.1), Killed()], turns=2)
        self.assertEqual(self.rows(), [])
        # Both launched turns count at 0.40, since neither reported spend reached the log.
        code, err = self.main("0.4", "1", [])
        self.assertEqual((code, self.limits), (2, []))
        self.assertIn("0.8 USD of earlier spend is assumed", err)
        code, _err = self.main("0.4", "1.3", [reply(0.1)], names=CASES[:1])
        self.assertEqual((code, self.limits), (0, ["0.4"]))
        # The finished row accounts for its own turn only: 0.80 assumed and 0.10 reported stay.
        code, _err = self.main("0.4", "1.35", [reply(0.1)])
        self.assertEqual((code, self.limits), (0, ["0.4"]))
        code, err = self.main("0.4", "1.29", [], names=CASES)
        self.assertEqual((code, self.limits), (0, []))

    @contextlib.contextmanager
    def failing(self, call, nth):
        """Break the nth turn line: `write` stores half of it then fails, `fsync` fails once."""
        real_write, real_fsync, seen, pending = os.write, os.fsync, [], []

        def full():
            pending.clear()
            raise OSError(errno.ENOSPC, "No space left on device")

        def write(descriptor, data):
            if pending and call == "write":
                full()
            if b'"declared": "turn"' in data:
                seen.append(data)
                if len(seen) == nth:
                    pending.append(call)
                    if call == "write":
                        return real_write(descriptor, data[:len(data) // 2])
            return real_write(descriptor, data)

        def fsync(descriptor):
            if pending and call == "fsync":
                full()
            return real_fsync(descriptor)

        with mock.patch.object(MODULE.os, "write", side_effect=write), \
                mock.patch.object(MODULE.os, "fsync", side_effect=fsync):
            yield

    def test_a_turn_whose_line_is_cut_short_never_launches(self):
        with self.failing("write", 2):
            code, _err = self.main("0.4", "0.6", [reply(0.1), reply(0.4)], turns=2)
        self.assertEqual((code, self.limits), (2, ["0.4"]))
        self.assertIn("could not be logged, so it was not launched", self.rows()[0]["observation"])
        self.assertEqual(self.rows()[0]["spend_usd"], 0.1)
        code, _err = self.main("0.4", "0.6", [reply(0.1)] * 2)
        self.assertEqual((code, self.limits), (0, ["0.4", "0.4"]))

    def test_a_turn_that_could_not_be_logged_publishes_the_exact_spend(self):
        for call in ("write", "fsync"):
            for nth, spent in ((1, 0), (2, 0.1)):
                with self.subTest(call=call, nth=nth):
                    self.progress.unlink(missing_ok=True)
                    with self.failing(call, nth):
                        code, err = self.main("0.4", "0.6", [reply(0.1)] * 2, turns=2)
                    self.assertEqual((code, self.limits), (2, ["0.4"] * (nth - 1)))
                    self.assertIn("could not be logged, so it was not launched", err)
                    self.assertTrue(self.result.exists(), "no spend result was published")
                    settled = self.settled()
                    self.assertEqual((settled["spend_usd"], settled["stop_reason"]),
                                     (spent, "runner_failure"))
                    rows = self.rows()
                    self.assertEqual([row["case"] for row in rows], CASES[:1])
                    self.assertEqual((rows[0]["spend_usd"], rows[0]["sessions"]), (spent, nth - 1))
                    self.assertNotIn("spend_basis", rows[0])
                    self.result.unlink()

    def test_an_unread_turn_before_a_logging_failure_still_publishes_nothing(self):
        budget = MODULE.SpendBudget("0.4", "1")
        budget.begin_case()
        budget.start_turn(budget.turn_limit())
        budget.halt("a native turn could not be logged")
        budget.finish_case(CASES[0], budget.measure({"observation": "seen"}))
        with self.assertRaisesRegex(MODULE.SpendAccountingError, "without trustworthy spend"):
            budget.result("run-id", CASES)

    def test_a_short_write_that_completes_is_logged_whole(self):
        real = os.write
        with mock.patch.object(MODULE.os, "write", side_effect=lambda descriptor, data:
                               real(descriptor, data[:40] if b"turn" in data else data)), \
                self.assertRaises(Killed):
            self.main("0.4", "0.6", [Killed()])
        code, err = self.main("0.4", "0.6", [])
        self.assertEqual((code, self.limits), (2, []))
        self.assertIn("0.4 USD of earlier spend is assumed", err)

    def test_a_turn_line_after_a_torn_line_stays_readable(self):
        self.progress.write_text('{"case": "cost-pos')
        self.progress.chmod(0o600)
        real = os.write

        def torn_routing(descriptor, data):  # the round's own first line is cut short too
            return real(descriptor, data[:20] if b'"declared": "tier_routing"' in data else data)

        with mock.patch.object(MODULE.os, "write", side_effect=torn_routing), \
                self.assertRaises(Killed):
            self.main("0.4", "0.6", [Killed()])
        code, _err = self.main("0.4", "0.6", [])
        self.assertEqual((code, self.limits), (2, []))

    def test_a_turn_whose_sync_failed_is_not_launched_or_charged(self):
        # The line stays in the log when it cannot be taken back either; its row accounts for it.
        with self.failing("fsync", 2), \
                mock.patch.object(MODULE.os, "ftruncate", side_effect=OSError(errno.EIO, "io")):
            code, _err = self.main("0.4", "0.6", [reply(0.1)], turns=2)
        self.assertEqual((code, self.limits), (2, ["0.4"]))
        self.assertEqual(self.rows()[0]["spend_usd"], 0.1)
        # Only the 0.10 reported counts, so the 0.60 cap still covers a full turn.
        code, _err = self.main("0.4", "0.6", [reply(0.1)] * 2)
        self.assertEqual((code, self.limits), (0, ["0.4", "0.4"]))

    def test_a_swallowed_accounting_error_launches_no_further_turn(self):
        budget = MODULE.SpendBudget("0.4", "1")
        with self.assertRaises(MODULE.SpendAccountingError):
            budget.unknown("unread")
        with self.assertRaisesRegex(MODULE.SpendAccountingError, "unread"):
            budget.turn_limit()

    def test_a_narrower_selection_is_charged_for_the_cases_it_leaves_out(self):
        with self.assertRaises(Killed):
            self.main("0.4", "0.6", [Killed()])
        code, _err = self.main("0.4", "0.6", [], names=CASES[1:])
        self.assertEqual((code, self.limits), (2, []))

    def test_a_finished_row_counts_when_its_case_is_not_selected(self):
        self.main("0.4", "0.6", [reply(0.35)], names=CASES[:1])
        code, _err = self.main("0.4", "0.6", [reply(0.1)], names=CASES[1:])
        self.assertEqual((code, self.limits), (0, ["0.25"]))

    def test_spend_under_another_client_version_counts_but_its_verdict_does_not(self):
        self.main("0.4", "0.6", [reply(0.35)], names=CASES[:1])
        code, _err = self.main("0.4", "0.6", [reply(0.25)], names=CASES[:1], version="9.9.10")
        self.assertEqual((code, self.limits), (0, ["0.25"]))
        # Nothing under this version to report and nothing left to spend: refused, at zero.
        code, err = self.main("0.4", "0.6", [], names=CASES[:1], version="9.9.11")
        self.assertEqual((code, self.limits), (2, []))
        self.assertIn("already holds has reached the spend cap", err)
        self.assertEqual(self.settled()["spend_usd"], 0)

    def test_an_unbudgeted_row_accounts_for_no_logged_turn(self):
        with self.assertRaises(Killed):
            self.main("0.4", "0.6", [Killed()])
        header = {key: value for key, value in json.loads(
            self.progress.read_text().splitlines()[0]).items() if key != "declared"}
        with self.progress.open("a") as log:
            log.write(json.dumps(dict(header, case=CASES[0], result="passed", observation="ok",
                                      sessions=1, spend_usd=0.05)) + "\n")
        code, err = self.main("0.4", "0.6", [])
        self.assertEqual((code, self.limits), (2, []))
        self.assertIn("0.4 USD of earlier spend is assumed", err)

    def test_known_spend_is_charged_exactly_and_never_refused_for_a_partial_cap(self):
        error = reply(0.3)
        error.stdout = json.dumps({"result": "no", "is_error": True, "total_cost_usd": 0.3})
        self.main("0.4", "0.6", [error, reply(0.1)])
        self.assertNotIn("spend_basis", self.rows()[0])
        code, _err = self.main("0.4", "0.6", [reply(0.05)])
        self.assertEqual((code, self.limits), (0, ["0.2"]))
        self.assertEqual(self.settled()["spend_usd"], 0.05)

    def test_a_row_without_spend_is_charged_the_limit_it_recorded(self):
        for row, total in (({"sessions": 2, "max_budget_usd": "0.3"}, 0.6), ({"sessions": 0}, 0),
                           ({}, 0), ({"sessions": 1, "spend_usd": "free",
                                      "max_budget_usd": "0.3"}, 0.3)):
            with self.subTest(row=row):
                budget = MODULE.SpendBudget("0.4", "2")
                budget.restore_attempt(dict(row, case=CASES[0]))
                self.assertEqual((float(budget.total), float(budget.assumed)), (total, total))

    def logged_row(self, **fields):
        """A log an earlier run left, holding one row and no budget fields but those given."""
        self.main("0.4", "0.6", [reply(0)], names=CASES[:1])
        added = ("attempt_id", "max_budget_usd", "spend_usd", "sessions")
        row = {key: value for key, value in self.rows()[0].items() if key not in added}
        self.progress.write_text(json.dumps(dict(row, **fields)) + "\n")

    def test_a_row_of_unknown_cost_and_no_limit_refuses_the_resume(self):
        for fields in ({"result": "unverified", "sessions": 1},
                       {"result": "passed", "sessions": 1, "spend_status": "unknown"},
                       {"result": "unverified", "sessions": "two", "max_budget_usd": "0.4"}):
            for names in (CASES, CASES[1:]):
                with self.subTest(fields=fields, names=names):
                    self.logged_row(**fields)
                    code, err = self.main("0.1", "0.6", [reply(0.1)] * 2, names=names)
                    self.assertEqual((code, self.limits), (2, []))
                    self.assertIn("holds an attempt at cost-posture of unknown cost with no "
                                  "recorded limit, so what it spent cannot be bounded; start a "
                                  "new progress log", err)
                    self.assertEqual(self.settled()["spend_usd"], 0)

    def test_a_log_that_did_not_log_its_turns_refuses_a_budgeted_resume(self):
        with self.assertRaises(Killed):
            self.main("0.4", "0.6", [Killed()])
        declared = json.loads(self.progress.read_text().splitlines()[0])
        mark = declared.pop("turns_logged", None)
        self.progress.write_text(json.dumps(declared) + "\n")
        code, err = self.main("0.4", "0.6", [reply(0.1)] * 2)
        self.assertEqual((code, self.limits), (2, []))
        self.assertIn("the progress log was written before turns were logged, or by a run without "
                      "a spend cap, so its spend cannot be bounded; start a new progress log", err)
        self.assertEqual(self.settled()["spend_usd"], 0)

        self.progress.write_text(json.dumps(declared) + "\n")

        def runner(_client, name, *_args):
            return {"case": name, "result": "passed", "observation": "ok", "sessions": 1}

        def git(*args):
            return "" if args[0] == "status" else COMMIT

        with mock.patch.object(MODULE, "client_version", return_value="9.9.9"), \
                mock.patch.object(MODULE, "git", side_effect=git):
            data = MODULE.record(CLIENT, CASES, MODEL, False, runner=runner, confirmed=(CLIENT,),
                                 progress=self.progress, tier_routing=declared["tier_routing"])
        self.assertEqual(data["cases"], {name: "passed" for name in CASES})
        # That run logged no turns either, so its own declaration carries no mark.
        self.assertEqual(json.loads(self.progress.read_text().splitlines()[1]), declared)
        self.assertIs(mark, True)

    def test_a_row_cut_short_before_its_newline_still_counts(self):
        self.logged_row(result="unverified", sessions=1, spend_usd=0.35)
        self.progress.write_text(self.progress.read_text().rstrip("\n"))
        code, _err = self.main("0.4", "0.6", [reply(0.1)] * 2)
        self.assertEqual((code, self.limits), (0, ["0.25", "0.15"]))

    def test_a_case_row_written_in_pieces_is_whole(self):
        real = os.write
        with mock.patch.object(MODULE.os, "write", side_effect=lambda descriptor, data:
                               real(descriptor, data[:40])):
            self.main("0.4", "0.6", [reply(0.35)], names=CASES[:1])
        self.assertEqual([row["spend_usd"] for row in self.rows()], [0.35])

    def test_an_unread_turn_is_charged_the_limit_it_was_given(self):
        for last in (reply(None), Killed()):
            with self.subTest(last=type(last).__name__):
                self.progress.unlink(missing_ok=True)
                with contextlib.suppress(Killed):
                    self.main("0.4", "0.6", [reply(0.3), reply(0.2), last], names=CASES[:1],
                              turns=3)
                self.assertEqual(self.limits, ["0.4", "0.3", "0.1"])
                killed = isinstance(last, Killed)
                turns = [json.loads(line)["max_budget_usd"] for line in
                         self.progress.read_text().splitlines() if '"declared": "turn"' in line]
                self.assertEqual(turns, ["0.4", "0.3", "0.1"])
                if not killed:
                    self.assertEqual(self.rows()[0]["spend_usd"], 0.6)
                # 1.00 less what may have been spent leaves a full turn; a kill keeps no reading.
                code, _err = self.main("0.4", "1.2" if killed else "1", [reply(0.1)],
                                       names=CASES[:1])
                self.assertEqual((code, self.limits), (0, ["0.4"]))

    def test_a_client_that_never_started_is_charged_nothing(self):
        failed = OSError(errno.EMFILE, "Too many open files")
        code, _err = self.main("0.4", "0.6", [reply(0.1), failed], names=CASES[:1], turns=2)
        row = self.rows()[0]
        self.assertEqual((code, row["spend_usd"], row["sessions"]), (1, 0.1, 1))
        self.assertNotIn("spend_basis", row)
        self.assertEqual(self.settled()["spend_usd"], 0.1)
        code, _err = self.main("0.4", "0.6", [reply(0.1)], names=CASES[:1])
        self.assertEqual((code, self.limits), (0, ["0.4"]))

    def test_run_reports_a_start_only_once_the_process_exists(self):
        started = []
        with self.assertRaises(OSError):
            MODULE.run([self.root / "absent"], on_start=lambda: started.append(True))
        self.assertEqual(started, [])
        script = "import sys; print(sys.stdin.read() + 'out'); sys.exit(3)"
        result = MODULE.run([sys.executable, "-c", script], stdin=subprocess.DEVNULL,
                            on_start=lambda: started.append(True), timeout=60)
        self.assertEqual((started, result.returncode, result.stdout), ([True], 3, "out\n"))
        with self.assertRaises(subprocess.TimeoutExpired):
            MODULE.run([sys.executable, "-c", "import time; time.sleep(60)"],
                       on_start=lambda: started.append(True), timeout=0.1)
        self.assertEqual(len(started), 2)

    def test_a_failure_after_the_client_started_is_still_charged(self):
        def client(_argv, on_start, **_kwargs):
            on_start()
            raise OSError(errno.EPERM, "Operation not permitted")

        with mock.patch.object(self, "client", client, create=True):
            self.main("0.4", "0.6", [])
        self.assertEqual((self.rows()[0]["spend_usd"], self.rows()[0]["spend_basis"]), (0.4, "cap"))


if __name__ == "__main__":
    unittest.main()
