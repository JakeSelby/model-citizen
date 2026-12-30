# SPDX-License-Identifier: MIT
# test-lane: serial (headless Chrome)
"""The Evals page end to end in headless Chrome: its tabs, the free local suites, the run history
and a run's page, Compare, the paid launch forms up to every refusal that stops a paid run before
it starts, Trends, and Before and after, each with data and with none.

Nothing here starts a paid run or reaches a model: the paid forms are driven only as far as a
refusal, finished replays are seeded into the fixture home's run store as
``test_e2e_studio_flows.seed_finished_replays`` seeds them, and the presence refusal is proved
against a Studio served without the presence launcher, so the check answers no. Every test ends
with the flows' seals: no request left the loopback origin and no model client ran. The fixture is
``studio_e2e_support``'s; the module runs only with ``STUDIO_E2E=1``.
"""
from __future__ import annotations

import datetime
import json
import os
import secrets
import subprocess
import sys
import time
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional
from unittest import mock

import studio_e2e_support as support
from harness_core.studio import replay, run_store, runs, state_root

# Controls found inside one panel, by the panel's level-two heading: the page repeats labels such
# as Model, Target kind and Suite across its panels.
PANEL_HELPERS = """
globalThis.__panel = (heading) => {
  const title = [...document.querySelectorAll('h2')].find(h => h.textContent.trim() === heading);
  return title ? title.closest('.mantine-Stack-root') : null;
};
globalThis.__in = (heading, text) => {
  const root = __panel(heading);
  if (!root) throw new Error('missing panel ' + heading);
  const labels = [...root.querySelectorAll('label')];
  const label = labels.find(l => l.textContent.trim() === text)
    || labels.find(l => l.textContent.trim().startsWith(text));
  const input = label && document.getElementById(label.htmlFor);
  if (!input) throw new Error('missing control ' + text + ' in ' + heading);
  return input;
};
globalThis.__setIn = (heading, text, value) => {
  const input = __in(heading, text);
  const prototype = input instanceof HTMLTextAreaElement
    ? HTMLTextAreaElement.prototype : HTMLInputElement.prototype;
  Object.getOwnPropertyDescriptor(prototype, 'value').set.call(input, value);
  input.dispatchEvent(new Event('input', { bubbles: true }));
  return true;
};
globalThis.__buttonIn = (heading, text) => {
  const root = __panel(heading);
  return root ? [...root.querySelectorAll('button')].find(b => b.textContent.trim() === text) : undefined;
};
globalThis.__tab = (name) => [...document.querySelectorAll('[role=tab]')]
  .find(t => t.textContent.trim() === name);
globalThis.__historyRows = () => [...document.querySelectorAll('[aria-label="Run history"] tr[data-run-id]')]
  .map(row => row.dataset.runId);
"""

FREE_SUITES = "Free local suites"
HISTORY = "Run history"
COMPARE = "Compare two runs, paired by task."
REPLAY = "Measure two explicit targets."
TIERS = "Run an engine, read its own result."
NATIVE = "Check the native cases this change touches."
FIXTURE_TEST = "test_e2e_fixture_failing"
FIXTURE_CASE = FIXTURE_TEST + ".FixtureFailure.test_reports_a_failure"
UNKNOWN_RUN = "00000000-0000-4000-8000-00000000e2e0"
POWER_PILOT = "benchmarks/preregistrations/2026-10-01-power-pilot.md"
DEFINITIVE = "benchmarks/preregistrations/2026-11-30-e2e-definitive.md"
OTHER_DEFINITIVE = "benchmarks/preregistrations/2026-11-30-e2e-second.md"
# The form's words for each refusal, as ``studio/src/experiments/replay/model.ts`` gives them.
REFUSALS = {
    "definitive_budget_unregistered":
        "No committed pre-registration declares the definitive run's budget, so the definitive "
        "launch is refused. Add \"- **Definitive budget:** per_run_usd=AMOUNT, "
        "whole_run_cap_usd=AMOUNT\" under Guardrails in the definitive run's plan in "
        "benchmarks/preregistrations/ and merge it; the Studio assumes no budget.",
    "definitive_budget_ambiguous":
        "More than one committed pre-registration declares a definitive budget, so the definitive "
        "launch is refused. Keep the Definitive budget field in the definitive run's plan alone and "
        "set it to none in the others.",
    "definitive_registration_mismatch":
        "The definitive launch must name the pre-registration that declares the definitive budget. "
        "Choose that plan as this replay's pre-registration.",
    "definitive_budget_incomplete":
        "The definitive run's Definitive budget lacks an amount, so the definitive launch is "
        "refused. Add both per_run_usd and whole_run_cap_usd to that field in its pre-registration "
        "and merge it.",
    "definitive_budget_malformed":
        "The definitive run's Definitive budget is not \"per_run_usd=AMOUNT, "
        "whole_run_cap_usd=AMOUNT\" with positive USD amounts, so the definitive launch is refused. "
        "Correct the field in its pre-registration and merge it.",
    "definitive_budget_unestimated":
        "The spend guard has no estimate for this run, so the definitive launch cannot be held to "
        "the registered whole-run cap and is refused.",
    "definitive_budget_exceeded":
        "The definitive launch exceeds the registered budget in its pre-registration: its per-run "
        "budget, spend cap or estimated spend is above it.",
}


def _now() -> str:
    return datetime.datetime.now(datetime.timezone.utc).isoformat().replace("+00:00", "Z")


def seed_replay(home: Path, checkout: Path, targets, rows_by_revision, **changes) -> str:
    """One finished live replay in ``home``'s run store, as ``seed_finished_replays`` records
    each of its two, with ``changes`` to ``test_studio_compare.request`` (another model, say).
    No model process runs: the native rows are written by the stand-in launcher."""
    import test_studio_compare as compare_fixture
    from studio_target_support import FixtureTargetService
    from test_replay_stats import rows_for
    from test_studio_replay import write_native_result

    supervisor = runs.RunSupervisor(state_root(home), runs.default_catalog_path(checkout),
                                    target_service=FixtureTargetService())
    try:
        selected = compare_fixture.request(targets, **changes)
        launch = replay.launch_payload(selected, "unused", checkout)
        cases = replay.case_identities(selected)
        preview = supervisor.spend_preview(
            "live-replay", launch["parameters"], launch["target_kind"], launch["target_ref"],
            selected.max_budget_usd, selected.spend_cap_usd, "api_credit", case_identities=cases)
        with mock.patch.object(supervisor, "_admit_locked"):
            started = supervisor.start(
                "live-replay", launch["parameters"], launch["target_kind"], launch["target_ref"],
                confirmed=preview["confirmation_token"], max_budget_usd=selected.max_budget_usd,
                spend_cap_usd=selected.spend_cap_usd, pricing_source="api_credit",
                case_identities=cases)
        run_id = started["run_id"]

        def native(command, **_kwargs):
            ref = command[command.index("--tag") + 1]
            write_native_result(command, [
                dict(row, tag=ref, harness_sha=ref, model=selected.model, schema_version=1)
                for row in rows_for(rows_by_revision[ref])])
            return mock.Mock(returncode=0)

        replay.execute(selected, checkout, supervisor._run_path(run_id).parent / "replay", native)
        identity = runs.process_identity(os.getpid()) or secrets.token_hex(24)
        for fields in ({"status": "admitted", "admission_token": secrets.token_hex(16)},
                       {"status": "starting", "runner_pid": os.getpid(),
                        "runner_identity": identity},
                       {"status": "running", "command_pid": os.getpid(),
                        "command_identity": identity, "started_at": _now()},
                       {"status": "succeeded", "completed_at": _now(), "returncode": 0}):
            with supervisor.lock():
                record = supervisor._read(run_id)
                record.update(fields)
                supervisor._write(record)
        return run_id
    finally:
        supervisor.close()


def seed_trend_history(home: Path, checkout: Path) -> None:
    """Benchmark history rows in ``home``'s run index, as ``test_studio_trends`` stores them: two
    series, and one row the engine labelled pre-registered under the committed power pilot."""
    from test_studio_trends import fixture_rows, history_row

    rows = fixture_rows()
    registered = history_row("2026-10-02", "0.15.1", 0.88, 0.87, evidence="pre-registered",
                             pre_registration=POWER_PILOT)
    registered["delegation"]["registered"] = True
    rows.append(registered)
    supervisor = runs.RunSupervisor(state_root(home), runs.default_catalog_path(checkout))
    try:
        for number, row in enumerate(rows, 1):
            supervisor.history.upsert(
                run_store._benchmark_history("benchmarks/history.jsonl", number, row))
    finally:
        supervisor.close()


