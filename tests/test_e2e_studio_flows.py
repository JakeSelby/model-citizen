# SPDX-License-Identifier: MIT
"""The Studio's six main flows, end to end in headless Chrome, against a fixture home (AH-S316).

Each test drives the shipped bundle through the served Studio of a fixture checkout, as a user
would: open the Studio, follow the first-run guide, tune a draft and plan its test, run the free
suites, compare two finished replays, and apply a draft and roll it back; then each rebuilt
Harness page's Efficacy and Settings tabs, and Changes listing a draft (#1320). Every test ends by
proving the tab requested nothing outside the Studio's loopback origin and no model client ran;
:class:`SealTests` proves each seal fails when it is breached. The fixture and its seals are
described in ``studio_e2e_support``; the module runs only with ``STUDIO_E2E=1``, which
``.github/workflows/studio-e2e.yml`` sets.
"""
from __future__ import annotations

import datetime
import json
import os
import secrets
import subprocess
import time
import unittest
from unittest import mock

import studio_e2e_support as support
from harness_core.studio import drafts, periods, replay, runs, state_root

FIRST_RUN_DRAFT = "first-run"
FOREIGN = "http://127.0.0.1:1"
SWITCHED_RULE = "cache-hygiene"


# Each rebuilt Harness page: its title and the CLI command its header shows.
HARNESS_PAGES = {
    "rules": ("Rules", "citizen usage --rules"),
    "stances": ("Stances", "citizen stances"),
    "hooks": ("Hooks", "citizen activity"),
    "roles": ("Roles", "citizen usage --by role"),
    "workflows": ("Workflows", "citizen usage --by role"),
    "sources": ("Sources", "citizen catalog --library"),
}
# The note an Efficacy tab shows when no setting change split any item's period.
ONE_PERIOD = "No setting change was recorded for these items in this window"


def _selected_tab(title: str) -> str:
    """The name of the selected tab in ``title``'s tab list."""
    return ("document.querySelector('[role=tablist][aria-label=%s] [role=tab][aria-selected=true]')"
            "?.querySelector('p')?.textContent" % json.dumps(title + " views"))


def _tablist(title: str) -> str:
    """A Harness page is ready once its Efficacy and Settings tab list is mounted."""
    return "document.querySelector('[role=tablist][aria-label=%s]') !== null" % json.dumps(
        title + " views")


def _now() -> str:
    return datetime.datetime.now(datetime.timezone.utc).isoformat().replace("+00:00", "Z")


