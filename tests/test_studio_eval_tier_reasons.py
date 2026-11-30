"""The eval tier refusals the Studio cannot name by their generic code carry plain words beside it.

A per-run cap over the spend cap and a rule-detection directory that is not there both answer
`invalid_request`; the reason says what to change, and the Evals page shows it.
"""
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_harness import REPO  # noqa: E402,F401  (puts lib/ on the path)
from harness_core.studio import eval_tiers, server  # noqa: E402
import test_studio_eval_tiers as tier_routes  # noqa: E402


class ReasonedHandler(tier_routes.Handler):
    """The route test handler, keeping the reason a refusal carries beside its code."""

    def _error(self, code, name, reason=None):
        self.response = (code, dict({"error": name}, **({"reason": reason} if reason else {})))


def call(path, body, supervisor=None):
    route = next(item for item in server.ROUTES.entries if item.path == path)
    handler = ReasonedHandler(body, supervisor)
    route.handler(handler, route)
    return handler.response


class EvalTierReasonTests(unittest.TestCase):
    def test_a_micro_tier_cap_below_the_run_says_by_how_much(self):
        status, payload = call("/api/evals/preview", {"request": {
            "suite": "micro-tier", "target": {"kind": "installed", "ref": "HEAD"},
            "max_budget_usd": "5", "spend_cap_usd": "1"}})
        self.assertEqual((status, payload), (400, {
            "error": "invalid_request",
            "reason": "The per-run cap of $5 is over the spend cap of $1 by $4: lower the per-run "
                      "cap or raise the spend cap."}))

    def test_a_missing_raw_directory_says_what_rule_detection_needs(self):
        with tempfile.TemporaryDirectory() as tmp:
            supervisor = tier_routes.FakeSupervisor(tmp)
            status, payload = call("/api/evals/run", {
                "suite": "rule-detection", "raw": str(Path(tmp) / "no-such-raw")}, supervisor)
        self.assertEqual(status, 400)
        self.assertEqual(payload["error"], "invalid_request")
        self.assertIn("absolute path of a saved raw directory that exists", payload["reason"])

    def test_other_invalid_requests_still_carry_no_reason(self):
        self.assertEqual(call("/api/evals/preview", {"request": {"suite": "nope"}}),
                         (400, {"error": "invalid_request"}))
        with self.assertRaises(eval_tiers.EvalTierError) as caught:
            eval_tiers.PaidRequest.parse(tier_routes.paid_request(max_budget_usd="60"))
        self.assertEqual(caught.exception.code, "invalid_request")


if __name__ == "__main__":
    unittest.main()