def write_failing_test(checkout: Path) -> Path:
    """A unit-test module in the fixture checkout whose one test fails, for a suite that fails."""
    path = checkout / "tests" / (FIXTURE_TEST + ".py")
    path.write_text(
        "import unittest\n\n\n"
        "class FixtureFailure(unittest.TestCase):\n"
        "    def test_reports_a_failure(self):\n"
        "        self.assertEqual(1, 2, 'fixture failure for the e2e suite')\n",
        encoding="utf-8")
    return path


class EvalsE2E(support.StudioE2E):
    """The seals after every test, panel-scoped helpers in every page, and the shared waits."""

    def tearDown(self):
        # Both seals run even when the first fails, so neither hides the other.
        failures = []
        seals = ([self.assert_no_network] if hasattr(self, "devtools") else []) \
            + [self.assert_no_model_calls]
        for seal in seals:
            try:
                seal()
            except AssertionError as failure:
                failures.append(str(failure))
        super().tearDown()
        if failures:
            raise AssertionError("\n".join(failures))

    def open(self, route: str = "") -> None:
        self.devtools.call("Page.enable")
        self.devtools.call("Page.addScriptToEvaluateOnNewDocument", {"source": PANEL_HELPERS})
        super().open(route)

    # Driving.
    def tab(self, name: str) -> None:
        self.wait("__tab(%s) != null" % json.dumps(name), "no %s tab" % name, seconds=60)
        self.js("__tab(%s).click()" % json.dumps(name))
        self.wait("__tab(%s).getAttribute('aria-selected') === 'true'" % json.dumps(name),
                  "%s did not become the selected tab" % name)

    def panel_ready(self, heading: str, seconds: float = 90.0) -> None:
        self.wait("__panel(%s) != null" % json.dumps(heading), "%s did not render" % heading,
                  seconds=seconds)

    def set_in(self, heading: str, label: str, value: str) -> None:
        self.js("__setIn(%s, %s, %s)" % (json.dumps(heading), json.dumps(label), json.dumps(value)))
        self.wait("__in(%s, %s).value === %s" % (json.dumps(heading), json.dumps(label),
                                                 json.dumps(value)),
                  "%s did not take %r" % (label, value))

    def choose_in(self, heading: str, label: str, option: str) -> None:
        """Pick ``option`` in the combobox labelled ``label`` inside ``heading``'s panel."""
        control = "__in(%s, %s)" % (json.dumps(heading), json.dumps(label))
        self.js("(input => input.getAttribute('aria-expanded') === 'true' || input.click())(%s)"
                % control)
        listbox = "document.getElementById(%s.getAttribute('aria-controls'))" % control
        self.wait("(%s)?.querySelector('[role=option]') != null" % listbox,
                  "%s listed no options" % label)
        offered = self.js("[...%s.querySelectorAll('[role=option]')]"
                          ".map(item => item.textContent.trim())" % listbox)
        self.assertIn(option, offered)
        self.js("[...%s.querySelectorAll('[role=option]')].find(item => item.textContent.trim()"
                " === %s).click()" % (listbox, json.dumps(option)))

    def click_in(self, heading: str, text: str, seconds: float = 30.0) -> None:
        button = "__buttonIn(%s, %s)" % (json.dumps(heading), json.dumps(text))
        self.wait("(b => b && !b.disabled && b.getAttribute('aria-disabled') !== 'true'"
                  " && !b.dataset.loading)(%s)" % button,
                  "%s never became ready in %s" % (text, heading), seconds)
        self.js(button + ".click()")

    def disabled_in(self, heading: str, text: str) -> bool:
        return self.js("(b => b ? b.disabled : null)(__buttonIn(%s, %s))"
                       % (json.dumps(heading), json.dumps(text)))

    def panel_text(self, heading: str) -> str:
        return self.js("__panel(%s)?.innerText || ''" % json.dumps(heading))

    def history_items(self, **filters) -> List[dict]:
        listed = self.cli_json("runs", "history")
        items = listed.get("items", [])
        return [item for item in items
                if all(item.get(name) == value for name, value in filters.items())]

    def await_run(self, run_id: str, seconds: float = 300.0) -> dict:
        deadline = time.monotonic() + seconds
        latest: Dict[str, Any] = {}
        while time.monotonic() < deadline:
            status, latest = self.api("POST", "/api/runs/detail", {
                "run_id": run_id, "lineage_limit": 5, "lineage_cursor": None})
            if status == 200 and latest.get("status") in runs.TERMINAL:
                return latest
            time.sleep(1)
        self.fail("run %s did not finish: %s" % (run_id, latest))

    def start_free(self, suite_id: str, case: Optional[str] = None) -> str:
        root = str(Path(self.checkout.root).resolve())
        parameters = {"root": root}
        if case is not None:
            parameters["case"] = case
        status, answer = self.api("POST", "/api/runs/start", {
            "suite_id": suite_id, "parameters": parameters, "target_kind": "installed",
            "target_ref": root})
        self.assertEqual(status, 200, answer)
        return answer["run_id"]


# --- the page's tabs, with no data ------------------------------------------------------------
class EvalsPageEmptyFlows(EvalsE2E):
    """A fresh home: no setting change, no benchmark history, no run."""

    def test_each_tab_opens_from_its_click_and_from_its_address(self):
        self.open("#/evals")
        self.wait("__tab('Experiments')?.getAttribute('aria-selected') === 'true'",
                  "Evals did not open on Experiments", seconds=60)
        self.assertEqual(self.js("document.querySelector('main h1').textContent"), "Evals")
        for name, value in (("Before and after", "before-after"),
                            ("Runtime qualification", "qualification"),
                            ("Experiments", "experiments")):
            self.tab(name)
            self.wait("new URLSearchParams(location.hash.split('?')[1]).get('tab') === %s"
                      % json.dumps(value), "the address did not record the %s tab" % name)
        # The address alone opens its tab, as a bookmark does.
        self.open("#/evals?tab=qualification")
        self.wait("__tab('Runtime qualification').getAttribute('aria-selected') === 'true'",
                  "the address did not open Runtime qualification", seconds=60)
        self.wait("document.querySelector('[data-client]') !== null",
                  "runtime qualification listed no client", seconds=60)
        self.assertIn("citizen evals evidence", self.js("document.querySelector('main').innerText"))
        # An unknown tab falls back to Experiments instead of an empty panel.
        self.open("#/evals?tab=nonsense")
        self.wait("__tab('Experiments').getAttribute('aria-selected') === 'true'",
                  "an unknown tab did not fall back to Experiments", seconds=60)

    def test_trends_link_opens_trends_and_says_no_history_is_indexed(self):
        self.open("#/evals")
        link = ("[...document.querySelectorAll('main a')].find(a => a.textContent.trim() ==="
                " 'Trends by version and date')")
        self.wait(link + " != null", "Evals has no Trends link", seconds=60)
        self.js(link + ".click()")
        self.wait("location.hash.startsWith('#/evals/trends')", "the Trends link did not navigate")
        self.wait("__has('No benchmark history is indexed')",
                  "Trends did not say no benchmark history is indexed", seconds=90)
        self.assertIn("citizen runs reindex", self.js("document.querySelector('main').innerText"))
        self.assertEqual(self.js("document.querySelectorAll('svg.trend-chart').length"), 0)
        status, answer = self.api("POST", "/api/reports/trends", {})
        self.assertEqual((status, answer["lines"]), (200, []))
        # Refresh reads the run index again.
        asked = len([url for url in self.devtools.requested_urls() if "/api/reports/trends" in url])
        self.click("Refresh", seconds=60)
        self.wait("!document.querySelector('main button[data-loading]')", "Refresh did not finish",
                  seconds=90)
        self.wait("__has('No benchmark history is indexed')", "Refresh lost the empty state",
                  seconds=60)
        again = len([url for url in self.devtools.requested_urls() if "/api/reports/trends" in url])
        self.assertGreater(again, asked, "Refresh did not read the trends again")

    def test_before_and_after_with_no_setting_change_says_so(self):
        self.open("#/evals?tab=before-after")
        observational = "document.querySelector('section[aria-label=\"Before and after each setting change\"]')"
        self.wait(observational + " !== null", "the before and after did not render", seconds=60)
        self.wait("__has('No setting changed in the last 30 days, so there is no before and after yet.')",
                  "the empty before and after did not say so", seconds=60)
        self.assertEqual(self.js("document.querySelectorAll('[data-boundary]').length"), 0)
        status, answer = self.api("GET", "/api/evals/before-after?days=30")
        self.assertEqual((status, answer["boundaries"]), (200, []))
        # The auto-trim reading says why it has nothing, in the route's own words.
        status, trim = self.api("GET", "/api/evals/auto-trim?days=30")
        self.assertEqual(status, 200, trim)
        self.assertNotEqual(trim["state"], "ready", trim)
        self.wait("document.querySelector('section[aria-label=\"Auto-trim reading\"]') !== null",
                  "the auto-trim reading did not render", seconds=60)
        self.wait("document.querySelector('section[aria-label=\"Auto-trim reading\"]')"
                  ".innerText.includes(%s)" % json.dumps(trim["reason"]),
                  "the auto-trim reading did not give its reason", seconds=60)
        self.assertIn("citizen evals before-after --days 30",
                      self.js("document.querySelector('main').innerText"))

    def test_a_deep_link_with_no_matching_change_shows_its_scope_and_clears_it(self):
        self.open("#/evals?surface=stances&item=no-such-item")
        self.wait("__tab('Before and after').getAttribute('aria-selected') === 'true'",
                  "a deep link did not open Before and after", seconds=60)
        self.wait("__has('Showing stances · no-such-item.')", "the deep link's scope was not shown",
                  seconds=60)
        self.assertTrue(self.js("__has('so there is no before and after yet.')"))
        link = ("[...document.querySelectorAll('main a')].find(a => a.textContent.trim() ==="
                " 'Show every change')")
        self.js(link + ".click()")
        self.wait("location.hash === '#/evals?tab=before-after'",
                  "Show every change did not clear the scope")
        self.wait("!__has('Showing stances')", "the scope line stayed after it was cleared")

    def test_pre_registrations_with_no_result_say_so(self):
        self.open("#/evals")
        self.wait("document.querySelectorAll('[data-preregistration]').length > 0",
                  "the pre-registrations did not render", seconds=60)
        status, answer = self.api("GET", "/api/evals/preregistrations")
        self.assertEqual(status, 200, answer)
        shown = self.js("[...document.querySelectorAll('[data-preregistration]')].map(row =>"
                        " ({ file: row.dataset.preregistration,"
                        " result: row.querySelector('[data-results]').textContent }))")
        self.assertEqual(sorted(item["file"] for item in shown),
                         sorted(item["file"] for item in answer["items"]))
        self.assertEqual({item["result"] for item in shown}, {"No result yet"})
        self.assertIn("citizen evals preregistrations",
                      self.js("document.querySelector('main').innerText"))


