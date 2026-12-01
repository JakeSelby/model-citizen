"""A per-run budget over the spend cap is refused with its own code and the figures that broke it.

The Studio's draft test and replay forms show the reason beside the code, so the person sees which
limit was exceeded and by how much rather than a bare `replay_refused`.
"""
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_harness import REPO  # noqa: E402,F401  (puts lib/ on the path)
from harness_core.studio import replay  # noqa: E402
import test_studio_draft_tests as draft_test_routes  # noqa: E402


class ReasonedHandler(draft_test_routes.Handler):
    """The route test handler, keeping the reason a refusal carries beside its code."""

    def _error(self, code, name, reason=None):
        self.response = (code, dict({"error": name}, **({"reason": reason} if reason else {})))


def parse_with(maximum, cap):
    body = dict(draft_test_routes.draft_request().as_dict(), max_budget_usd=maximum, spend_cap_usd=cap)
    return replay.ReplayRequest.parse(body)


class BudgetOverCapTests(unittest.TestCase):
    def test_the_refusal_names_both_limits_and_the_excess(self):
        with self.assertRaises(replay.ReplayRefusal) as caught:
            parse_with("30", "25")
        self.assertEqual(caught.exception.code, "replay_budget_over_cap")
        self.assertEqual(caught.exception.reason,
                         "The per-run budget of $30 is over the spend cap of $25 by $5.")
        self.assertEqual(str(caught.exception), "--max-budget-usd cannot exceed --spend-cap")

    def test_fractional_figures_keep_their_cents(self):
        with self.assertRaises(replay.ReplayRefusal) as caught:
            parse_with("2.5", "1.25")
        self.assertEqual(caught.exception.reason,
                         "The per-run budget of $2.5 is over the spend cap of $1.25 by $1.25.")

    def test_a_budget_equal_to_the_cap_is_admitted(self):
        self.assertEqual(parse_with("25", "25").max_budget_usd, "25")

    def test_the_draft_test_plan_route_sends_the_code_and_reason(self):
        with tempfile.TemporaryDirectory() as root:
            supervisor = draft_test_routes.Runs(Path(root) / "runs")
            route = next(item for item in draft_test_routes.server.ROUTES.entries
                         if item.path == "/api/configure/test/plan")
            admission = draft_test_routes.Admission()
            handler = ReasonedHandler(supervisor, dict(
                draft="tuned", request=dict(draft_test_routes.FORM, max_budget_usd="30",
                                            spend_cap_usd="25"), **draft_test_routes.PLAN))
            with draft_test_routes.draft_at(), draft_test_routes.mock.patch.object(
                    draft_test_routes.server, "_replay_admission", return_value=admission):
                route.handler(handler, route)
        self.assertEqual(handler.response, (400, {
            "error": "replay_budget_over_cap",
            "reason": "The per-run budget of $30 is over the spend cap of $25 by $5."}))
        self.assertEqual(admission.started, [])


if __name__ == "__main__":
    unittest.main()
