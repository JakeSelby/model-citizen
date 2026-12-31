"""A paid runner's spend result is refused, never crashed on, when a field is malformed."""
import json
import os
import tempfile
import unittest
from pathlib import Path

from test_harness import harness  # noqa: F401  (puts lib/ on the import path)
from harness_core.studio import spend_guard

RUN_ID = "00000000-0000-4000-8000-000000000001"


class SpendResultValidationTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.directory = Path(self.temporary.name).resolve() / "result"
        self.directory.mkdir(mode=0o700)

    def read(self, text, cases=("case-one",)):
        result = self.directory / spend_guard.RESULT_NAME
        if result.exists():
            result.unlink()
        result.write_text(text, encoding="utf-8")
        result.chmod(0o600)
        descriptor = os.open(str(self.directory), os.O_RDONLY | os.O_DIRECTORY)
        try:
            return spend_guard.read_result(descriptor, RUN_ID, list(cases))
        finally:
            os.close(descriptor)

    @staticmethod
    def value(**changes):
        value = {"schema_version": 1, "run_id": RUN_ID, "spend_usd": 0.5,
                 "cases": [{"id": "case-one", "status": "completed", "spend_usd": 0.5}],
                 "stop_reason": None}
        value.update(changes)
        return value

    def test_a_valid_result_still_reads(self):
        self.assertEqual(self.read(json.dumps(self.value()))["spend_usd"], 0.5)
        zero = self.value(spend_usd=0,
                          cases=[{"id": "case-one", "status": "completed", "spend_usd": 0}])
        self.assertEqual(self.read(json.dumps(zero))["spend_usd"], 0.0)

    def test_a_boolean_schema_version_is_refused(self):
        with self.assertRaisesRegex(spend_guard.SpendGuardError, "identity or schema"):
            self.read(json.dumps(self.value(schema_version=True)))

    def test_an_unhashable_stop_reason_is_a_spend_error(self):
        with self.assertRaisesRegex(spend_guard.SpendGuardError, "stop reason"):
            self.read(json.dumps(self.value(stop_reason=["spend_cap"])))

    def test_an_integer_beyond_float_range_is_a_spend_error(self):
        huge = "1" + "0" * 400
        text = json.dumps(self.value()).replace('"spend_usd": 0.5,', '"spend_usd": %s,' % huge, 1)
        with self.assertRaisesRegex(spend_guard.SpendGuardError, "reported spend"):
            self.read(text)

    def test_a_completed_case_without_spend_is_refused(self):
        value = self.value(spend_usd=0, cases=[{"id": "case-one", "status": "completed"}])
        with self.assertRaisesRegex(spend_guard.SpendGuardError, "completed case"):
            self.read(json.dumps(value))

    def test_an_omitted_case_with_a_stop_reason_is_still_zero(self):
        value = self.value(spend_usd=0.5, stop_reason="spend_cap")
        result = self.read(json.dumps(value), cases=("case-one", "case-two"))
        self.assertEqual([row["status"] for row in result["cases"]], ["completed", "not_run"])


if __name__ == "__main__":
    unittest.main()