# --- with data: trend history, a setting change and an auto-trim reading ----------------------
class EvalsPageDataFlows(EvalsE2E):
    def prepare_home(self):
        from test_e2e_studio_screenshots import seed_home

        seed_home(self.home)
        seed_trend_history(self.home, self.checkout.root)

    def test_trends_draw_each_series_and_the_measure_picker_redraws_them(self):
        status, answer = self.api("POST", "/api/reports/trends", {})
        self.assertEqual(status, 200, answer)
        series = sorted(line["id"] for line in answer["lines"])
        self.assertGreaterEqual(len(series), 2, answer["sections"])
        self.open("#/evals/trends")
        self.wait("document.querySelectorAll('svg.trend-chart').length > 0 || "
                  "document.querySelectorAll('[aria-label$=\" chart, series %s\"]').length > 0"
                  % series[0], "Trends drew no chart", seconds=90)
        self.assertFalse(self.js("__has('No benchmark history is indexed')"))
        titles = self.js("[...document.querySelectorAll('main h2')].map(h => h.textContent)")
        for line in answer["lines"]:
            self.assertTrue(any(title.startswith("Series " + line["series"]) for title in titles),
                            (line["series"], titles))
        # Each series says in words whether it holds an exploratory point.
        headed = self.js("[...document.querySelectorAll('main h2')].filter(h =>"
                         " h.textContent.startsWith('Series ')).map(h => h.parentElement.textContent)")
        for line in answer["lines"]:
            self.assertTrue(any(text.startswith("Series " + line["series"]) and line["evidence"] in text
                                for text in headed), (line, headed))
        # A measure every exploratory point records: picking it draws them hollow.
        exploratory = [point for line in answer["lines"] for point in line["points"]
                       if point["evidence"]["label"] == "exploratory"]
        self.assertTrue(exploratory, answer["lines"])
        chosen = next(item for item in answer["measures"] if item["id"] != "ratio_sm2" and all(
            (point["measures"].get(item["id"]) or {}).get("value") is not None
            for point in exploratory))
        self.js("(select => { select.value = %s; select.dispatchEvent(new Event('change',"
                " { bubbles: true })); })(document.querySelector('select[aria-label=Measure]'))"
                % json.dumps(chosen["id"]))
        self.wait("[...document.querySelectorAll('[role=region]')].some(region =>"
                  " (region.getAttribute('aria-label') || '').startsWith(%s))"
                  % json.dumps(chosen["label"] + " chart, series "),
                  "the measure picker did not redraw the charts", seconds=30)
        fills = self.js("[...document.querySelectorAll('svg [data-evidence]')].map(g =>"
                        " [g.dataset.evidence, g.querySelector('circle').getAttribute('fill')])")
        self.assertIn(["exploratory", "none"], fills)
        self.assertNotIn(["pre-registered", "none"], fills)
        self.assertIn(chosen["note"], self.js("document.querySelector('main').innerText"))

    def test_a_pre_registered_result_appears_beside_its_plan(self):
        self.open("#/evals")
        row = "document.querySelector('[data-preregistration=\"2026-10-01-power-pilot.md\"]')"
        self.wait(row + " !== null", "the power pilot was not listed", seconds=60)
        self.wait("%s.querySelector('[data-results]').textContent === '1 run, latest 2026-10-02'"
                  % row, "the pre-registered result was not shown beside its plan", seconds=90)
        others = self.js("[...document.querySelectorAll('[data-preregistration]')]"
                         ".filter(r => r.dataset.preregistration !== '2026-10-01-power-pilot.md')"
                         ".map(r => r.querySelector('[data-results]').textContent)")
        self.assertEqual(set(others), {"No result yet"})

    def test_before_and_after_reads_the_seeded_setting_change(self):
        self.open("#/evals?tab=before-after")
        self.wait("document.querySelector('[data-boundary^=\"stances:voice:\"]') !== null",
                  "the stance change showed no before and after", seconds=90)
        shown = self.js("document.querySelector('section[aria-label=\"Before and after each setting"
                        " change\"]').innerText")
        self.assertIn("Observational · exploratory", shown)
        self.assertIn("answer-card → concise", shown)
        self.assertNotIn("no before and after yet", shown)

    def auto_trim_ready(self, seconds: float = 240.0) -> dict:
        """The route's auto-trim reading once the transcript index has read every transcript."""
        deadline = time.monotonic() + seconds
        answer: Dict[str, Any] = {}
        while time.monotonic() < deadline:
            status, answer = self.api("GET", "/api/evals/auto-trim?days=30")
            if status == 200 and answer["state"] == "ready" and not answer["indexing"]:
                return answer
            time.sleep(2)
        self.fail("the transcript index never finished: %s" % answer)

    def test_auto_trim_reads_the_compacted_session(self):
        answer = self.auto_trim_ready()
        self.assertGreaterEqual(answer["sessions_with_reset"], 1, answer)
        self.open("#/evals?tab=before-after")
        trim = "document.querySelector('section[aria-label=\"Auto-trim reading\"]')"
        self.wait("%s?.querySelector('table') != null" % trim,
                  "the auto-trim reading showed no table for the compacted session", seconds=60,
                  section="Auto-trim reading")
        text = self.js(trim + ".innerText")
        self.assertIn("Median context per call", text)
        self.assertIn("%d session%s reset; %d did not and are left out." % (
            answer["sessions_with_reset"], "" if answer["sessions_with_reset"] == 1 else "s",
            answer["sessions_without_reset"]), text)
        self.assertNotIn("Still indexing", text)

    def test_an_indexing_auto_trim_reading_updates_once_the_index_finishes(self):
        """Opened while the transcript index is still reading, the reading must not stay frozen on
        its indexing state once the index finishes."""
        self.open("#/evals?tab=before-after")
        trim = "document.querySelector('section[aria-label=\"Auto-trim reading\"]')"
        self.wait(trim + " != null", "the auto-trim reading did not render", seconds=60)
        self.auto_trim_ready()
        self.wait("%s.querySelector('table') != null && !%s.innerText.includes('Still indexing')"
                  % (trim, trim), "the auto-trim reading stayed on its indexing state after the "
                  "index finished", seconds=90, section="Auto-trim reading")