def seed_delegated_usage(home) -> None:
    """Usage rows for one builder spawn and one Workflow-tool run, two days old, in ``home``.

    A fresh home has none, and Roles and Workflows list an item only once the usage ledger saw
    it run. The rows are the surface tests' own.
    """
    from test_studio_surface_roles import agent_row
    from test_studio_surface_workflows import workflow_row

    when = datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(days=2)
    rows = [agent_row(when), workflow_row(when, "wf_e2e"), workflow_row(when, "wf_e2e")]
    ledger = periods.state_dir(home) / "usage.jsonl"
    ledger.parent.mkdir(parents=True, exist_ok=True)
    ledger.write_text("".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8")


def seed_finished_replays(home, checkout):
    """Two finished live replays in ``home``'s run store, with native rows and no model process.

    The rows are ``test_studio_compare``'s: the first run's second target is cheaper on every
    task. Admission is held off while each run is recorded, then the record is closed as the
    run worker would close it. Returns the two run ids.
    """
    import test_studio_compare as compare_fixture
    from studio_target_support import FixtureTargetService
    from test_studio_replay import write_native_result
    from test_replay_stats import rows_for

    plans = (
        ([compare_fixture.target("branch", "main", compare_fixture.BASE_REV),
          compare_fixture.target("branch", "faster", compare_fixture.CANDIDATE_REV)],
         {compare_fixture.BASE_REV: compare_fixture.BASE,
          compare_fixture.CANDIDATE_REV: compare_fixture.CHEAPER}),
        ([compare_fixture.target("branch", "noisy", compare_fixture.OTHER_REV),
          compare_fixture.target("branch", "main", compare_fixture.BASE_REV)],
         {compare_fixture.OTHER_REV: compare_fixture.NOISY,
          compare_fixture.BASE_REV: compare_fixture.BASE}),
    )
    supervisor = runs.RunSupervisor(state_root(home), runs.default_catalog_path(checkout),
                                    target_service=FixtureTargetService())
    run_ids = []
    try:
        for targets, rows_by_revision in plans:
            selected = compare_fixture.request(targets)
            launch = replay.launch_payload(selected, "unused", checkout)
            cases = replay.case_identities(selected)
            preview = supervisor.spend_preview(
                "live-replay", launch["parameters"], launch["target_kind"], launch["target_ref"],
                selected.max_budget_usd, selected.spend_cap_usd, "api_credit",
                case_identities=cases)
            with mock.patch.object(supervisor, "_admit_locked"):
                started = supervisor.start(
                    "live-replay", launch["parameters"], launch["target_kind"],
                    launch["target_ref"], confirmed=preview["confirmation_token"],
                    max_budget_usd=selected.max_budget_usd,
                    spend_cap_usd=selected.spend_cap_usd, pricing_source="api_credit",
                    case_identities=cases)
            run_id = started["run_id"]

            def native(command, **_kwargs):
                ref = command[command.index("--tag") + 1]
                write_native_result(command, [
                    dict(row, tag=ref, harness_sha=ref, model=selected.model, schema_version=1)
                    for row in rows_for(rows_by_revision[ref])])
                return mock.Mock(returncode=0)

            replay.execute(selected, checkout, supervisor._run_path(run_id).parent / "replay",
                           native)
            # The lifecycle the run worker writes, each step a legal transition in the sidecar.
            identity = runs.process_identity(os.getpid()) or secrets.token_hex(24)
            stamp = _now()
            for fields in ({"status": "admitted", "admission_token": secrets.token_hex(16)},
                           {"status": "starting", "runner_pid": os.getpid(),
                            "runner_identity": identity},
                           {"status": "running", "command_pid": os.getpid(),
                            "command_identity": identity, "started_at": stamp},
                           {"status": "succeeded", "completed_at": _now(), "returncode": 0}):
                with supervisor.lock():
                    record = supervisor._read(run_id)
                    record.update(fields)
                    supervisor._write(record)
            run_ids.append(run_id)
    finally:
        supervisor.close()
    return run_ids


class StudioEndToEndFlows(support.StudioE2E):
    def tearDown(self):
        if hasattr(self, "devtools"):
            self.assert_no_network()
        self.assert_no_model_calls()
        super().tearDown()

    def prepare_home(self):
        if self._testMethodName in ("test_compare_two_finished_replays_from_the_compare_panel",
                                    "test_pick_two_replays_from_the_run_history_and_compare",
                                    "test_old_bookmarks_land_on_their_new_page"):
            self.run_ids = seed_finished_replays(self.home, self.checkout.root)
        if self._testMethodName in ("test_roles_page_reads_efficacy_and_settings",
                                    "test_workflows_page_reads_efficacy_and_settings"):
            seed_delegated_usage(self.home)

    def test_open_the_studio_and_reach_every_area(self):
        """Flow 1: the launcher's session opens Home, and every page of the nav renders."""
        self.open()
        self.wait("document.querySelector('.home-digest') !== null", "Home did not load",
                  seconds=180)
        # The detached Studio resolves the model clients to the stubs, so the model seal
        # watches the processes the Studio itself starts.
        status, overview = self.api("GET", "/api/overview")
        self.assertEqual(status, 200)
        self.assertIn("0.0.0-fixture", json.dumps(overview))
        self.wait("location.hash === '#/home'", "the Studio did not open on Home")
        areas = (("#/sessions", "Sessions", "document.querySelector('h1') !== null"),
                 ("#/harness/rules", "Rules", "document.querySelector('h1') !== null"),
                 ("#/harness/stances", "Stances", _tablist("Stances")),
                 ("#/harness/hooks", "Hooks", "document.querySelector('h1') !== null"),
                 ("#/harness/sources", "Sources", _tablist("Sources")),
                 ("#/harness/sources/modules", "Sources",
                  "document.querySelectorAll('.library-module').length > 0"),
                 ("#/routines", "Routines",
                  "document.querySelector('table[aria-label=\"Routines\"]') !== null"),
                 ("#/changes", "Changes", "document.querySelector('input') !== null"),
                 ("#/evals", "Evals", "document.querySelector('.experiment-launch') !== null"),
                 ("#/evals/trends", "Evals",
                  "Array.from(document.querySelectorAll('.eyebrow')).some("
                  "(node) => node.textContent === 'Studio / Evals / Trends')"),
                 ("#/baseline", "Baseline", "document.querySelector('.system-summary') !== null"))
        for route, label, ready in areas:
            with self.subTest(area=route):
                self.js("location.hash = %s" % json.dumps(route))
                self.wait("document.querySelector('.nav-link[aria-current=page]')?.textContent === %s"
                          % json.dumps(label), label + " was not the current area")
                self.wait(ready, route + " did not render", seconds=60)
                self.assertEqual(self.js("location.hash"), route)
        # The installed-system summary lives on Baseline, under "What you have now".
        self.assertIn("Installed system", self.js("document.querySelector('main').textContent"))

    def test_old_bookmarks_land_on_their_new_page(self):
        """#1320, #1336: every old top-level path still in bookmarks lands on its page, query
        kept; an old run-detail link opens that run, another old sub-path its old parent's page,
        and an unknown route Home."""
        self.open("#/home")
        # Every entry of OLD_PATHS in studio/src/navigation.ts, each with a query to carry over.
        redirects = (("#/?from=old", "#/home?from=old", "Home"),
                     ("#/setup?from=old", "#/baseline?from=old", "Baseline"),
                     ("#/configure?from=old", "#/changes?from=old", "Changes"),
                     ("#/configure?draft=no-such-draft#drafts", "#/changes?draft=no-such-draft#drafts",
                      "Changes"),
                     ("#/library?path=rules/a.md", "#/harness/sources/modules?path=rules/a.md", "Sources"),
                     ("#/experiments?from=old", "#/evals?from=old", "Evals"),
                     ("#/activity?from=old", "#/harness/hooks?from=old&tab=log", "Hooks"),
                     ("#/reports?from=old", "#/evals?from=old", "Evals"),
                     ("#/reports/rules?from=old", "#/harness/rules?from=old", "Rules"),
                     ("#/reports/usage?from=old", "#/sessions?from=old", "Sessions"),
                     ("#/reports/trends?from=old", "#/evals/trends?from=old", "Evals"),
                     ("#/not-a-route?from=old", "#/home?from=old", "Home"))
        old_paths = {old.split("?")[0] for old, _new, _label in redirects[:-1]}
        navigation = os.path.join(os.path.dirname(os.path.abspath(__file__)), os.pardir,
                                  "studio", "src", "navigation.ts")
        with open(navigation, encoding="utf-8") as handle:
            table = handle.read().split("export const OLD_PATHS")[1].split("};")[0]
        listed = {"#" + line.strip().split('"')[1] for line in table.splitlines()
                  if line.strip().startswith('"/')}
        self.assertEqual(old_paths, listed, "the test covers every old address in OLD_PATHS")
        run = self.run_ids[0]
        # OLD_SUB_PATHS: a run's old detail address opens the same run, query and fragment kept;
        # an old sub-path with no page of its own opens its old parent's page.
        redirects += (("#/experiments/runs/%s?from=old#cases" % run,
                       "#/evals/runs/%s?from=old#cases" % run, "Evals"),
                      ("#/reports/spend?from=old", "#/evals?from=old", "Evals"))
        for old, new, label in redirects:
            with self.subTest(route=old):
                # Start from a page neither route names, so every hop is a real navigation.
                self.js("location.hash = '#/routines'")
                self.wait("location.hash === '#/routines'", "could not leave " + old)
                self.js("location.hash = %s" % json.dumps(old))
                self.wait("location.hash === %s" % json.dumps(new),
                          "%s did not redirect to %s" % (old, new))
                self.wait("document.querySelector('.nav-link[aria-current=page]')?.textContent === %s"
                          % json.dumps(label), "%s did not mark %s current" % (new, label))
                if old.startswith("#/library"):
                    # The old module deep link still opens the module browser on that module.
                    self.wait("document.querySelector('h1')?.textContent === "
                              "'Every module, from source to runtime.'",
                              old + " did not open the module browser")
                    self.wait("document.querySelector('input[aria-label=\"Search modules\"]')?.value"
                              " === 'rules/a.md'", old + " did not focus its module")
                if old.startswith("#/experiments/runs/"):
                    # The run's own page, read from the run store, not a not-found state.
                    self.wait("[...document.querySelectorAll('h1')].some(h => h.textContent === 'Run detail')"
                              " && [...document.querySelectorAll('h2')].some(h => h.textContent === 'Cases')",
                              old + " did not open its run", seconds=60)

    def harness_page_flow(self, surface: str) -> None:
        """#1320: a rebuilt Harness page opens on Efficacy, shows its CLI command in the header,
        and moves to Settings through ``?tab=settings`` and back through its Efficacy tab."""
        title, command = HARNESS_PAGES[surface]
        route = "#/harness/" + surface
        self.open(route)
        self.wait("document.querySelector('.nav-link[aria-current=page]')?.textContent === %s"
                  % json.dumps(title), title + " was not the current area")
        self.wait("document.querySelector('header code')?.textContent === %s" % json.dumps(command),
                  "the header did not show " + command)
        self.wait("%s === 'Efficacy'" % _selected_tab(title), title + " did not open on Efficacy")
        self.wait("document.querySelector('table[aria-label=%s]') !== null || __has(%s)"
                  % (json.dumps(title + ": efficacy by setting period"), json.dumps(ONE_PERIOD)),
                  title + " showed neither its Efficacy table nor the one-period note", seconds=60)

        self.js("location.hash = %s" % json.dumps(route + "?tab=settings"))
        self.wait("%s === 'Settings'" % _selected_tab(title), "?tab=settings did not select Settings")
        self.wait("document.querySelector('table[aria-label=%s]') !== null"
                  % json.dumps(title + ": settings"), title + " Settings table did not render",
                  seconds=60)
        self.assertEqual(self.js("document.querySelector('header code')?.textContent"), command)

        self.js("[...document.querySelectorAll('[role=tab]')]"
                ".find(tab => tab.textContent.startsWith('Efficacy')).click()")
        self.wait("location.hash === %s" % json.dumps(route), "the Efficacy tab kept ?tab=settings")
        self.wait("%s === 'Efficacy'" % _selected_tab(title), "the Efficacy tab was not selected")

    def test_rules_page_reads_efficacy_and_settings(self):
        self.harness_page_flow("rules")

    def test_stances_page_reads_efficacy_and_settings(self):
        self.harness_page_flow("stances")

    def test_hooks_page_reads_efficacy_and_settings(self):
        self.harness_page_flow("hooks")

    def test_roles_page_reads_efficacy_and_settings(self):
        self.harness_page_flow("roles")

    def test_workflows_page_reads_efficacy_and_settings(self):
        self.harness_page_flow("workflows")

    def test_sources_page_reads_efficacy_and_settings(self):
        self.harness_page_flow("sources")

    def test_changes_lists_a_waiting_draft(self):
        """#1320: Changes lists a draft made from the CLI under Waiting for you."""
        draft = self.create_draft("e2e-list-")
        self.open("#/changes")
        self.wait("document.querySelector('header code')?.textContent === 'citizen draft list'",
                  "the header did not show citizen draft list")
        waiting = "document.querySelector('section[aria-labelledby=changes-waiting]')"
        self.wait("[...(%s?.querySelectorAll('h3') ?? [])].some(h => h.textContent === %s)"
                  % (waiting, json.dumps(draft)), "Changes did not list " + draft, seconds=60)
        self.assertTrue(self.js("%s.querySelector('h2').textContent.startsWith('Waiting for you (')"
                                % waiting))

    def test_first_run_guide_goes_from_health_to_an_applied_setup(self):
        """Flow 6 (#997): health, draft, identity, preferences, the free check, then apply."""
        self.discard_after(FIRST_RUN_DRAFT)
        live_before = self.config_path.read_bytes()
        self.open("#/baseline?guide=first-run")
        self.wait("__has('From this install to an applied setup.')", "the guide did not open")
        self.click("Continue")
        self.click("Create the draft")
        self.wait("__has('Draft first-run is ready.')", "the guide did not create its draft")
        self.wait("[...document.querySelectorAll('label')]"
                  ".some(label => label.textContent.trim().startsWith('Name'))",
                  "the identity fields did not load")
        self.js("__setLabelValue('Name', 'Casey Example')")
        self.js("__setLabelValue('Role', 'Runs the demo')")
        self.click("Save and continue")
        self.wait("__has('Each pick previews its operative text')", "preferences did not render")
        self.assertEqual(self.config_path.read_bytes(), live_before, "a draft step changed live")
        self.click("Continue")
        self.click("Run the free check")
        self.wait("__has('The free check passed.')", "the free check did not pass", seconds=180)
        self.click("Continue to review")
        self.review_passes()
        self.js("__setLabelValue('Confirm the draft to apply', %s)" % json.dumps(FIRST_RUN_DRAFT))
        self.click("Apply " + FIRST_RUN_DRAFT)
        status = None
        for _ in range(2):
            self.wait("!__has('Applying %s under the sync lock')" % FIRST_RUN_DRAFT,
                      "apply did not finish", seconds=180)
            status = self.cli_json("draft", "first-run", FIRST_RUN_DRAFT, timeout=60)
            if status["state"] == "complete":
                break
        self.assertEqual(status["state"], "complete", status)
        live = json.loads(self.config_path.read_text(encoding="utf-8"))
        self.assertEqual(live["identity"]["name"], "Casey Example")

    def test_tune_a_draft_then_plan_its_test_without_starting_it(self):
        """Flow 2 and #991/#1211: a checkpointed draft, then a test plan that starts nothing.

        The change is a configuration switch: the plan measures it exploratory, giving both arms
        a configuration snapshot, and planning starts no replay.
        """
        draft = self.create_draft("e2e-tune-")
        live_before = self.config_path.read_bytes()
        self.tune(draft)
        self.assertIn("Nothing applied", self.js("document.body.textContent"))
        self.assertEqual(self.config_path.read_bytes(), live_before)

        self.wait("[...document.querySelectorAll('h2')].some(h => h.textContent === 'Test this draft')",
                  "the draft test panel did not mount")
        self.wait("__has('No tests of this draft yet.')", "the verdicts route did not answer")
        self.choose_option("Tasks", self.options("Tasks")[0])
        self.wait("!__has('Choose at least one task.')", "the task was not chosen")
        self.click("Check power and spend")
        # An edited configuration is measured: both arms carry a snapshot and run exploratory.
        self.wait("[...document.querySelectorAll('pre, code')]"
                  ".some(block => block.textContent.includes('--harness-config'))",
                  "the plan's native commands were not shown", seconds=60)
        commands = self.js("[...document.querySelectorAll('pre, code')].map(block => block.textContent)"
                           ".find(text => text.includes('--harness-config'))")
        lines = commands.strip().splitlines()
        self.assertEqual(len(lines), 2, commands)
        for index, line in enumerate(lines):
            self.assertIn("--harness-config configuration/config-%d.json" % index, line)
            self.assertIn("--exploratory", line)
        self.assertNotIn("which a replay cannot measure", self.js("document.body.textContent"))
        listed = self.cli_json("runs", "history")
        self.assertEqual([item for item in listed.get("items", [])
                          if item.get("suite_id") == "live-replay"], [],
                         "planning a draft test started a replay")

    def tune(self, draft: str) -> None:
        """Load ``draft`` in Changes, switch one rule off and wait for its checkpoint."""
        created = drafts.find(self.checkout.root, draft)[1]["revision"]
        self.open("#/changes")
        self.wait("document.querySelector('input') !== null", "Changes did not render")
        self.js("__setLabelValue('Draft name', %s)" % json.dumps(draft))
        self.click("Load draft")
        self.wait("__has('Selection controls are ready.')", "the selection editor did not load")
        self.js("[...document.querySelectorAll('.selection-switch-group')]"
                ".forEach(group => { group.open = true; })")
        self.assertTrue(self.js("__labelled(%s).checked" % json.dumps(SWITCHED_RULE)))
        self.js("__labelled(%s).click()" % json.dumps(SWITCHED_RULE))
        deadline = time.monotonic() + 60
        while time.monotonic() < deadline:
            if drafts.find(self.checkout.root, draft)[1]["revision"] != created:
                break
            time.sleep(0.1)
        else:
            self.fail("switching %s off was not checkpointed" % SWITCHED_RULE)
        self.wait("__has('Nothing applied')", "the draft did not say nothing was applied")

    def review_passes(self) -> None:
        """Press Review draft and require the review to allow the apply."""
        self.click("Review draft", seconds=60)
        self.wait("__has('Nothing has been applied.')", "the review did not finish", seconds=180)
        panel = self.js("document.querySelector('#draft-apply').innerText")
        self.assertIn("Review complete. Nothing has been applied.", panel, panel[-3000:])


    def test_free_suites_run_to_completion_with_no_model_usage(self):
        """Flow 4 and #988: a free suite from the launcher and an evaluation tier's free run."""
        self.open("#/evals")
        self.wait("document.querySelector('.experiment-launch') !== null",
                  "the free-suite launcher did not load", seconds=60)
        self.assertIn("No model usage", self.js(
            "document.querySelector('.experiment-launch').textContent"))
        lint = next((item for item in self.options("Suite") if "lint" in item.lower()), None)
        self.assertTrue(lint, "the launcher offers no lint suite")
        self.choose_option("Suite", lint)
        self.click("Run " + lint)
        self.wait("__has('Run detail')", "the run detail did not open")
        lint_run = self._await_run("lint")
        self.assertEqual(lint_run["status"], "succeeded", lint_run)
        self.wait("/succeeded/.test([...document.querySelectorAll('h2')].find(heading =>"
                  " heading.textContent === 'lint')?.closest('.mantine-Group-root')"
                  "?.textContent || '')",
                  "the run detail did not show the run succeeded")

        self.click("Run the hook matrix")
        self.wait("[...document.querySelectorAll('h2')].some(h => h.textContent ==="
                  " 'Run an engine, read its own result.') && __has('hook-matrix')",
                  "the hook matrix did not start")
        finished = self._await_run("hook-matrix")
        self.assertEqual(finished["status"], "succeeded", finished)

    def _await_run(self, suite_id: str, seconds: float = 300.0) -> dict:
        deadline = time.monotonic() + seconds
        latest: dict = {}
        while time.monotonic() < deadline:
            listed = self.cli_json("runs", "history")
            matches = [item for item in listed.get("items", []) if item.get("suite_id") == suite_id]
            if matches:
                latest = matches[0]
                if latest.get("status") in runs.TERMINAL:
                    return latest
            time.sleep(1)
        self.fail("%s did not finish: %s" % (suite_id, latest))

    def test_compare_two_finished_replays_from_the_compare_panel(self):
        """Flow 5 (#990): two finished replays, compared from the Compare panel."""
        first, _second = self.run_ids
        self.assertEqual(self.cli_json("runs", "compare", first + ":1", first + ":2")["base"]
                         ["run_id"], first, "the seeded runs are not finished replays")
        probe = {"base": {"run_id": first, "target": 1},
                 "candidate": {"run_id": first, "target": 2}}
        status, answer = self.api("POST", "/api/runs/compare", probe)
        self.assertEqual(status, 200, answer)
        self.assertTrue(answer["comparable"], answer)
        self.assertEqual(answer["result"]["arms"][0]["measures"]["cost_per_passed"]
                         ["reading"], "lower", "the cheaper target did not read lower")
        self.open("#/evals")
        self.wait("__has('Compare two runs, paired by task.')", "the compare panel did not render",
                  seconds=60)
        # One field at a time: each edit re-renders the form from the last one's state.
        for label in ("Base run id", "Candidate run id"):
            self.js("__setLabelValue(%s, %s)" % (json.dumps(label), json.dumps(first)))
            self.wait("__labelled(%s).value === %s" % (json.dumps(label), json.dumps(first)),
                      label + " did not take the run id")
        self.choose_option("Candidate target", "2")
        self.click("Compare")
        self.wait("__has('Compared by the engine.')", "the engine did not compare the runs",
                  seconds=60, section="Compare two runs")
        self.assertIn("paired by task",
                      self.js("document.querySelector('caption')?.textContent || ''"))
        self.assert_verdicts_whole()

    def assert_verdicts_whole(self) -> None:
        """Every compare verdict badge shows its whole word, at the default desktop width."""
        self.viewport(1280, 800, "dark")
        badges = self.js("[...document.querySelectorAll('.compare-verdict .mantine-Badge-root')]"
                         ".map(badge => badge.querySelector('.mantine-Badge-label'))"
                         ".map(label => ({ text: label.textContent, needed: label.scrollWidth,"
                         " shown: label.clientWidth }))")
        self.assertTrue(badges, "the comparison showed no verdict badge")
        clipped = [item for item in badges if item["needed"] > item["shown"]]
        self.assertEqual(clipped, [], "a verdict badge is cut short")

    def test_pick_two_replays_from_the_run_history_and_compare(self):
        """Two finished replays picked from the run history fill Compare, which then compares."""
        first, second = self.run_ids
        probe = {"base": {"run_id": second, "target": 1},
                 "candidate": {"run_id": first, "target": 2}}
        status, answer = self.api("POST", "/api/runs/compare", probe)
        self.assertEqual(status, 200, answer)
        expected = ("Compared by the engine." if answer["comparable"]
                    else "Not compared; the differences are named below.")
        self.open("#/evals")
        heading = ("[...document.querySelectorAll('h2')].find(h => h.textContent ==="
                   " 'Compare two runs, paired by task.')")
        in_view = ("(rect => rect.top >= document.querySelector('.studio-header')"
                   ".getBoundingClientRect().bottom && rect.bottom <= innerHeight)"
                   "(%s.getBoundingClientRect())" % heading)
        for side, run in (("base", second), ("candidate", first)):
            row = ("document.querySelector('[aria-label=\"Run history\"] tr[data-run-id=\"%s\"]')"
                   % run)
            self.wait(row + " != null", "the run history did not list run " + run, seconds=60)
            shown = self.js("(code => ({ text: code.textContent, title: code.title }))"
                            "(%s.querySelector('code'))" % row)
            self.assertTrue(shown["text"].startswith(run[:8]), shown)
            self.assertEqual(shown["title"], run, shown)
            self.js("%s.scrollIntoView({ block: 'center' })" % row)
            self.js("%s.querySelector('button[aria-label^=\"Use as %s\"]').click()" % (row, side))
            label = "Base run id" if side == "base" else "Candidate run id"
            self.wait("__labelled(%s).value === %s" % (json.dumps(label), json.dumps(run)),
                      "%s did not take run %s" % (label, run))
            self.wait("document.activeElement === %s" % heading,
                      "focus did not move to the Compare heading")
            self.wait(in_view, "the Compare heading is not in view after Use as " + side,
                      seconds=10)
        self.click("Compare")
        self.wait("__has(%s)" % json.dumps(expected), "the picked runs were not compared",
                  seconds=60, section="Compare two runs")
        if answer["comparable"]:
            self.assert_verdicts_whole()

    def test_apply_a_draft_then_roll_it_back_from_hooks(self):
        """Flow 3 (#978/#979): review, confirm and apply; then preview and roll back."""
        draft = self.create_draft("e2e-apply-")
        live_before = self.config_path.read_bytes()
        self.tune(draft)
        self.review_passes()
        self.assertEqual(self.config_path.read_bytes(), live_before, "review changed live")
        self.js("__setLabelValue('Confirm the draft to apply', %s)" % json.dumps(draft))
        self.click("Apply " + draft)
        self.wait("!__has('under the sync lock')", "apply did not finish", seconds=180)
        applied = json.loads(self.config_path.read_text(encoding="utf-8"))
        self.assertEqual(applied.get("rules", {}).get(SWITCHED_RULE), "off", applied.get("rules"))

        self.js("location.hash = '#/harness/hooks?tab=log'")
        # Changes offers the same button for the applied draft until the route switches.
        self.wait("%s === 'Safety log'" % _selected_tab("Hooks"), "the Hooks log did not open")
        self.click("Preview rollback", seconds=60)
        self.wait("__has('Preview ready. Nothing has changed.')", "rollback preview failed",
                  seconds=60)
        self.js("__setLabelValue('Confirm the applied draft to roll back', %s)" % json.dumps(draft))
        self.click("Roll back " + draft)
        self.wait("!__has('Rolling back under the sync lock')", "rollback did not finish",
                  seconds=180)
        self.assertEqual(self.config_path.read_bytes(), live_before,
                         "rollback did not restore the live configuration byte for byte")


class SealTests(support.StudioE2E):
    """Each seal fails when it is breached; a seal that always passes would hide a breach."""

    def test_the_network_seal_fails_on_a_request_outside_the_loopback_origin(self):
        self.open()
        self.wait("document.querySelector('.home-digest') !== null", "Home did not load",
                  seconds=180)
        self.assert_no_network()
        # The browser blocks the foreign navigation itself, so nothing leaves this machine, yet
        # the request is still announced, as a real one would be.
        # Port 1 on loopback is outside the Studio's origin yet never leaves this machine.
        self.devtools.call("Page.navigate", {"url": FOREIGN + "/seal-probe"})
        with self.assertRaises(AssertionError) as caught:
            self.assert_no_network()
        self.assertIn(FOREIGN + "/seal-probe", str(caught.exception))

    def test_the_network_seal_counts_websockets(self):
        self.open()
        self.devtools.call("Page.navigate", {"url": "about:blank"})
        self.wait("location.href === 'about:blank'", "the blank page did not load")
        self.js("try { new WebSocket('ws://127.0.0.1:1/seal-probe') } catch (error) {}")
        with self.assertRaises(AssertionError) as caught:
            for _ in range(10):
                self.assert_no_network(settle=0.2)
        self.assertIn("ws://127.0.0.1:1/seal-probe", str(caught.exception))

    def test_the_model_seal_fails_on_a_model_call_and_ignores_the_offline_probes(self):
        for argv in (["claude", "--version"], ["codex", "--version"],
                     ["codex", "app-server", "generate-json-schema", "--out", "/nonexistent"]):
            subprocess.run(argv, env=self.env, capture_output=True, timeout=10)
        self.assert_no_model_calls()
        called = subprocess.run(["claude", "-p", "hello"], env=self.env, capture_output=True,
                                timeout=10)
        self.assertEqual(called.returncode, 97)
        with self.assertRaises(AssertionError) as caught:
            self.assert_no_model_calls()
        self.assertIn("claude -p hello", str(caught.exception))



# Orchestrator: the hook detail page (AH-S372, #1324).
class HookDetailFlow(support.StudioE2E):
    """The Hooks page links a hook to its detail page, which reads one seeded decision."""

    def tearDown(self):
        if hasattr(self, "devtools"):
            self.assert_no_network()
        self.assert_no_model_calls()
        super().tearDown()

    def prepare_home(self):
        from test_studio_surface_hooks import decision

        when = datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(hours=1)
        row = decision(when, "grade-bash", "deny", session_id="e2e-session",
                       input_sha256="ab" * 32, input="rm -rf e2e-secret-input")
        log = periods.state_dir(self.home) / "decisions.jsonl"
        log.parent.mkdir(parents=True, exist_ok=True)
        log.write_text(json.dumps(row) + "\n", encoding="utf-8")

    def test_open_a_hook_from_the_hooks_page(self):
        self.open("#/harness/hooks")
        self.wait("document.querySelector('nav[aria-label=\"Hook details\"] a[data-hook=\"grade-bash\"]')"
                  " !== null", "the Hooks page listed no link to the grade-bash detail", seconds=60)
        self.js("document.querySelector('a[data-hook=\"grade-bash\"]').click()")
        self.wait("location.hash === '#/harness/hooks/grade-bash'", "the link did not open the hook")
        self.wait("document.querySelector('h1')?.textContent === 'Command grader'",
                  "the detail page did not name the hook", seconds=60)
        recent = "document.querySelector('table[aria-label=\"Recent decisions, newest first\"]')"
        self.wait(recent + " !== null", "the recent decisions did not render", seconds=60)
        shown = self.js(recent + ".textContent")
        self.assertIn("e2e-session", shown)
        self.assertIn("abababababab", shown)
        self.assertNotIn("e2e-secret-input", self.js("document.querySelector('main').textContent"))
        status, detail = self.api("GET", "/api/harness/hook?name=grade-bash")
        self.assertEqual((status, sum(day["block"] for day in detail["by_day"])), (200, 1))
        status, _missing = self.api("GET", "/api/harness/hook?name=no-such-hook")
        self.assertEqual(status, 404)



# Phase C — Baseline (AH-S382, #1334).
class BaselineFlow(support.StudioE2E):
    """Baseline shows what the fixture home runs, records a baseline that starts a period, and
    keeps the guided first run one link away; recording changes no live config."""

    def tearDown(self):
        if hasattr(self, "devtools"):
            self.assert_no_network()
        self.assert_no_model_calls()
        super().tearDown()

    def test_record_a_baseline_from_what_you_have(self):
        live_before = self.config_path.read_bytes()
        self.open("#/baseline")
        self.wait("document.querySelector('h1')?.textContent === 'Start from what you have'",
                  "Baseline did not open", seconds=60)
        self.wait("document.querySelector('header code')?.textContent === 'citizen baseline show'",
                  "the header did not show citizen baseline show")
        self.wait("__has('No baseline recorded yet')", "Baseline listed a baseline in a fresh home",
                  seconds=60)
        self.js("__setLabelValue('Label (optional)', 'e2e start')")
        self.click("Record baseline")
        recorded = "document.querySelector('table[aria-label=\"Recorded baselines, newest first\"]')"
        self.wait("(%s)?.textContent.includes('e2e start') === true" % recorded,
                  "the recorded baseline was not listed", seconds=60)
        self.assertEqual(self.config_path.read_bytes(), live_before, "recording changed live config")
        status, document = self.api("GET", "/api/baseline")
        self.assertEqual((status, [b["label"] for b in document["baselines"]]), (200, ["e2e start"]))
        status, answer = self.api("GET", "/api/harness/periods?surface=stances")
        self.assertEqual(status, 200, answer)
        self.assertTrue(any(row.get("baseline") for row in answer["rows"]),
                        "the baseline started no period Evals can compare against")

        self.js("[...document.querySelectorAll('a')]"
                ".find(a => a.textContent === 'Open the guided first run').click()")
        self.wait("location.hash === '#/baseline?guide=first-run'",
                  "the first-run link did not open the guide")
        self.wait("__has('From this install to an applied setup.')", "the guide did not open",
                  seconds=60)
        self.assertEqual(self.config_path.read_bytes(), live_before)
# End Phase C — Baseline.


# Phase C — Routines (#1335)
class RoutinesFlow(support.StudioE2E):
    """Routines lists both routines, runs one from the page into its history, and refuses an
    install from this fixture home before anyone is asked: no launchd agent is ever written."""

    def tearDown(self):
        if hasattr(self, "devtools"):
            self.assert_no_network()
        self.assert_no_model_calls()
        super().tearDown()

    def test_run_a_routine_from_the_page_and_see_it_in_history(self):
        self.open("#/routines")
        table = "document.querySelector('table[aria-label=\"Routines\"]')"
        self.wait(table + " !== null", "the Routines table did not render", seconds=60)
        self.assertEqual(self.js("[...%s.querySelectorAll('tr[data-routine]')].map(r => r.dataset.routine)"
                                 % table), ["hook-liveness", "rule-adherence"])
        self.assertEqual(self.js("[...document.querySelectorAll('tr[data-routine]')]"
                                 ".map(r => r.dataset.installed)"), ["no", "no"])
        self.js("document.querySelector('button[aria-label=\"Run now: Hook liveness\"]').click()")
        history = "document.querySelector('table[aria-label=\"Run history: Hook liveness, newest first\"]')"
        self.wait(history + " !== null", "the run did not reach the history", seconds=60)
        self.assertIn("From the Studio", self.js(history + ".textContent"))
        status, listing = self.api("GET", "/api/routines")
        self.assertEqual(status, 200)
        self.assertEqual([run["trigger"] for run in listing["history"]["hook-liveness"]], ["studio"])
        status, refused = self.api("POST", "/api/routines/install",
                                   {"name": "hook-liveness", "confirm": "hook-liveness"})
        self.assertEqual((status, refused["error"]), (409, "launchd_refused"))
        self.assertFalse((self.home / "Library" / "LaunchAgents").exists())
        shown = self.cli_json("studio", "routine", "list")
        self.assertEqual(shown["history"]["hook-liveness"][0]["run_id"],
                         listing["history"]["hook-liveness"][0]["run_id"])
# End Phase C — Routines.



# Phase C — Evals (#1333)
class EvalsFlow(support.StudioE2E):
    """Evals lists the pre-registrations, keeps the observational before and after on its own
    tab, and reads runtime qualification through the compatibility catalog."""

    def tearDown(self):
        if hasattr(self, "devtools"):
            self.assert_no_network()
        self.assert_no_model_calls()
        super().tearDown()

    def prepare_home(self):
        from test_studio_periods import usage_row

        now = datetime.datetime.now(datetime.timezone.utc)
        rows = [usage_row(now - datetime.timedelta(days=n), voice="answer-card") for n in (20, 15, 12)]
        rows += [usage_row(now - datetime.timedelta(days=n), voice="concise") for n in (10, 5, 1)]
        log = periods.state_dir(self.home) / "usage.jsonl"
        log.parent.mkdir(parents=True, exist_ok=True)
        log.write_text("".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8")

    def test_evals_shows_pre_registrations_before_and_after_and_qualification(self):
        self.open("#/evals")
        self.wait("document.querySelectorAll('[data-preregistration]').length > 0",
                  "the pre-registrations did not render", seconds=60)
        self.wait("document.querySelector('.experiment-launch') !== null",
                  "the experiments launcher is not under Evals", seconds=60)
        self.assertEqual(self.js("document.querySelectorAll('h1').length"), 1)

        self.js("location.hash = '#/evals?surface=stances&item=voice'")
        observational = "document.querySelector('section[data-label=observational]')"
        self.wait(observational + " !== null", "the before and after did not render", seconds=60)
        self.wait("document.querySelector('[data-boundary^=\"stances:voice:\"]') !== null",
                  "the stance change showed no before and after", seconds=60)
        shown = self.js("[...document.querySelectorAll('section[data-label=observational]')]"
                        ".map(s => s.textContent).join(' ')")
        self.assertIn("Observational · exploratory", shown)
        self.assertIn("answer-card → concise", shown)
        self.assertNotIn("evidence", shown.lower())
        self.assertEqual(self.js("document.querySelectorAll('[data-label=pre-registered]').length"),
                         0)
        # At a desktop width the change column keeps its room and never splits a name.
        self.viewport(1280, 800, "dark")
        layout = self.js(
            "(() => { const cell = document.querySelector('[data-boundary^=\"stances:voice:\"]"
            " th[scope=rowgroup]'); const walker = document.createTreeWalker(cell,"
            " NodeFilter.SHOW_TEXT); let node; const lines = {}; while ((node = walker.nextNode()))"
            " { for (const word of node.textContent.split(/\\s+/).filter(Boolean)) {"
            " const start = node.textContent.indexOf(word); const range = document.createRange();"
            " range.setStart(node, start); range.setEnd(node, start + word.length);"
            " lines[word] = new Set([...range.getClientRects()].map(r => Math.round(r.top))).size;"
            " } } return { width: cell.getBoundingClientRect().width, lines,"
            " headings: [...cell.closest('table').querySelectorAll('thead th')]"
            ".map(th => th.textContent) }; })()")
        self.assertGreaterEqual(layout["width"], 255, layout)
        self.assertEqual({word: count for word, count in layout["lines"].items() if count != 1}, {},
                         "a word in the change column broke across lines")
        self.assertEqual(layout["headings"], ["Change", "Metric", "Before", "After", "Difference"])

        self.js("location.hash = '#/evals?tab=qualification'")
        self.wait("document.querySelector('[data-client=\"claude-code-cli-macos\"]') !== null",
                  "runtime qualification did not render", seconds=60)
        status, answer = self.api("GET", "/api/evals/before-after?days=30&surface=stances")
        self.assertEqual((status, answer["label"]), (200, "observational"))
        status, _refused = self.api("GET", "/api/evals/auto-trim?days=0")
        self.assertEqual(status, 400)
# End Phase C — Evals.


# Phase B — Home: from a queue item to its page (AH-S380, #1332).
class HomeQueueFlow(support.StudioE2E):
    """Home lists a hook gone silent in its queue, and the item's one action opens that hook."""

    def tearDown(self):
        if hasattr(self, "devtools"):
            self.assert_no_network()
        self.assert_no_model_calls()
        super().tearDown()

    def prepare_home(self):
        from test_studio_surface_hooks import decision

        # grade-bash fired ten days ago and not since: silent past the Hooks page's seven days.
        when = datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(days=10)
        log = periods.state_dir(self.home) / "decisions.jsonl"
        log.parent.mkdir(parents=True, exist_ok=True)
        log.write_text(json.dumps(decision(when, "grade-bash", "allow")) + "\n", encoding="utf-8")

    def test_open_a_silent_hook_from_the_home_queue(self):
        self.open("#/home")
        action = "document.querySelector('tr[data-item-id=\"hooks:grade-bash\"] a')"
        # The first Home read runs the rule-health engines of the fixture checkout.
        self.wait(action + " !== null", "Home's queue listed no silent grade-bash", seconds=180)
        rows = self.js("document.querySelectorAll('tr[data-item-id]').length")
        self.assertGreaterEqual(rows, 1)
        self.assertLessEqual(rows, 5)
        self.assertEqual(self.js(action + ".textContent"), "Check hook")
        self.assertEqual(self.js("document.querySelectorAll('tr[data-item-id=\"hooks:grade-bash\"] a').length"), 1)
        self.js(action + ".click()")
        self.wait("location.hash === '#/harness/hooks/grade-bash'", "the item did not open the hook")
        self.wait("document.querySelector('h1')?.textContent === 'Command grader'",
                  "the hook's page did not render", seconds=60)
        status, home = self.api("GET", "/api/home")
        self.assertEqual(status, 200)
        self.assertLessEqual(len(home["queue"]["items"]), 5)
        self.assertIn("hooks:grade-bash", [item["id"] for item in home["queue"]["items"]])
        self.assertIn("observational reading", home["digest"]["basis"])


# Phase B — Sessions: the Sessions page and one session (AH-S377, #1329).
class SessionsFlow(support.StudioE2E):
    """Sessions lists a seeded transcript by cost; its page draws context per call with a reset."""

    SESSION = "e2e-sessions-busy"

    def tearDown(self):
        if hasattr(self, "devtools"):
            self.assert_no_network()
        self.assert_no_model_calls()
        super().tearDown()

    def prepare_home(self):
        import test_studio_sessions as fixture
        from test_studio_transcripts import NOW

        shift = datetime.datetime.now(datetime.timezone.utc) - NOW
        lines = []
        for entry in fixture.busy_session():
            moved = periods.parse_ts(entry["timestamp"]) + shift
            lines.append(json.dumps(dict(entry, timestamp=moved.strftime("%Y-%m-%dT%H:%M:%S.000Z"))))
        project = self.home / ".claude" / "projects" / "-e2e-proj"
        project.mkdir(parents=True, exist_ok=True)
        (project / (self.SESSION + ".jsonl")).write_text("\n".join(lines) + "\n", encoding="utf-8")

    def test_open_a_session_from_the_sessions_page(self):
        self.open("#/sessions")
        link = "document.querySelector('a[href=\"#/sessions/%s\"]')" % self.SESSION
        self.wait(link + " !== null", "Sessions listed no link to the seeded session", seconds=60)
        main = self.js("document.querySelector('main').textContent")
        self.assertIn("Observed in your transcripts", main)
        self.assertIn("Top sessions", main)
        self.js(link + ".click()")
        self.wait("location.hash === '#/sessions/%s'" % self.SESSION, "the link did not open the session")
        chart = "document.querySelector('section[aria-label=\"Context per call\"] svg')"
        self.wait(chart + " !== null", "the session page drew no context chart", seconds=60)
        self.assertEqual(self.js(chart + ".querySelectorAll('[data-call]').length"), 3)
        self.assertEqual(self.js(chart + ".querySelector('[data-event]')?.dataset.event"), "reseed")
        self.assertEqual(self.js("[...%s.querySelectorAll('[data-line]')].map(l => l.dataset.line)" % chart),
                         ["warn", "limit"])
        status, listed = self.api("GET", "/api/sessions?days=30")
        self.assertEqual((status, listed["sessions"][0]["session_id"]), (200, self.SESSION))
        status, _missing = self.api("GET", "/api/sessions/session?id=no-such-session")
        self.assertEqual(status, 404)
# End Phase B — Sessions.


# Phase B — Skills: loaded versus invoked (AH-S378, #1330).
class SkillsFlow(support.StudioE2E):
    """The Skills page reads two synthetic transcripts: one skill invoked, one loaded and never."""

    def tearDown(self):
        if hasattr(self, "devtools"):
            self.assert_no_network()
        self.assert_no_model_calls()
        super().tearDown()

    def prepare_home(self):
        import types

        from harness_core.studio import transcripts
        from test_studio_surface_skills import session_entries
        from test_studio_transcripts import Transcripts

        files = Transcripts(types.SimpleNamespace(root=self.home))
        now = datetime.datetime.now(datetime.timezone.utc)
        for session_id, age, invoked in (("e2e-skills-1", 3, ["plan-authoring"]),
                                         ("e2e-skills-2", 1, [])):
            when = now - datetime.timedelta(days=age)
            path = files.write(session_id, session_entries(
                when, ["plan-authoring", "sandbox"], invoked))
            stamp = when.timestamp() + 600
            os.utime(str(path), (stamp, stamp))
        # Indexed before the Studio starts, so the page reads a complete index.
        transcripts.sessions(self.home, days=30)

    def test_skills_page_marks_a_skill_loaded_but_never_invoked(self):
        self.open("#/harness/skills")
        self.wait("document.querySelector('header code')?.textContent === 'citizen harness skills'",
                  "the header did not show citizen harness skills")
        self.wait("%s === 'Efficacy'" % _selected_tab("Skills"), "Skills did not open on Efficacy")
        table = "document.querySelector('table[aria-label=\"Skills: efficacy by setting period\"]')"
        self.wait(table + " !== null", "the Skills efficacy table did not render", seconds=60)
        sandbox = self.js(table + ".querySelector('tbody[data-item=\"sandbox\"]').textContent")
        # The design pass shortened the cell to "never invoked"; its title keeps the full reading.
        self.assertIn("never invoked", sandbox)
        self.assertEqual(self.js(table + ".querySelector('tbody[data-item=\"sandbox\"] [title=\"loaded, never invoked\"]') !== null"), True)
        plan = self.js(table + ".querySelector('tbody[data-item=\"plan-authoring\"]').textContent")
        self.assertIn("1 of 2", plan)
        lead = self.js("document.querySelector('section.skills-lead')?.textContent")
        self.assertIn("Observational", lead)
        self.assertNotIn("Still indexing", lead)
        status, summary = self.api("GET", "/api/harness/skills?days=30")
        self.assertEqual((status, summary["sessions"], summary["indexing"]), (200, 2, False))

        self.js("location.hash = '#/harness/skills?tab=settings'")
        self.wait("%s === 'Settings'" % _selected_tab("Skills"), "?tab=settings did not select Settings")
        self.wait("document.querySelector('table[aria-label=\"Skills: settings\"]') !== null",
                  "the Skills Settings table did not render", seconds=60)
        self.wait("document.querySelector('[aria-label=\"Save into draft\"], .draft-picker') !== null",
                  "the Settings footer showed no draft picker")
# End Phase B — Skills.


# Every period the Studio serves comes back twice, a measured "before" and a measuring "after",
# so each page's Efficacy table carries its widest shape: period roles and the Status column with
# its badge and Evals link. A surface with no rows gets one placeholder item.
MEASURING_PERIODS = r"""
(() => {
  const real = window.fetch.bind(window);
  window.fetch = async (input, init) => {
    const response = await real(input, init);
    const url = typeof input === 'string' ? input : input.url;
    if (!url.startsWith('/api/harness/periods') || !response.ok) return response;
    const body = await response.clone().json();
    const rows = body.rows.length ? body.rows : [{
      item_id: 'e2e-placeholder', item_label: 'e2e placeholder', setting_label: 'on',
      period: { start: '2026-01-01T00:00:00Z', end: null }, status: 'measured', window_days: 7, metrics: {},
    }];
    const doubled = rows.flatMap((row) => [
      { ...row, status: 'measured', period: { start: row.period.start, end: row.period.start } },
      { ...row, status: 'measuring', measuring_day: 1, period: { start: row.period.start, end: null } },
    ]);
    return new Response(JSON.stringify({ ...body, rows: doubled }),
      { status: response.status, headers: { 'Content-Type': 'application/json' } });
  };
})();
"""

# The scroll region of a page's Efficacy table: its width as laid out and as shown.
EFFICACY_WIDTHS = ("(() => { const region = document.querySelector('[role=region][aria-label=%s]');"
                   " return region && [region.scrollWidth, region.clientWidth]; })()")


class EfficacyFitFlow(support.StudioE2E):
    """At 1280 px, dark theme with the sidebar open, every Harness page's Efficacy table fits its
    panel, Status column included, with no sideways scroll."""

    PAGES = (("rules", "Rules"), ("stances", "Stances"), ("skills", "Skills"), ("hooks", "Hooks"),
             ("roles", "Roles"), ("workflows", "Workflows"), ("sources", "Sources"))

    def tearDown(self):
        if hasattr(self, "devtools"):
            self.assert_no_network()
        self.assert_no_model_calls()
        super().tearDown()

    def prepare_home(self):
        seed_delegated_usage(self.home)

    def test_every_efficacy_table_fits_at_1280_px(self):
        self.viewport(1280, 800, "dark")
        self.devtools.call("Page.enable")
        self.devtools.call("Page.addScriptToEvaluateOnNewDocument", {"source": MEASURING_PERIODS})
        self.open("#/harness/rules")
        widths = {}
        for surface, title in self.PAGES:
            caption = title + ": efficacy by setting period"
            self.js("location.hash = %s" % json.dumps("#/harness/" + surface))
            self.wait("document.querySelector('.nav-link[aria-current=page]')?.textContent === %s"
                      % json.dumps(title), title + " was not the current area")
            self.wait("document.querySelector('table[aria-label=%s] tr[data-status=measuring]') !== null"
                      % json.dumps(caption), title + " showed no measuring period", seconds=60)
            self.wait("[...document.querySelectorAll('table[aria-label=%s] th')]"
                      ".some(th => th.textContent === 'Status')" % json.dumps(caption),
                      title + " showed no Status column")
            self.assertGreaterEqual(self.js("innerWidth"), 1280)
            widths[title] = self.js(EFFICACY_WIDTHS % json.dumps(caption))
        overflowing = {title: pair for title, pair in widths.items() if not pair or pair[0] > pair[1]}
        self.assertEqual(overflowing, {}, "scrollWidth, clientWidth per page: %r" % widths)


def seed_safety_log(home) -> str:
    """A decision log of 32 days over a live and a rotated file; returns its first day.

    Day 1 holds one refusal, in the rotated file; 1,500 rows follow it, more than one unfiltered
    page scans, with more than 50 newer refusals.
    """
    first = (datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(days=32)).replace(
        hour=0, minute=0, second=0, microsecond=0)
    rows = []
    for n in range(1500):
        refused = n == 3 or (n > 300 and n % 20 == 0)
        rows.append(json.dumps({
            "kind": "decision", "decision_id": "safety-%04d" % n, "point": "grade-bash",
            "module": "hooks/grade-bash", "session_id": "session-safety", "runtime": "codex",
            "deterministic_answer": "deny" if refused else "allow",
            "input": "First-Day refusal" if n == 3 else "command-%04d" % n,
            "ts": (first + datetime.timedelta(minutes=30 * n)).strftime("%Y-%m-%dT%H:%M:%SZ"),
        }) + "\n")
    state = periods.state_dir(home)
    state.mkdir(parents=True, exist_ok=True)
    (state / "decisions.jsonl.1").write_text("".join(rows[:700]), encoding="utf-8")
    (state / "decisions.jsonl").write_text("".join(rows[700:]), encoding="utf-8")
    return first.strftime("%Y-%m-%d")


class SafetyLogFlow(support.StudioE2E):
    """#1469: a refusal from the log's first day, in a rotated file, is two interactions away."""

    TABLE = "document.querySelector('table[aria-label=\"Safety log, worst first\"]')"
    OLD = "First-Day refusal"

    def tearDown(self):
        if hasattr(self, "devtools"):
            self.assert_no_network()
        self.assert_no_model_calls()
        super().tearDown()

    def prepare_home(self):
        self.first_day = seed_safety_log(self.home)

    def wait_for_the_old_refusal_alone(self):
        self.wait("%s?.querySelectorAll('tbody tr').length === 1 && %s.textContent.includes(%s)"
                  % (self.TABLE, self.TABLE, json.dumps(self.OLD)),
                  "the Safety log did not show the first day's refusal")

    def test_a_date_or_a_search_reaches_the_first_day(self):
        self.open("#/harness/hooks?tab=log")
        self.wait("%s?.querySelectorAll('tbody tr').length === 50" % self.TABLE,
                  "the Safety log did not load its newest 50", seconds=60)
        self.assertNotIn(self.OLD, self.js("document.querySelector('main').textContent"))
        self.assertTrue(self.js("__has('Older ones remain')"))
        self.wait("__has(%s)" % json.dumps("The log goes back to %s." % self.first_day),
                  "the form did not name the oldest day")

        # Interaction 1: the day. Interaction 2: Show entries.
        self.js("__setLabelValue('To (UTC)', %s)" % json.dumps(self.first_day))
        self.click("Show entries")
        self.wait_for_the_old_refusal_alone()
        self.wait("(rows => rows.length === 25 && rows.every(time => time.dateTime.startsWith(%s)))"
                  "([...document.querySelectorAll('.activity-row time')])" % json.dumps(self.first_day),
                  "the Activity list did not start at the first day")
        self.assertIn("--until " + self.first_day,
                      self.js("document.querySelector('main').textContent"))

        self.click("Clear dates and search")
        self.wait("%s?.querySelectorAll('tbody tr').length === 50" % self.TABLE, "Clear kept the date")
        self.js("__setLabelValue('Command contains', 'first-day')")
        self.click("Show entries")
        self.wait_for_the_old_refusal_alone()
        self.wait("document.querySelector('[data-end-of-list]')?.textContent.includes(%s)"
                  % json.dumps("Reached the oldest decision kept in the log, from " + self.first_day),
                  "the page did not say it reached the oldest decision")


if __name__ == "__main__":
    unittest.main()
