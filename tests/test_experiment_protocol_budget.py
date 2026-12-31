"""The pre-registration's structured `Definitive budget` field: how the engine reads it, how the
runner's check holds a declared one to its shape, and which committed plans declare one. No test
here launches an agent or calls a model."""
import subprocess
import tempfile
import unittest
from pathlib import Path

from test_experiment_protocol import DAY, PROTOCOL, TEMPLATE, commit_plan, filled_plan, new_repo


def with_budget(value):
    text = filled_plan()
    start = text.index("- **Definitive budget:**")
    end = text.index("\n- **Other:**", start)
    return text[:start] + "- **Definitive budget:** " + value + text[end:]


class DeclarationTests(unittest.TestCase):
    def test_the_template_and_a_filled_copy_declare_no_budget(self):
        self.assertIsNone(PROTOCOL.budget_declaration(TEMPLATE))
        self.assertIsNone(PROTOCOL.budget_declaration(filled_plan()))
        self.assertEqual(PROTOCOL.budget_problems(filled_plan()), [])

    def test_an_absent_none_or_placeholder_field_declares_no_budget(self):
        for value in ("none", "None: a pilot", "<per_run_usd=AMOUNT>"):
            self.assertIsNone(PROTOCOL.budget_declaration(with_budget(value)), value)
        self.assertIsNone(PROTOCOL.budget_declaration("## Guardrails\n\n- **Spend:** 2 USD, 40 USD\n"))

    def test_a_partly_filled_budget_is_declared_and_refused(self):
        for value in ("per_run_usd=2.50, whole_run_cap_usd=<AMOUNT>",
                      "per_run_usd=<AMOUNT>, whole_run_cap_usd=570"):
            text = with_budget(value)
            self.assertEqual(PROTOCOL.budget_declaration(text), value)
            self.assertTrue(PROTOCOL.budget_problems(text), value)

    def test_the_spend_prose_is_never_read_as_a_budget(self):
        text = filled_plan().replace("- **Spend:** filled", "- **Spend:** per_run_usd=2, whole_run_cap_usd=40")
        self.assertIsNone(PROTOCOL.budget_declaration(text))

    def test_a_well_formed_value_parses_to_the_launch_keys_as_written(self):
        for value in ("per_run_usd=2.50, whole_run_cap_usd=570",
                      "`per_run_usd=2.50, whole_run_cap_usd=570`",
                      "whole_run_cap_usd = 570, per_run_usd = 2.50"):
            declared = PROTOCOL.budget_declaration(with_budget(value))
            self.assertEqual(PROTOCOL.parse_budget(declared),
                             ({"per_run_usd": "2.50", "whole_run_cap_usd": "570"}, [], []), value)
        self.assertEqual(set(PROTOCOL.BUDGET_KEYS), {"per_run_usd", "whole_run_cap_usd"})

    def test_a_missing_key_is_named_apart_from_a_malformed_value(self):
        self.assertEqual(PROTOCOL.parse_budget("per_run_usd=2"), (None, ["whole_run_cap_usd"], []))
        budget, missing, malformed = PROTOCOL.parse_budget("per_run_usd=0, whole_run_cap_usd=x")
        self.assertEqual((budget, missing), (None, []))
        self.assertEqual(len(malformed), 2)
        for value in ("per_run_usd=-1, whole_run_cap_usd=4", "per_run_usd=1e1, whole_run_cap_usd=40",
                      "per_run_usd=01, whole_run_cap_usd=40", "per_run_usd=2, whole_run_cap_usd=40, x=1",
                      "per_run_usd=2, per_run_usd=2, whole_run_cap_usd=40",
                      "per_run_usd=41, whole_run_cap_usd=40", "two dollars"):
            self.assertIsNone(PROTOCOL.parse_budget(value)[0], value)
            self.assertTrue(PROTOCOL.parse_budget(value)[2], value)


class CheckTests(unittest.TestCase):
    def test_check_refuses_a_malformed_declaration_and_passes_a_valid_or_absent_one(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo = new_repo(Path(tmp) / "r")
            fine = commit_plan(repo, "%s-definitive.md" % DAY.isoformat(),
                               with_budget("per_run_usd=2, whole_run_cap_usd=40"))
            self.assertEqual(PROTOCOL.check(str(fine), repo, today=DAY)[0], [])
            plain = commit_plan(repo, "%s-plain.md" % DAY.isoformat(), filled_plan())
            self.assertEqual(PROTOCOL.check(str(plain), repo, today=DAY)[0], [])
            broken = commit_plan(repo, "%s-broken.md" % DAY.isoformat(), with_budget("per_run_usd=2"))
            errors, _record = PROTOCOL.check(str(broken), repo, today=DAY)
            self.assertEqual(len(errors), 1, errors)
            self.assertIn("Definitive budget lacks whole_run_cap_usd=AMOUNT", errors[0])
            self.assertIn(PROTOCOL.BUDGET_SHAPE, errors[0])


class DefinitivePlansTests(unittest.TestCase):
    def test_only_plans_committed_at_head_with_a_declaration_are_listed(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo = new_repo(Path(tmp) / "r")
            self.assertEqual(PROTOCOL.definitive_plans(repo), [])
            commit_plan(repo, "%s-plain.md" % DAY.isoformat(), filled_plan())
            declared = commit_plan(repo, "%s-definitive.md" % DAY.isoformat(),
                                   with_budget("per_run_usd=2, whole_run_cap_usd=40"))
            # An uncommitted declaration, and a file outside the directory, never count.
            plain = Path(repo) / PROTOCOL.DIRECTORY / ("%s-plain.md" % DAY.isoformat())
            plain.write_text(with_budget("per_run_usd=1, whole_run_cap_usd=5"), encoding="utf-8")
            (Path(repo) / "elsewhere.md").write_text(with_budget("per_run_usd=1, whole_run_cap_usd=5"),
                                                    encoding="utf-8")
            listed = PROTOCOL.definitive_plans(repo)
            self.assertEqual([rel for rel, _text in listed],
                             [declared.relative_to(repo).as_posix()])
        with tempfile.TemporaryDirectory() as tmp:
            self.assertEqual(PROTOCOL.definitive_plans(tmp), [])  # not a repository

    def test_a_committed_plan_with_a_staged_deletion_is_still_listed(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo = new_repo(Path(tmp) / "r")
            declared = commit_plan(repo, "%s-definitive.md" % DAY.isoformat(),
                                   with_budget("per_run_usd=2, whole_run_cap_usd=40"))
            rel = declared.relative_to(repo).as_posix()
            subprocess.run(["git", "-C", str(repo), "rm", "-q", "--cached", rel], check=True)
            self.assertEqual([found for found, _text in PROTOCOL.definitive_plans(repo)], [rel])


if __name__ == "__main__":
    unittest.main()