# --- free local suites -------------------------------------------------------------------------
class FreeSuiteFlows(EvalsE2E):
    def prepare_home(self):
        if self._testMethodName in ("test_a_suite_that_fails_shows_its_failing_case",
                                    "test_a_run_page_shows_command_cases_evidence_and_reruns"):
            path = write_failing_test(self.checkout.root)
            self.addCleanup(lambda: path.exists() and path.unlink())

    def launcher(self) -> None:
        self.open("#/evals")
        self.wait("document.querySelector('.experiment-launch') !== null",
                  "the free-suite launcher did not load", seconds=90)

    def pick_scope(self, search: str, option: str) -> None:
        """Search the unit-test scope picker for ``search`` and pick ``option``, as a person types."""
        control = "__labelled('Test scope')"
        self.js("(input => input.getAttribute('aria-expanded') === 'true' || input.click())(%s)"
                % control)
        # Typed as keystrokes into the focused field, replacing what it shows.
        self.js("(input => { input.focus(); input.select(); })(%s)" % control)
        self.devtools.call("Input.insertText", {"text": search})
        listbox = "document.getElementById(%s.getAttribute('aria-controls'))" % control
        item = ("[...((%s)?.querySelectorAll('[role=option]') || [])].find(o =>"
                " o.textContent.trim() === %s)" % (listbox, json.dumps(option)))
        self.wait(item + " != null", "the scope picker did not offer %s" % option, seconds=60)
        self.js(item + ".click()")
        self.wait("__labelled('Test scope').value === %s" % json.dumps(option),
                  "the scope picker did not take %s" % option)

    def command(self) -> str:
        return self.js("document.querySelector('[aria-label=\"Exact command\"]').textContent")

    def test_choosing_a_suite_and_a_scope_rewrites_the_exact_command(self):
        self.launcher()
        status, catalog = self.api("GET", "/api/runs/catalog")
        self.assertEqual(status, 200, catalog)
        labels = {suite["label"]: suite for suite in catalog["suites"]}
        self.assertEqual(sorted(self.options("Suite")), sorted(labels))
        lint = labels["Harness lint"]
        self.choose_in(FREE_SUITES, "Suite", "Harness lint")
        self.wait("__button('Run Harness lint') != null", "the run button did not follow the suite")
        self.assertIn("lint", self.command())
        self.assertFalse(self.js("[...__panel(%s).querySelectorAll('label')]"
                                 ".some(l => l.textContent.startsWith('Test scope'))"
                                 % json.dumps(FREE_SUITES)),
                         "a suite other than unit tests offered a test scope")
        self.assertIn("about %ss" % lint["expected_duration_seconds"], self.panel_text(FREE_SUITES))
        # Unit tests: the scope narrows the command to one discovered test.
        self.choose_in(FREE_SUITES, "Suite", "Unit tests")
        self.wait("__labelled('Test scope').value.startsWith('All tests')",
                  "a new suite did not reset the scope to every test")
        self.assertIn("case=all", self.command())
        case = catalog["unit_tests"]["cases"][-1]
        label = "%s / %s / %s" % (case["module"], case["class_name"], case["test_name"])
        self.pick_scope(case["test_name"], label)
        self.wait("document.querySelector('[aria-label=\"Exact command\"]').textContent.includes(%s)"
                  % json.dumps("case=" + case["id"]),
                  "the exact command did not name the chosen test")
        self.assertEqual(self.history_items(), [], "choosing a suite started a run")

    def test_a_suite_that_fails_shows_its_failing_case(self):
        self.launcher()
        self.choose_in(FREE_SUITES, "Suite", "Unit tests")
        self.pick_scope("test_reports_a_failure",
                        "%s / FixtureFailure / test_reports_a_failure" % FIXTURE_TEST)
        self.click("Run Unit tests")
        console = "document.querySelector('.run-console')"
        self.wait(console + " != null", "the run detail did not open", seconds=60)
        status = console + ".querySelector('h2').closest('.mantine-Group-root').textContent"
        self.wait("/failed/.test(%s)" % status, "the console did not show the run failed",
                  seconds=180)
        self.wait("%s.innerText.includes('fixture failure for the e2e suite')" % console,
                  "the failing case's detail was not shown", seconds=60)
        self.assertIn(FIXTURE_CASE, self.js(console + ".innerText"))
        self.assertIn("1 of 1 completed", self.js(console + ".innerText"))
        recorded = self.history_items(suite_id="unit-tests")
        self.assertEqual([item["status"] for item in recorded], ["failed"])
        # Once it has ended, neither Cancel nor Pause is offered, and Run is again.
        self.assertIsNone(self.js("__button('Cancel')?.textContent ?? null"))
        self.assertIsNone(self.js("__button('Pause updates')?.textContent ?? null"))
        self.wait("__buttonReady('Run Unit tests')", "Run was not offered again after the failure")

    def test_a_second_run_cannot_start_while_one_is_live(self):
        self.launcher()
        self.choose_in(FREE_SUITES, "Suite", "Unit tests")
        self.click("Run Unit tests")
        console = "document.querySelector('.run-console')"
        status = console + "?.querySelector('h2')?.closest('.mantine-Group-root')?.textContent || ''"
        self.wait("/running|starting|admitted|queued/.test(%s)" % status,
                  "the first run did not start", seconds=120)
        self.assertTrue(self.js("__button('Run Unit tests').disabled"),
                        "Run stayed enabled while a run was live")
        # Switching suite does not reopen the launch while the run is live.
        self.choose_in(FREE_SUITES, "Suite", "Harness lint")
        self.wait("__button('Run Harness lint') != null", "the run button did not follow the suite")
        self.assertTrue(self.js("__button('Run Harness lint').disabled"),
                        "another suite could be started while a run was live")
        self.assertEqual(len(self.history_items()), 1, "a second run was recorded")
        self.click("Cancel")
        self.wait("/cancelled/.test(%s)" % status, "the run was not cancelled", seconds=120)
        self.wait("__buttonReady('Run Harness lint')", "Run did not come back once the run stopped",
                  seconds=60)

    def test_an_unknown_scope_or_suite_is_refused_and_starts_nothing(self):
        self.launcher()
        root = str(Path(self.checkout.root).resolve())
        for body in (
                {"suite_id": "unit-tests", "parameters": {"root": root, "case": "no_such_test_module"},
                 "target_kind": "installed", "target_ref": root},
                {"suite_id": "live-replay", "parameters": {"root": root},
                 "target_kind": "installed", "target_ref": root},
                {"suite_id": "lint", "parameters": {"root": "/elsewhere"},
                 "target_kind": "installed", "target_ref": root}):
            status, answer = self.api("POST", "/api/runs/start", body)
            self.assertEqual((status, answer), (400, {"error": "invalid_run"}), body)
        # The scope picker offers only what discovery returned; a typed unknown scope has no option.
        self.choose_in(FREE_SUITES, "Suite", "Unit tests")
        # Opened and populated first, so its empty state below is a filtered one, not an unmounted one.
        control = "__labelled('Test scope')"
        listbox = "document.getElementById(%s.getAttribute('aria-controls'))" % control
        self.js("(input => input.getAttribute('aria-expanded') === 'true' || input.click())(%s)"
                % control)
        self.wait("(%s)?.querySelector('[role=option]') != null" % listbox,
                  "the scope picker opened with no options", seconds=60)
        self.js("(input => { input.focus(); input.select(); })(%s)" % control)
        self.devtools.call("Input.insertText", {"text": "no_such_test_module"})
        visible_options = ("[...document.querySelectorAll('[role=option]')]"
                           ".filter(o => o.getClientRects().length > 0)")
        self.wait("%s.value === 'no_such_test_module' && %s.length === 0"
                  % (control, visible_options),
                  "the scope picker offered an option for an unknown scope")
        self.assertEqual(self.history_items(), [], "a refused start recorded a run")

    def test_a_run_page_shows_command_cases_evidence_and_reruns(self):
        run_id = self.start_free("unit-tests", FIXTURE_CASE)
        detail = self.await_run(run_id)
        self.assertEqual(detail["status"], "failed", detail)
        self.open("#/evals")
        link = ("[...document.querySelectorAll('[aria-label=\"Run history\"] a')]"
                ".find(a => a.getAttribute('href') === %s)" % json.dumps("#/evals/runs/" + run_id))
        self.wait(link + " != null", "the run history did not list the run", seconds=90)
        self.js(link + ".click()")
        self.wait("location.hash === %s" % json.dumps("#/evals/runs/" + run_id),
                  "the history link did not open the run")
        self.wait("document.querySelector('main h1')?.textContent === 'Run detail'"
                  " && __has('Cases')", "the run page did not load", seconds=60)
        command = self.js("document.querySelector('[aria-label=\"Exact command\"]').textContent")
        self.assertEqual(command, detail["exact_command"])
        self.assertIn(FIXTURE_CASE, command)
        cases = self.js("[...document.querySelector('[aria-label=Cases]').querySelectorAll('tbody tr')]"
                        ".map(row => row.innerText)")
        self.assertEqual(len(cases), 1, cases)
        self.assertIn(FIXTURE_CASE, cases[0])
        self.assertIn("failed", cases[0])
        # A case opens its history across runs.
        self.click(FIXTURE_CASE)
        self.wait("__has('Case history: %s')" % FIXTURE_CASE, "the case history did not open",
                  seconds=60)
        # Each evidence button shows its artifact.
        artifacts = [item for item in detail["artifacts"]
                     if item.get("available") is not False and item.get("kind") != "html-report"]
        self.assertTrue(artifacts, detail["artifacts"])
        for artifact in artifacts:
            self.click(artifact["label"])
            status, evidence = self.api("POST", "/api/runs/evidence",
                                        {"run_id": run_id, "artifact": artifact["id"]})
            self.assertEqual(status, 200, evidence)
            shown = "document.querySelector('[aria-label=\"Case evidence\"]')?.textContent || ''"
            try:
                self.wait("(%s).trim() === %s" % (shown, json.dumps(evidence["content"].strip())),
                          "the %s evidence was not shown as recorded" % artifact["label"],
                          seconds=60)
            except AssertionError:
                self.fail("the %s evidence was not shown as recorded: shown %r, recorded %r"
                          % (artifact["label"], self.js(shown)[:400], evidence["content"][:400]))
        # Rerun starts the same command again and opens the new run's page.
        self.assertTrue(detail["rerun"]["available"], detail["rerun"])
        self.click("Rerun")
        self.wait("location.hash.startsWith('#/evals/runs/') && location.hash !== %s"
                  % json.dumps("#/evals/runs/" + run_id), "Rerun did not open the new run",
                  seconds=60)
        rerun = self.js("location.hash").rsplit("/", 1)[1]
        self.wait("__has('Rerun of')", "the new run did not name the run it reran", seconds=60)
        finished = self.await_run(rerun)
        self.assertEqual(finished["rerun_of"], run_id)
        self.assertEqual(finished["exact_command"], detail["exact_command"])
        back = ("[...document.querySelectorAll('main a')].find(a => a.textContent.trim() ==="
                " 'Back to Evals')")
        self.js(back + ".click()")
        self.wait("location.hash === '#/evals'", "Back to Evals did not return to Evals")

    def test_an_unknown_run_id_says_the_run_is_unavailable(self):
        self.open("#/evals/runs/" + UNKNOWN_RUN)
        self.wait("__has('Run unavailable')", "an unknown run showed no refusal", seconds=60)
        status, answer = self.api("POST", "/api/runs/detail", {
            "run_id": UNKNOWN_RUN, "lineage_limit": 50, "lineage_cursor": None})
        self.assertEqual((status, answer), (404, {"error": "run_not_found"}))
        page = self.js("document.querySelector('main').innerText")
        self.assertIn("No run with this ID is in the run history.", page)
        self.assertNotIn("run_not_found", page)
        self.assertFalse(self.js("__has('Cases')"), "an unknown run showed a cases table")
        self.assertIsNone(self.js("__button('Rerun')?.textContent ?? null"))


