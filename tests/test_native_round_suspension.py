"""The native round can be suspended by one dated switch, and never silently."""
import json
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from test_harness import REPO
from test_release import load
from harness_core import compatibility

SWITCH = {"schema_version": 1, "since": "2026-12-31", "issue": 1439,
          "last_qualified_release": "1.2.3", "reason": "The flow is being reassessed."}
LIMITATION = ("The v1.3.0 release is tested but not natively qualified: the native qualification "
              "round has been suspended as a release requirement since 2026-12-31 (#1439), so no "
              "round ran for it. v1.2.3 is the last natively qualified release.")
GAPS = ["cli-macos is unqualified", "cli-linux is unqualified"]


class Fixture(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        subprocess.run(["git", "init", "--quiet", "-b", "main", str(self.root)], check=True)
        (self.root / "compatibility").mkdir()
        (self.root / "VERSION").write_text("1.3.0\n")
        (self.root / "product.json").write_text((REPO / "product.json").read_text())
        (self.root / "compatibility/migration.json").write_text(json.dumps({
            "schema_version": 1, "harness_version": "1.3.0", "summary": "Review it.",
            "actions": ["Preview."], "recovery": ["Go back."]}))
        self.data = {
            "schema_version": 1, "harness_version": "1.3.0", "release_state": "candidate",
            "required_cases": ["installation"],
            "native_round_suspension": dict(SWITCH),
            "clients": [{"id": name, "runtime": "fixture", "status": status,
                         "required_for_release": required, "evidence": []}
                        for name, status, required in (("cli-macos", "unqualified", True),
                                                       ("cli-linux", "unqualified", True),
                                                       ("editor", "planned", False))],
            "limitations": ["Existing limitation.", LIMITATION],
        }
        self.write()
        self.commit("candidate")

    def git(self, *args):
        return subprocess.check_output(
            ["git", "-C", str(self.root), "-c", "user.name=t", "-c", "user.email=t", *args],
            text=True).strip()

    def write(self):
        (self.root / "compatibility/catalog.json").write_text(json.dumps(self.data))

    def commit(self, message):
        self.git("add", ".")
        self.git("commit", "--quiet", "--allow-empty", "-m", message)
        return self.git("rev-parse", "HEAD")

    def release(self, **changes):
        """Pin the commit under test and mark the version released, as a release pull request does."""
        self.data.update(changes, release_state="released",
                         qualification_source_commit=self.git("rev-parse", "HEAD"))
        self.write()
        self.commit("release")

    def preflight(self):
        """The preflight with every check that is not about the catalog answered."""
        module = load("release_preflight")
        with patch.object(module.catalog, "projection_drift", return_value=[]), \
                patch.object(module, "studio_bundle_errors", return_value=[]), \
                patch.object(module.sync_about, "authenticated", return_value=False), \
                patch.object(module.studio_lifecycle_acceptance, "evidence_errors",
                             return_value=[]) as studio:
            errors = module.check(self.root, warn=lambda _: None)
        self.studio_commit = studio.call_args.args[1]
        return errors


class SuspendedTests(Fixture):
    def test_a_candidate_with_no_evidence_passes_the_release_check_and_the_preflight(self):
        self.assertEqual(compatibility.release_errors(self.root), [])
        self.assertEqual(self.preflight(), [])

    def test_the_same_version_moves_to_released_and_still_answers_for_its_frozen_source(self):
        frozen = self.git("rev-parse", "HEAD")
        self.release()
        self.assertEqual(self.preflight(), [])
        self.assertEqual(self.studio_commit, frozen)
        (self.root / "lib").mkdir()
        (self.root / "lib/changed.py").write_text("changed = True\n")
        self.commit("runtime change")
        self.assertEqual(self.preflight(),
                         ["current runtime source differs from the released qualification source"])

    def test_a_release_still_pins_its_frozen_commit(self):
        self.data["release_state"] = "released"
        self.write()
        with self.assertRaisesRegex(ValueError, "requires a full qualification source commit"):
            compatibility.catalog(self.root)

    def test_the_notes_and_the_preflight_basis_repeat_the_disclosure(self):
        self.release()
        text = load("release_notes").notes(self.root)
        self.assertIn("Qualification basis: " + LIMITATION, text)
        self.assertIn("- cli-macos: unqualified", text)
        self.assertNotIn(": qualified", text)
        self.assertNotIn("native evidence recorded", text)
        self.assertEqual(compatibility.qualification_disclosure(self.data), LIMITATION)

    def test_a_release_that_omits_or_rewords_the_limitation_is_refused(self):
        for limitations in ([], ["Existing limitation."], [LIMITATION.replace("not ", "")]):
            with self.subTest(limitations=limitations):
                self.release(limitations=limitations)
                with self.assertRaisesRegex(ValueError, "must carry the limitation"):
                    compatibility.catalog(self.root)

    def test_a_candidate_that_omits_the_limitation_is_readable_but_not_releasable(self):
        self.data["limitations"] = []
        self.write()
        compatibility.catalog(self.root)
        self.assertEqual(len(compatibility.release_errors(self.root)), 1)
        self.assertIn(LIMITATION, compatibility.release_errors(self.root)[0])

    def test_a_qualified_claim_without_evidence_is_refused(self):
        for ids in (("cli-macos",), ("cli-macos", "cli-linux"), ("editor",)):
            with self.subTest(ids=ids):
                for row in self.data["clients"]:
                    row["status"] = "qualified" if row["id"] in ids else "unqualified"
                self.release()
                with self.assertRaisesRegex(ValueError, "missing acceptance cases"):
                    compatibility.catalog(self.root)

    def test_a_partly_evidenced_version_cannot_mix_the_two_claims(self):
        self.data["clients"][0]["status"] = "qualified"
        self.release()
        with patch.object(compatibility, "evidence_errors", return_value=[]), \
                self.assertRaisesRegex(ValueError, "cli-macos is qualified in a version that relies"):
            compatibility.catalog(self.root)

    def test_a_required_client_must_read_unqualified(self):
        self.data["clients"][0]["status"] = "planned"
        self.write()
        self.assertIn("must be unqualified", compatibility.release_errors(self.root)[0])

    def test_a_required_client_keeps_no_evidence_link_from_an_earlier_release(self):
        self.release()
        self.assertEqual(self.data["clients"][0]["evidence"], [])
        self.assertEqual(compatibility.release_errors(self.root), [])
        self.data["clients"][0]["evidence"] = [
            {"path": "compatibility/evidence/cli-macos-1.2.3.json", "sha256": "0" * 64}]
        self.write()
        self.commit("stale link")
        with self.assertRaisesRegex(ValueError, "cli-macos links evidence .* evidence list must be empty"):
            compatibility.catalog(self.root)

    def test_dropping_the_required_clients_does_not_drop_the_disclosure(self):
        for row in self.data["clients"]:
            row["required_for_release"] = False
        self.release(limitations=[])
        with self.assertRaisesRegex(ValueError, "must carry the limitation"):
            compatibility.catalog(self.root)

    def test_the_last_qualified_release_must_be_older(self):
        self.data["native_round_suspension"]["last_qualified_release"] = "1.3.0"
        self.write()
        self.assertIn("must be older than v1.3.0", compatibility.release_errors(self.root)[0])

    def test_a_fully_evidenced_version_does_not_rely_on_the_suspension(self):
        for row in self.data["clients"][:2]:
            row["status"] = "qualified"
        self.assertFalse(compatibility.under_suspension(self.data))
        self.assertEqual(compatibility.qualification_disclosure(self.data),
                         "native evidence recorded for this release")

    def test_no_later_patch_can_carry_evidence_the_release_never_had(self):
        source = "a" * 40
        self.data.update(release_state="released", harness_version="1.3.1",
                         qualification_source_commit=source, qualification_reuse={
                             "schema_version": 1, "kind": "carry-forward", "prior_version": "1.3.0",
                             "prior_tag": "v1.3.0", "evidence_version": "1.3.0",
                             "qualification_source_commit": source,
                             "includes_bootstrap_exception": False,
                             "limitation": compatibility.canonical_reuse_limitation(
                                 "carry-forward", "1.3.1", "v1.3.0", "1.3.0", False)})
        with self.assertRaisesRegex(ValueError, "no native evidence to carry forward"):
            compatibility.qualification_reuse(self.root, self.data)

    def test_the_studio_reads_no_qualification_source_for_such_a_version(self):
        from harness_core.studio import evals
        self.release()
        answer = evals.compatibility_evidence(self.root)
        self.assertEqual((answer["state"], answer["qualification_source"]), ("ready", None))
        self.assertIn(LIMITATION, answer["limitations"])


class RequiredTests(Fixture):
    def setUp(self):
        super().setUp()
        del self.data["native_round_suspension"]
        self.write()
        self.commit("remove the switch")

    def test_without_the_switch_the_same_candidate_is_refused(self):
        self.assertEqual(compatibility.release_errors(self.root), GAPS)
        self.assertEqual(self.preflight(), GAPS)

    def test_without_the_switch_the_same_released_version_is_refused(self):
        self.release()
        self.assertEqual(self.preflight(), GAPS)


class SwitchTests(unittest.TestCase):
    def test_a_malformed_switch_is_refused_rather_than_read_as_set_or_absent(self):
        self.assertIsNone(compatibility.round_suspension({}))
        self.assertEqual(compatibility.round_suspension({"native_round_suspension": SWITCH}), SWITCH)
        cases = [None, True, {}, dict(SWITCH, extra=1)]
        cases += [{key: value for key, value in SWITCH.items() if key != name} for name in SWITCH]
        cases += [dict(SWITCH, **{name: value}) for name, value in (
            ("schema_version", True), ("schema_version", 2), ("issue", "1439"), ("issue", True),
            ("issue", 0), ("since", "soon"), ("since", "2026-13-01"), ("since", None),
            ("last_qualified_release", "v1.2.3"), ("reason", " "))]
        for value in cases:
            with self.subTest(value=value), self.assertRaises(ValueError):
                compatibility.round_suspension({"native_round_suspension": value})

    def test_the_shipped_switch_names_the_decision(self):
        declared = compatibility.round_suspension(compatibility.catalog(REPO))
        if declared is None:
            return  # the requirement is back in force
        self.assertEqual((declared["since"], declared["issue"], declared["last_qualified_release"]),
                         ("2026-12-31", 1439, "0.15.0"))
        for name in ("README.md", "docs/compatibility.md", "docs/compatibility-policy.md",
                     "docs/releasing.md", "docs/qualification-runbook.md"):
            prose = " ".join((REPO / name).read_text().split())
            with self.subTest(page=name):
                self.assertEqual(prose.count("Since 2026-12-31 the native qualification round is "
                                             "suspended as a release requirement"), 1)
                self.assertIn("tested but not natively qualified", prose)


if __name__ == "__main__":
    unittest.main()
