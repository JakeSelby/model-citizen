"""A resumed budgeted round charges the per-run cap for a turn whose spend was never read."""
import contextlib
import errno
import io
import json
import os
import subprocess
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
                mock.patch.object(MODULE, "run", side_effect=client), \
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

    def test_a_row_without_spend_is_charged_by_the_sessions_it_launched(self):
        for row, total in (({"sessions": 2}, 0.8), ({"sessions": 0}, 0), ({}, 0),
                           ({"sessions": "two"}, 0.4),
                           ({"sessions": 1, "spend_usd": "free"}, 0.4)):
            with self.subTest(row=row):
                budget = MODULE.SpendBudget("0.4", "2")
                budget.restore_attempt(row)
                self.assertEqual((float(budget.total), float(budget.assumed)), (total, total))


if __name__ == "__main__":
    unittest.main()