# --- run history and compare, over seeded finished replays -------------------------------------
class HistoryAndCompareFlows(EvalsE2E):
    def prepare_home(self):
        from test_e2e_studio_flows import seed_finished_replays

        self.run_ids = seed_finished_replays(self.home, self.checkout.root)
        if self._testMethodName == "test_runs_that_cannot_be_paired_name_every_difference":
            import test_studio_compare as compare_fixture

            targets = [compare_fixture.target("branch", "main", compare_fixture.BASE_REV),
                       compare_fixture.target("branch", "faster", compare_fixture.CANDIDATE_REV)]
            rows = {compare_fixture.BASE_REV: compare_fixture.BASE,
                    compare_fixture.CANDIDATE_REV: compare_fixture.CHEAPER}
            self.other_model = seed_replay(self.home, self.checkout.root, targets, rows,
                                           model="claude-other", repetitions=2)

    def history_ready(self) -> None:
        self.open("#/evals")
        self.panel_ready(HISTORY)
        for run in self.run_ids:
            self.wait("__historyRows().includes(%s)" % json.dumps(run),
                      "the run history did not list " + run, seconds=90)

    def compare(self, base: str, base_target: str, candidate: str, candidate_target: str) -> None:
        self.set_in(COMPARE, "Base run id", base)
        self.set_in(COMPARE, "Candidate run id", candidate)
        self.choose_in(COMPARE, "Base target", base_target)
        self.choose_in(COMPARE, "Candidate target", candidate_target)
        self.click_in(COMPARE, "Compare", seconds=30)

    def wait_message(self, text: str, failure: str) -> None:
        self.wait("__panel(%s).querySelector('[aria-live=polite]').textContent === %s"
                  % (json.dumps(COMPARE), json.dumps(text)), failure, seconds=60)

    def refusal_alert(self) -> str:
        return self.js("[...document.querySelectorAll('.mantine-Alert-root')].find(a =>"
                       " a.innerText.startsWith('Not compared'))?.innerText || ''")

    def test_history_filters_narrow_the_list_and_an_empty_result_lists_nothing(self):
        lint = self.start_free("lint")
        self.await_run(lint)
        self.history_ready()
        self.wait("__historyRows().includes(%s)" % json.dumps(lint), "the lint run was not listed",
                  seconds=60)
        self.assertEqual(sorted(self.js("__historyRows()")), sorted(self.run_ids + [lint]))
        # Only a finished live replay offers itself to Compare.
        offers = self.js("Object.fromEntries([...document.querySelectorAll('[aria-label=\"Run history\"]"
                         " tr[data-run-id]')].map(row => [row.dataset.runId,"
                         " row.querySelectorAll('button').length]))")
        self.assertEqual(offers, {self.run_ids[0]: 2, self.run_ids[1]: 2, lint: 0})
        self.set_in(HISTORY, "Suite", "live-replay")
        self.wait("__historyRows().length === 2", "the suite filter did not narrow the list",
                  seconds=60)
        self.assertEqual(sorted(self.js("__historyRows()")), sorted(self.run_ids))
        self.choose_in(HISTORY, "Status", "failed")
        self.wait("__historyRows().length === 0", "a status no run has still listed runs",
                  seconds=60)
        status, page = self.api("POST", "/api/runs/history", {
            "limit": 50, "cursor": None, "suite_id": "live-replay", "target": None,
            "status": "failed", "created_from": None, "created_to": None, "min_cost_usd": None,
            "max_cost_usd": None, "min_duration_ms": None, "max_duration_ms": None})
        self.assertEqual((status, page["items"]), (200, []))
        self.wait("__panel(%s).innerText.includes('No runs match these filters')" % json.dumps(HISTORY),
                  "a filter matching nothing showed no empty-state line", seconds=60)
        self.assertIn("No recorded run has suite live-replay, status failed.",
                      self.panel_text(HISTORY))
        self.assertIsNone(self.js("__buttonIn(%s, 'Load more')?.textContent ?? null"
                                  % json.dumps(HISTORY)))
        # Clearing both brings every run back; a date range before any run lists none.
        self.set_in(HISTORY, "Suite", "")
        # Picking the chosen status again clears it.
        self.choose_in(HISTORY, "Status", "failed")
        self.wait("__historyRows().length === 3", "clearing the filters did not list every run",
                  seconds=60)
        self.set_in(HISTORY, "To", "2000-01-01")
        self.wait("__historyRows().length === 0", "a date range before any run still listed runs",
                  seconds=60)
        self.set_in(HISTORY, "To", "")
        self.set_in(HISTORY, "Target", "no-such-target")
        self.wait("__historyRows().length === 0", "an unknown target still listed runs", seconds=60)
        self.assertEqual(len(self.history_items()), 3, "filtering changed the recorded runs")

    def test_refresh_lists_a_run_recorded_after_the_page_loaded(self):
        self.history_ready()
        self.assertEqual(len(self.js("__historyRows()")), 2)
        recorded = self.start_free("lint")
        self.await_run(recorded)
        self.click_in(HISTORY, "Refresh")
        self.wait("__historyRows().includes(%s)" % json.dumps(recorded),
                  "Refresh did not list the new run", seconds=60)
        self.wait("/succeeded/.test(document.querySelector('[aria-label=\"Run history\"]"
                  " tr[data-run-id=%s]').textContent)" % json.dumps(recorded),
                  "the new run's status was not shown", seconds=60)

    def test_compare_refuses_to_ask_until_both_sides_name_a_run_id(self):
        self.open("#/evals")
        self.panel_ready(COMPARE)
        self.assertIn("Choose two finished replay targets that ran the same tasks, model and trials.",
                      self.js("__panel(%s).querySelector('[aria-live=polite]').textContent"
                              % json.dumps(COMPARE)))
        self.assertTrue(self.disabled_in(COMPARE, "Compare"))
        self.assertEqual(self.js("__buttonIn(%s, 'Compare').title" % json.dumps(COMPARE)),
                         "The base needs a run id. The candidate needs a run id.")
        self.set_in(COMPARE, "Base run id", "not-a-run")
        self.wait("__panel(%s).innerText.includes('The base needs a run id.')" % json.dumps(COMPARE),
                  "a malformed base id was not named under its field")
        self.set_in(COMPARE, "Base run id", self.run_ids[0])
        self.wait("!__panel(%s).innerText.includes('The base needs a run id.')" % json.dumps(COMPARE),
                  "a valid base id still showed its error")
        self.assertTrue(self.disabled_in(COMPARE, "Compare"),
                        "Compare was offered with no candidate")
        self.assertEqual(self.js("__buttonIn(%s, 'Compare').title" % json.dumps(COMPARE)),
                         "The candidate needs a run id.")
        self.assertFalse(self.js("__has('Engine output (')"))

    def test_an_unknown_run_id_is_named_as_unknown(self):
        self.open("#/evals")
        self.panel_ready(COMPARE)
        unknown = str(uuid.uuid4())
        status, answer = self.api("POST", "/api/runs/compare", {
            "base": {"run_id": unknown, "target": 1},
            "candidate": {"run_id": self.run_ids[0], "target": 2}})
        self.assertEqual((status, answer.get("error")), (404, "compare_not_found"), answer)
        self.compare(unknown, "1", self.run_ids[0], "2")
        self.wait_message("One of the runs is not known to this Studio.",
                          "the unknown run was not named")
        self.assertFalse(self.js("__has('Engine output (')"))

    def test_a_free_run_is_refused_as_not_a_replay(self):
        lint = self.start_free("lint")
        self.await_run(lint)
        self.open("#/evals")
        self.panel_ready(COMPARE)
        self.compare(lint, "1", self.run_ids[0], "1")
        self.wait_message("Only live replay runs can be compared.",
                          "a free run was not refused as not a replay")

    def test_the_same_run_and_target_twice_is_not_compared(self):
        first = self.run_ids[0]
        self.open("#/evals")
        self.panel_ready(COMPARE)
        self.compare(first, "1", first, "1")
        self.wait_message("Not compared; the differences are named below.",
                          "the same run twice was compared")
        self.assertIn("both sides are target 1 of the same run", self.refusal_alert())
        self.assertEqual(self.js("document.querySelectorAll('[aria-label=\"Comparison readings\"]').length"),
                         0, "a refused comparison showed readings")

    def test_runs_that_cannot_be_paired_name_every_difference(self):
        status, answer = self.api("POST", "/api/runs/compare", {
            "base": {"run_id": self.run_ids[0], "target": 1},
            "candidate": {"run_id": self.other_model, "target": 2}})
        self.assertEqual(status, 200, answer)
        self.assertFalse(answer["comparable"], answer)
        self.open("#/evals")
        self.panel_ready(COMPARE)
        self.compare(self.run_ids[0], "1", self.other_model, "2")
        self.wait_message("Not compared; the differences are named below.",
                          "unpairable runs were compared")
        refusal = self.refusal_alert()
        for reason in answer["refusals"]:
            self.assertIn(reason, refusal)
        self.assertIn("different models: the base ran claude-test, the candidate claude-other",
                      refusal)

    def test_a_real_comparison_shows_each_reading_and_both_sides(self):
        first = self.run_ids[0]
        status, answer = self.api("POST", "/api/runs/compare", {
            "base": {"run_id": first, "target": 1}, "candidate": {"run_id": first, "target": 2}})
        self.assertEqual(status, 200, answer)
        self.assertTrue(answer["comparable"], answer)
        self.open("#/evals")
        self.panel_ready(COMPARE)
        self.compare(first, "1", first, "2")
        self.wait_message("Compared by the engine.", "the runs were not compared")
        readings = self.js("[...document.querySelectorAll('.compare-verdict')].map(cell =>"
                           " ({ verdict: cell.textContent, line: cell.nextElementSibling.textContent }))")
        measures = answer["result"]["arms"][0]["measures"]
        self.assertEqual(len(readings), sum(len(arm["measures"]) for arm in answer["result"]["arms"]))
        cost = next(item for item in readings if item["line"].startswith(
            (measures["cost_per_passed"].get("label") or "cost_per_passed") + ":"))
        preferred = {} if answer["direction_withheld"] else answer["preferred"]
        reading = measures["cost_per_passed"]["reading"]
        expected = reading if "cost_per_passed" not in preferred else "%s (%s)" % (
            reading, "better" if reading == preferred["cost_per_passed"] else "worse")
        self.assertEqual(cost["verdict"], expected)
        main = self.js("document.querySelector('main').innerText")
        for title in ("Base", "Candidate"):
            self.assertIn(title, main)
        self.assertIn("Engine output (%s)" % answer["engine"], main)


