# SPDX-License-Identifier: MIT
"""The example identity is never an answer: the draft read names it and a save of it is refused, by
the rule `citizen doctor` reports."""
from __future__ import annotations

import copy
import json
import unittest
from unittest import mock

from test_studio_settings import ROOT, harness, settings

EXAMPLE = json.loads((ROOT / "config.example.json").read_text(encoding="utf-8"))
CHECKED = ["identity." + key for key in harness.PLACEHOLDER_IDENTITY_KEYS]


class ExampleIdentityTests(unittest.TestCase):
    def setUp(self):
        self.config = copy.deepcopy(EXAMPLE)
        draft = {"draft": {"name": "first-run", "revision": "a" * 40}, "config": self.config}
        for target, name, value in (
                (settings.drafts, "read_config", draft),
                (settings.integrations, "resolve", {"availability": "missing", "reason": "none"})):
            patcher = mock.patch.object(target, name, return_value=value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def refused(self, changes):
        with mock.patch.object(settings.drafts, "replay_config_request", return_value=None), \
                mock.patch.object(settings.drafts, "checkpoint_config") as checkpoint:
            saved = settings.save(ROOT, "first-run", "a" * 40, "key", changes)
        if not saved["saved"]:
            checkpoint.assert_not_called()
        return {error["path"]: error["message"] for error in saved["errors"]}

    def test_the_read_names_the_fields_the_doctor_calls_unset(self):
        self.assertEqual(settings.read(ROOT, "first-run")["example_identity"], CHECKED)
        self.assertEqual([p.split(".")[1] for p in CHECKED], harness.placeholder_identity(self.config))
        self.config["identity"].update(name="Casey", role="Runs the demo", github="casey")
        self.assertEqual(settings.read(ROOT, "first-run")["example_identity"], [])

    def test_saving_an_example_value_is_refused_on_its_field(self):
        errors = self.refused({path: EXAMPLE["identity"][path.split(".")[1]] for path in CHECKED})
        self.assertEqual(errors, {path: "is still the example value; enter your own" for path in CHECKED})

    def test_saving_an_empty_name_or_role_is_refused(self):
        errors = self.refused({"identity.name": "", "identity.role": " "})
        self.assertEqual(errors, {"identity.name": "is required", "identity.role": "is required"})

    def test_a_real_identity_saves_and_another_field_never_asks_for_one(self):
        self.assertEqual(self.refused({"identity.name": "Casey", "identity.role": "Runs the demo",
                                       "identity.github": ""}), {})
        self.assertEqual(self.refused({"identity.pronouns": "she/her"}), {})


if __name__ == "__main__":
    unittest.main()