# --- paid launch forms, up to their refusals --------------------------------------------------
class PaidFormRefusals(EvalsE2E):
    """Every check that stops a paid run in the browser or at its preview; nothing is confirmed."""

    def experiments(self) -> None:
        self.open("#/evals")
        self.panel_ready(REPLAY)

    def readiness(self) -> List[str]:
        return self.js("[...(document.querySelector('[aria-label=\"Replay readiness\"]')"
                       "?.querySelectorAll('li') || [])].map(item => item.textContent)")

    def replay_buttons_disabled(self) -> None:
        for text in ("Preview spend", "Preview definitive evaluation", "Confirm and run"):
            self.assertTrue(self.disabled_in(REPLAY, text), "%s was offered" % text)

    def refused_alert(self, heading: str, title: str) -> str:
        return ("[...__panel(%s).querySelectorAll('.mantine-Alert-root')].find(a =>"
                " a.innerText.startsWith(%s))" % (json.dumps(heading), json.dumps(title)))

    def test_the_replay_form_names_every_missing_input_and_offers_no_preview(self):
        self.experiments()
        self.assertEqual(self.readiness(), [], "readiness was shown before any edit")
        self.replay_buttons_disabled()
        self.set_in(REPLAY, "Target 1 reference", "v0.1.0")
        self.wait("document.querySelector('[aria-label=\"Replay readiness\"]') != null",
                  "the readiness list did not appear after an edit")
        self.assertEqual(self.readiness(), [
            "Choose two explicit targets.",
            "Choose one or more unique tasks.",
            "A release replay needs a pre-registration before it can write history.",
        ])
        self.assertIn("Replay is not ready: 3 items need attention.", self.panel_text(REPLAY))
        self.replay_buttons_disabled()
        # The same target twice.
        self.choose_in(REPLAY, "Target 1 kind", "draft")
        self.set_in(REPLAY, "Target 1 reference", "same-draft")
        self.set_in(REPLAY, "Target 2 reference", "same-draft")
        self.wait("__has('Choose two different targets.')", "the same target twice was accepted")
        self.replay_buttons_disabled()
        self.assertFalse(self.js("__has('A release replay needs a pre-registration')"),
                         "a draft pair still asked for a pre-registration")
        self.assertEqual(self.history_items(), [], "an incomplete form started a run")

    def test_a_missing_or_over_cap_budget_stops_the_replay_before_preview(self):
        self.experiments()
        self.choose_in(REPLAY, "Target 1 kind", "draft")
        self.set_in(REPLAY, "Target 1 reference", "first")
        self.set_in(REPLAY, "Target 2 reference", "second")
        self.choose_option("Tasks", self.options("Tasks")[0])
        self.wait("!__has('Choose one or more unique tasks.')", "the task was not chosen")
        self.wait("__buttonIn(%s, 'Preview spend').disabled === false" % json.dumps(REPLAY),
                  "a complete form offered no preview")
        budget = "The per-run budget must be positive and no greater than the spend cap."
        for per_run, cap in (("", "20"), ("0", "20"), ("2", ""), ("30", "20"), ("-1", "20")):
            self.set_in(REPLAY, "Per-run budget (USD)", per_run)
            self.set_in(REPLAY, "Whole replay cap (USD)", cap)
            self.wait("__has(%s)" % json.dumps(budget),
                      "per-run %r against cap %r was accepted" % (per_run, cap))
            self.replay_buttons_disabled()
        self.set_in(REPLAY, "Per-run budget (USD)", "2")
        self.set_in(REPLAY, "Whole replay cap (USD)", "20")
        self.wait("!__has(%s)" % json.dumps(budget), "a budget within the cap was still refused")
        self.assertEqual(self.history_items(), [], "a budget refusal started a run")

    def test_the_micro_tier_asks_for_target_and_caps_and_refuses_a_cap_below_the_run(self):
        self.experiments()
        self.panel_ready(TIERS)
        self.assertTrue(self.disabled_in(TIERS, "Preview spend"))
        self.set_in(TIERS, "Target reference", "HEAD")
        self.set_in(TIERS, "Per-run cap (USD)", "5")
        self.assertTrue(self.disabled_in(TIERS, "Preview spend"),
                        "Preview spend was offered with no spend cap")
        self.set_in(TIERS, "Spend cap (USD)", "1")
        self.click_in(TIERS, "Preview spend")
        refused = self.refused_alert(TIERS, "Refused")
        self.wait(refused + " != null", "a per-run cap above the spend cap was not refused",
                  seconds=120)
        status, answer = self.api("POST", "/api/evals/preview", {"request": {
            "suite": "micro-tier", "target": {"kind": "installed", "ref": "HEAD"},
            "max_budget_usd": "5", "spend_cap_usd": "1"}})
        self.assertEqual(status, 400, answer)
        self.assertIn("The per-run cap of $5 is over the spend cap of $1 by $4",
                      self.js(refused + ".innerText"))
        self.assertNotIn(answer["error"], self.js(refused + ".innerText"))
        self.assertFalse(self.js("[...__panel(%s).querySelectorAll('button')].some(b =>"
                                 " b.textContent.startsWith('Confirm and spend'))" % json.dumps(TIERS)),
                         "a refused preview offered a confirmation")
        self.assertEqual(self.history_items(), [], "a refused preview started a run")

    def native_options(self, label: str) -> List[str]:
        control = "__in(%s, %s)" % (json.dumps(NATIVE), json.dumps(label))
        self.js("(input => input.getAttribute('aria-expanded') === 'true' || input.click())(%s)"
                % control)
        listbox = "document.getElementById(%s.getAttribute('aria-controls'))" % control
        self.wait("(%s)?.querySelector('[role=option]') != null" % listbox,
                  "%s listed no options" % label)
        offered = self.js("[...%s.querySelectorAll('[role=option]')]"
                          ".map(item => item.textContent.trim())" % listbox)
        self.js("%s.click()" % control)
        return offered

    def test_native_acceptance_refuses_a_client_without_a_cap_and_a_cap_below_the_turn(self):
        status, catalog = self.api("GET", "/api/experiments/native-acceptance/catalog")
        self.assertEqual(status, 200, catalog)
        self.open("#/evals")
        self.panel_ready(NATIVE)
        review = "Review spend and run"
        uncapped = next(item for item in catalog["clients"] if not item["spend_cap_supported"])
        capped = next(item for item in catalog["clients"] if item["spend_cap_supported"]
                      and item["platform"] == uncapped["platform"])
        label = next(text for text in self.native_options("Client")
                     if text.startswith(uncapped["id"] + " "))
        self.choose_in(NATIVE, "Client", label)
        refused = self.refused_alert(NATIVE, "Launch refused")
        self.wait(refused + " != null", "a client without an in-flight cap was offered")
        self.assertIn(uncapped["unavailable_reason"], self.js(refused + ".innerText"))
        self.assertTrue(self.disabled_in(NATIVE, review))
        label = next(text for text in self.native_options("Client")
                     if text.startswith(capped["id"] + " "))
        self.choose_in(NATIVE, "Client", label)
        self.wait(refused + " == null", "the refusal stayed for a client with a cap")
        cases = self.js("[...__panel(%s).querySelectorAll('.mantine-Pill-root')]"
                        ".map(pill => pill.textContent.trim())" % json.dumps(NATIVE))
        self.assertEqual(len(cases), 3, "the native form did not open on three cases")
        self.set_in(NATIVE, "Maximum per turn (USD)", "5")
        self.set_in(NATIVE, "Whole-set cap (USD)", "1")
        self.assertTrue(self.disabled_in(NATIVE, review), "a set cap below the turn cap was offered")
        self.set_in(NATIVE, "Maximum per turn (USD)", "")
        self.assertTrue(self.disabled_in(NATIVE, review), "a missing turn cap was offered")
        self.set_in(NATIVE, "Maximum per turn (USD)", "0")
        self.assertTrue(self.disabled_in(NATIVE, review), "a zero turn cap was offered")
        self.set_in(NATIVE, "Maximum per turn (USD)", "0.5")
        self.set_in(NATIVE, "Whole-set cap (USD)", "1")
        self.wait("__buttonIn(%s, %s).disabled === false" % (json.dumps(NATIVE), json.dumps(review)),
                  "a complete native selection was not offered its spend review")
        self.assertEqual(self.history_items(), [], "the native form started a run")

    def test_rule_detection_asks_for_an_absolute_directory_and_refuses_a_missing_one(self):
        self.experiments()
        self.panel_ready(TIERS)
        self.assertTrue(self.disabled_in(TIERS, "Detect offline"))
        self.set_in(TIERS, "Saved raw directory", "relative/raw")
        self.assertTrue(self.disabled_in(TIERS, "Detect offline"),
                        "a relative directory was offered for detection")
        self.set_in(TIERS, "Saved raw directory", str(self.home / "no-such-raw-directory"))
        self.click_in(TIERS, "Detect offline")
        refused = self.refused_alert(TIERS, "Refused")
        self.wait(refused + " != null", "a missing raw directory was not refused", seconds=60)
        self.assertIn("Rule detection needs the absolute path of a saved raw directory that exists",
                      self.js(refused + ".innerText"))
        self.assertNotIn("invalid_request", self.js(refused + ".innerText"))
        self.assertEqual(self.history_items(), [], "a refused detection started a run")

    def test_rule_detection_over_an_empty_directory_fails_with_the_engines_words(self):
        raw = self.home / "empty-raw"
        raw.mkdir()
        self.experiments()
        self.panel_ready(TIERS)
        self.set_in(TIERS, "Saved raw directory", str(raw))
        self.click_in(TIERS, "Detect offline")
        self.wait("/Run [0-9a-f-]{36}/.test(__panel(%s).innerText)" % json.dumps(TIERS),
                  "the detection run was not shown", seconds=60)
        recorded = self.history_items(suite_id="rule-detection")
        self.assertEqual(len(recorded), 1, recorded)
        finished = self.await_run(recorded[0]["run_id"], seconds=180)
        self.assertEqual(finished["status"], "failed", finished)
        self.wait("/failed/.test(__panel(%s).innerText)" % json.dumps(TIERS),
                  "the tier panel did not show the run failed", seconds=60)
        self.wait("__panel(%s).innerText.includes('Engine result unknown')" % json.dumps(TIERS),
                  "the tier panel did not say the engine gave no result", seconds=60)


# --- the definitive evaluation's registered budget -------------------------------------------
class DefinitiveRefusals(EvalsE2E):
    """Each refusal of the definitive launch, from committed pre-registrations in the fixture
    checkout. Every plan is committed for one test and the checkout returned to its commit after."""

    def setUp(self):
        super().setUp()
        root = str(self.checkout.root)
        head = subprocess.run(["git", "-C", root, "rev-parse", "HEAD"], check=True,
                              capture_output=True, text=True).stdout.strip()
        self.addCleanup(subprocess.run, ["git", "-C", root, "reset", "-q", "--hard", head],
                        check=True, capture_output=True, env=self.env)

    def commit_plans(self, *plans) -> None:
        from test_studio_definitive_launch import definitive_plan

        root = self.checkout.root
        for path, value in plans:
            (root / path).write_text(definitive_plan(value), encoding="utf-8")
            subprocess.run(["git", "-C", str(root), "add", "--", path], check=True,
                           capture_output=True, env=self.env)
        subprocess.run(["git", "-C", str(root), "commit", "-q", "--no-verify", "-m",
                        "test: register the definitive run"], check=True, capture_output=True,
                       env=self.env)

    def definitive_form(self, registration: str = DEFINITIVE, per_run: str = "2",
                        cap: str = "20") -> None:
        first, second = self.create_draft("e2e-def-a-"), self.create_draft("e2e-def-b-")
        self.open("#/evals")
        self.panel_ready(REPLAY)
        self.choose_in(REPLAY, "Target 1 kind", "draft")
        self.set_in(REPLAY, "Target 1 reference", first)
        self.set_in(REPLAY, "Target 2 reference", second)
        self.choose_option("Tasks", self.options("Tasks")[0])
        self.set_in(REPLAY, "Per-run budget (USD)", per_run)
        self.set_in(REPLAY, "Whole replay cap (USD)", cap)
        self.set_in(REPLAY, "Pre-registration", registration)

    def refused(self, code: str) -> None:
        """Preview the definitive evaluation and require ``code``'s words; nothing starts."""
        self.click_in(REPLAY, "Preview definitive evaluation", seconds=60)
        message = "__panel(%s).querySelector('[aria-live=polite]').textContent" % json.dumps(REPLAY)
        self.wait("%s.startsWith(%s)" % (message, json.dumps(REFUSALS[code])),
                  "the definitive preview was not refused with %s" % code, seconds=300)
        shown = self.js(message)
        self.assertTrue(shown.startswith(REFUSALS[code] + " Engine: ") or shown == REFUSALS[code],
                        shown)
        self.assertTrue(self.disabled_in(REPLAY, "Confirm and run"),
                        "a refused definitive preview offered Confirm and run")
        self.assertFalse(self.js("__has('Spend guard')"), "a refused preview showed its spend guard")
        self.assertEqual([item for item in self.history_items() if item["suite_id"] == "live-replay"],
                         [], "a refused definitive preview started a replay")

    def test_no_registered_budget_refuses_the_definitive_launch(self):
        self.definitive_form(registration="")
        self.refused("definitive_budget_unregistered")
        self.assertIn("benchmarks/preregistrations", self.js("document.body.innerText"))

    def test_a_launch_naming_no_pre_registration_is_refused(self):
        self.commit_plans((DEFINITIVE, "per_run_usd=2, whole_run_cap_usd=40"))
        self.definitive_form(registration="")
        self.refused("definitive_registration_mismatch")
        self.assertIn(DEFINITIVE, self.js("document.body.innerText"))

    def test_a_malformed_budget_is_refused(self):
        self.commit_plans((DEFINITIVE, "per_run_usd=two, whole_run_cap_usd=40"))
        self.definitive_form()
        self.refused("definitive_budget_malformed")

    def test_a_budget_missing_an_amount_is_refused(self):
        self.commit_plans((DEFINITIVE, "per_run_usd=2"))
        self.definitive_form()
        self.refused("definitive_budget_incomplete")
        self.assertIn("whole_run_cap_usd=AMOUNT", self.js("document.body.innerText"))

    def test_two_plans_declaring_a_budget_are_refused_as_ambiguous(self):
        self.commit_plans((DEFINITIVE, "per_run_usd=2, whole_run_cap_usd=40"),
                          (OTHER_DEFINITIVE, "per_run_usd=1, whole_run_cap_usd=10"))
        self.definitive_form()
        self.refused("definitive_budget_ambiguous")

    def test_a_spend_cap_over_the_registered_budget_is_refused(self):
        self.commit_plans((DEFINITIVE, "per_run_usd=2, whole_run_cap_usd=40"))
        self.definitive_form(cap="41")
        self.refused("definitive_budget_exceeded")

    def test_a_launch_within_budget_with_no_estimate_is_refused(self):
        self.commit_plans((DEFINITIVE, "per_run_usd=2, whole_run_cap_usd=40"))
        self.definitive_form(cap="40")
        self.refused("definitive_budget_unestimated")


# --- the presence check -----------------------------------------------------------------------
class PresenceRefusal(EvalsE2E):
    """A Studio served without the presence launcher: the person-at-the-Mac check answers no, so a
    confirmed paid start is refused before any process starts."""

    def prepare_home(self):
        self.present = [sys.executable, str(self.checkout.cli)]

    def test_a_confirmed_replay_is_refused_without_the_person_at_the_mac(self):
        first, second = self.create_draft("e2e-pres-a-"), self.create_draft("e2e-pres-b-")
        self.open("#/evals")
        self.panel_ready(REPLAY)
        self.choose_in(REPLAY, "Target 1 kind", "draft")
        self.set_in(REPLAY, "Target 1 reference", first)
        self.set_in(REPLAY, "Target 2 reference", second)
        self.choose_option("Tasks", self.options("Tasks")[0])
        self.click_in(REPLAY, "Preview spend", seconds=60)
        message = "__panel(%s).querySelector('[aria-live=polite]').textContent" % json.dumps(REPLAY)
        self.wait("%s === 'Estimate and caps are ready for confirmation.'" % message,
                  "the plain replay preview did not resolve", seconds=300)
        self.assertIn("Plain replay", self.panel_text(REPLAY))
        self.click_in(REPLAY, "Confirm and run", seconds=30)
        self.wait("%s.startsWith('Nobody confirmed at this Mac')" % message,
                  "the presence refusal was not shown", seconds=120)
        self.assertNotIn("person_confirmation_required", self.js(message))
        self.assertEqual([item for item in self.history_items() if item["suite_id"] == "live-replay"],
                         [], "a refused confirmation started a replay")

    def test_a_confirmed_native_acceptance_launch_is_refused_without_the_person_at_the_mac(self):
        self.open("#/evals")
        self.panel_ready(NATIVE)
        cases = self.js("[...__panel(%s).querySelectorAll('.mantine-Pill-root')]"
                        ".map(pill => pill.textContent.trim())" % json.dumps(NATIVE))
        self.assertEqual(len(cases), 3, "the native form did not open on a ready selection")
        self.set_in(NATIVE, "Maximum per turn (USD)", "0.5")
        self.set_in(NATIVE, "Whole-set cap (USD)", "1")
        self.click_in(NATIVE, "Review spend and run", seconds=60)
        self.wait("document.querySelector('[aria-label=\"Native acceptance spend preview\"]') != null",
                  "the native spend preview did not appear", seconds=300)
        self.click_in(NATIVE, "Confirm and launch", seconds=30)
        refused = ("[...__panel(%s).querySelectorAll('.mantine-Alert-root')].find(a =>"
                   " a.innerText.startsWith('Launch refused'))" % json.dumps(NATIVE))
        self.wait(refused + " != null", "the presence refusal was not shown", seconds=120)
        self.assertIn("Nobody confirmed at this Mac", self.js(refused + ".innerText"))
        self.assertNotIn("person_confirmation_required", self.js(refused + ".innerText"))
        self.assertEqual(self.history_items(), [], "a refused confirmation started a native run")
