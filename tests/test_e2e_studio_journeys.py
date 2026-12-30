# SPDX-License-Identifier: MIT
# test-lane: serial (headless Chrome)
"""The Studio's user journeys, end to end in headless Chrome, against a fixture home.

Where ``test_e2e_studio_flows`` proves each page works, each test here follows one journey a
user takes across pages, with real clicks, and checks what the user sees at every step: a
setting saved into a draft; a draft opened, tested, applied, seen in history and rolled back; a
free suite paused and cancelled; Sources drilled down to a module's layer; a setting sent to
Changes with no draft picked; a rollback seen in Changes history; a hook's detail opened into
its Safety log; and an overdue routine followed from Home to its row in Routines. The fixture
and its seals are described in ``studio_e2e_support``; the module runs only with
``STUDIO_E2E=1``, which ``.github/workflows/studio-e2e.yml`` sets. Every test ends by proving
the tab requested nothing outside the Studio's loopback origin and no model client ran.
"""
from __future__ import annotations

import datetime
import json
import os
import time
import unittest

import draft_support
import studio_e2e_support as support
from harness_core.studio import periods, routines, runs
from test_studio_surface_hooks import decision

RULE = "cache-hygiene"
OTHER_RULE = "secrets"


def _row(table: str, item: str) -> str:
    return ("document.querySelector('table[aria-label=%s] tr[data-item=%s]')"
            % (json.dumps(table), json.dumps(item)))


def _switch(table: str, item: str) -> str:
    return _row(table, item) + "?.querySelector('input[type=checkbox]')"


def _selected_tab(title: str) -> str:
    return ("document.querySelector('[role=tablist][aria-label=%s] [role=tab][aria-selected=true]')"
            "?.querySelector('p')?.textContent" % json.dumps(title + " views"))


class StudioJourneys(support.StudioE2E):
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

    def prepare_home(self):
        if self._testMethodName == "test_sources_drill_down_to_a_module_layer":
            # The live configuration switches one rule off, so its module names that layer.
            config = json.loads(self.config_path.read_text(encoding="utf-8"))
            config.setdefault("rules", {})[RULE] = "off"
            self.config_path.write_text(json.dumps(config, indent=2) + "\n", encoding="utf-8")
        now = datetime.datetime.now(datetime.timezone.utc)
        if self._testMethodName == "test_a_hook_detail_opens_its_safety_log":
            row = decision(now - datetime.timedelta(hours=1), "grade-bash", "deny",
                           session_id="e2e-journey", input_sha256="cd" * 32, input="x")
            log = periods.state_dir(self.home) / "decisions.jsonl"
            log.parent.mkdir(parents=True, exist_ok=True)
            log.write_text(json.dumps(row) + "\n", encoding="utf-8")
        if self._testMethodName == "test_an_overdue_routine_on_home_opens_at_its_row":
            routines.agents_dir(self.home).mkdir(parents=True)
            for name in ("rule-adherence", "hook-liveness"):
                routines.plist_path(self.home, name).write_text("<plist/>\n", encoding="utf-8")
            # Daily rule-adherence installed three days ago and never run: overdue.
            old = (now - datetime.timedelta(days=3)).timestamp()
            os.utime(str(routines.plist_path(self.home, "rule-adherence")), (old, old))
            # Hourly hook-liveness ran fine a minute ago: healthy, and listed first.
            runs_dir = routines.runs_dir(self.home, "hook-liveness")
            runs_dir.mkdir(parents=True)
            started = now - datetime.timedelta(minutes=1)
            stamp = started.isoformat().replace("+00:00", "Z")
            (runs_dir / ("%s-r1.json" % started.strftime("%Y%m%dT%H%M%S%fZ"))).write_text(json.dumps({
                "run_id": "r1", "routine": "hook-liveness", "trigger": "citizen",
                "started_at": stamp, "finished_at": stamp, "outcome": "ok",
                "summary": "every hook answered", "details": {}}), encoding="utf-8")

    # Helpers.
    def nav(self, label: str) -> None:
        """Follow the nav link ``label`` and wait until it is the current page."""
        link = ("[...document.querySelectorAll('.nav-link')].find(a => a.textContent === %s)"
                % json.dumps(label))
        self.wait(link + " != null", "the nav has no %s link" % label, seconds=60)
        self.js(link + ".click()")
        self.wait("document.querySelector('.nav-link[aria-current=page]')?.textContent === %s"
                  % json.dumps(label), label + " did not become the current page")

    def follow_link(self, text: str) -> None:
        anchor = ("[...document.querySelectorAll('a')].find(a => a.textContent.trim() === %s)"
                  % json.dumps(text))
        self.wait(anchor + " != null", "no link reads %r" % text, seconds=60)
        self.js(anchor + ".click()")

    def wait_against(self, expression: str, message: str, path: str, seconds: float = 60.0) -> None:
        """:meth:`wait`, adding what the API at ``path`` answers when the page never shows it."""
        try:
            self.wait(expression, message, seconds=seconds)
        except AssertionError as failure:
            # The diagnostic is best-effort: a failed request never replaces the page's failure.
            try:
                status, answer = self.api("GET", path)
                detail = "%s answered %s: %s" % (path, status, json.dumps(answer)[:2000])
            except Exception as error:
                detail = "%s could not be read for the diagnostic: %r" % (path, error)
            raise AssertionError("%s\n%s" % (failure, detail)) from None

    def waiting_card(self, draft: str) -> str:
        return ("document.querySelector('section[aria-labelledby=changes-waiting] "
                "[data-draft=%s]')" % json.dumps(draft))

    def history_table(self) -> str:
        return ("document.querySelector('section[aria-labelledby=changes-history-title]')"
                "?.querySelector('table')")

    def rule_switch_on(self, rule: str) -> bool:
        return self.js(_switch("Rules: settings", rule) + ".checked")

    def open_rules_settings(self) -> None:
        self.wait("%s === 'Settings'" % _selected_tab("Rules"), "Rules did not open on Settings",
                  seconds=60)
        self.wait(_switch("Rules: settings", RULE) + " != null",
                  "Rules Settings listed no switch for " + RULE, seconds=120)

    def review_passes(self) -> None:
        self.click("Review draft", seconds=60)
        self.wait("__has('Nothing has been applied.')", "the review did not finish", seconds=180)
        panel = self.js("document.querySelector('#draft-apply').innerText")
        self.assertIn("Review complete. Nothing has been applied.", panel, panel[-3000:])

    # Journey 1.
    def test_a_settings_edit_saved_into_a_new_draft_reaches_changes(self):
        """Rules > Settings: switch a rule off, create a draft from the footer and save into it;
        live is unchanged, and Changes shows the draft waiting with that edit."""
        draft = draft_support.draft_name("e2e-journey-")
        self.discard_after(draft)
        live_before = self.config_path.read_bytes()
        self.open("#/harness/rules?tab=settings")
        self.open_rules_settings()
        self.assertTrue(self.rule_switch_on(RULE), RULE + " is not on before the edit")

        self.js(_switch("Rules: settings", RULE) + ".click()")
        self.wait("%s.dataset.draft === 'true'" % _row("Rules: settings", RULE),
                  "the edited row was not marked as drafted")
        self.assertFalse(self.rule_switch_on(RULE))
        self.assertIn("Draft, not applied", self.js(_row("Rules: settings", RULE) + ".textContent"))
        self.assertTrue(self.js("__has('1 unsent change')"), "the footer did not count the edit")
        self.wait("__has('Pick a draft, or send with none and each change becomes its own draft.')",
                  "the footer did not offer a draft to save into")
        self.js("__setLabelValue('New draft name', %s)" % json.dumps(draft))
        self.click("Create draft")
        self.wait("new URLSearchParams(location.hash.split('?')[1]).get('draft') === %s"
                  % json.dumps(draft), "creating the draft did not select it", seconds=120)
        self.wait("__has(%s)" % json.dumps("Edits save into draft " + draft + "."),
                  "the footer did not name the draft it saves into")
        self.assertEqual(self.config_path.read_bytes(), live_before, "creating a draft changed live")
        self.click("Send to Changes")

        saved = ("[...document.querySelectorAll('[role=status]')].map(item => item.textContent)"
                 ".find(text => text.startsWith(%s)) || ''" % json.dumps("Saved to draft " + draft + "."))
        self.wait(saved, "the save did not report the draft", seconds=120)
        self.assertIn("Nothing is live until you apply it.", self.js(saved))
        self.assertEqual(self.config_path.read_bytes(), live_before, "saving changed live config")
        # The edit left the tab; the live setting it shows is still on.
        self.wait(_switch("Rules: settings", RULE) + "?.checked === true",
                  "the Settings tab no longer shows the live setting")

        self.follow_link("Review %s in Changes" % draft)
        self.wait("location.hash === %s" % json.dumps("#/changes?draft=" + draft),
                  "the link did not open the draft in Changes")
        self.wait_against(self.waiting_card(draft) + " != null",
                          "Changes did not list %s as waiting" % draft, "/api/changes/drafts")
        self.assertIn("From rules", self.js(self.waiting_card(draft) + ".textContent"))
        self.wait("document.getElementById('change-detail-title')?.textContent === %s"
                  % json.dumps(draft), "the draft did not open")
        self.review_passes()
        keys = self.js("[...document.querySelectorAll('#draft-apply li')].map(li => li.textContent)")
        self.assertTrue(any(RULE in key and key.rstrip().endswith("off") for key in keys),
                        "the review did not show %s switched off: %s" % (RULE, keys))
        self.assertEqual(self.config_path.read_bytes(), live_before, "review changed live config")

    # Journey 2.
    def test_open_test_apply_and_roll_back_a_waiting_draft(self):
        """Changes: a waiting draft is opened, its test planned, applied after review, seen in
        history, rolled back from its entry in the Hooks log, and the setting is restored."""
        made = self.cli_json("draft", "try-without", RULE, timeout=120)
        draft = made["draft"]["name"]
        self.discard_after(draft)
        live_before = self.config_path.read_bytes()

        self.open("#/changes")
        self.wait(self.waiting_card(draft) + " != null", "Changes did not list " + draft,
                  seconds=60)
        self.click("Open " + draft)
        self.wait("document.getElementById('change-detail-title')?.textContent === %s"
                  % json.dumps(draft), "the draft did not open")
        self.wait("location.hash === %s" % json.dumps("#/changes?draft=" + draft),
                  "the open draft is not in the address")

        self.wait("[...document.querySelectorAll('h2')].some(h => h.textContent === 'Test this draft')",
                  "the draft test panel did not mount", seconds=60)
        self.choose_option("Tasks", self.options("Tasks")[0])
        self.click("Check power and spend")
        self.wait("[...document.querySelectorAll('pre, code')]"
                  ".some(block => block.textContent.includes('--harness-config'))",
                  "the test plan's commands were not shown", seconds=60)
        self.assertEqual([item for item in self.cli_json("runs", "history").get("items", [])
                          if item.get("suite_id") == "live-replay"], [],
                         "planning the test started a replay")

        self.review_passes()
        self.assertEqual(self.config_path.read_bytes(), live_before, "review changed live config")
        self.js("__setLabelValue('Confirm the draft to apply', %s)" % json.dumps(draft))
        self.click("Apply " + draft)
        self.wait("!__has('under the sync lock')", "apply did not finish", seconds=180)
        applied = json.loads(self.config_path.read_text(encoding="utf-8"))
        self.assertEqual(applied.get("rules", {}).get(RULE), "off", applied.get("rules"))

        history = ("document.querySelector('section[aria-labelledby=changes-history-title]')"
                   "?.querySelector('table')")
        self.wait("[...(%s?.querySelectorAll('tbody tr') ?? [])].some(row =>"
                  " row.textContent.includes(%s) && row.textContent.includes('completed'))"
                  % (history, json.dumps("Applied " + draft)),
                  "Changes history did not show the apply", seconds=60)
        self.wait("document.querySelector('section[aria-labelledby=changes-settled] [data-draft=%s]')"
                  " != null" % json.dumps(draft), "the applied draft did not move out of Waiting",
                  seconds=60)

        # docs/studio.md: an apply's entry in the Hooks log is where it is rolled back.
        self.js("location.hash = '#/harness/hooks?tab=log'")
        self.wait("%s === 'Safety log'" % _selected_tab("Hooks"), "the Hooks log did not open")
        entry = ("[...document.querySelectorAll('article.activity-row')].find(row =>"
                 " row.querySelector('dd code')?.textContent === %s"
                 " && [...row.querySelectorAll('button')].some(b => b.textContent.trim() === 'Preview rollback'))"
                 % json.dumps(draft))
        self.wait(entry + " != null", "the Hooks log listed no rollback for the apply", seconds=60)
        self.js("[...%s.querySelectorAll('button')].find(b => b.textContent.trim() === 'Preview rollback')"
                ".click()" % entry)
        self.wait("__has('Preview ready. Nothing has changed.')", "rollback preview failed",
                  seconds=60)
        self.assertEqual(json.loads(self.config_path.read_text(encoding="utf-8"))
                         .get("rules", {}).get(RULE), "off", "the preview changed live config")
        self.js("__setLabelValue('Confirm the applied draft to roll back', %s)" % json.dumps(draft))
        self.click("Roll back " + draft)
        self.wait("!__has('Rolling back under the sync lock')", "rollback did not finish",
                  seconds=180)
        self.wait("__has(%s)" % json.dumps("Rollback of " + draft),
                  "the log showed no rollback result", seconds=60)
        self.assertEqual(self.config_path.read_bytes(), live_before,
                         "rollback did not restore the live configuration byte for byte")
        # Flow 3's climax: the apply and its rollback both stay in the log.
        self.wait("[...document.querySelectorAll('article.activity-row')].filter(row =>"
                  " row.querySelector('dd code')?.textContent === %s).map(row =>"
                  " row.querySelector('h2').textContent).sort().join('|') === 'Apply rolled back|Draft applied'"
                  % json.dumps(draft), "the log did not keep both the apply and its rollback",
                  seconds=60)

        # The restored setting, as the Rules page shows it.
        self.js("location.hash = '#/harness/rules?tab=settings'")
        self.open_rules_settings()
        self.wait(_switch("Rules: settings", RULE) + "?.checked === true",
                  "Rules Settings did not show %s on again" % RULE, seconds=60)

    # Journey 3.
    def test_pause_then_cancel_a_free_suite_mid_flight(self):
        """Flow 4: start a free suite, pause updates while it runs, resume with the queued count,
        cancel it, and find it recorded as cancelled, with no model usage."""
        self.open("#/evals")
        self.wait("%s === 'Experiments'" % _selected_tab("Evals")
                  + " || document.querySelector('.experiment-launch') !== null",
                  "Evals did not open on Experiments", seconds=60)
        launcher = "document.querySelector('.experiment-launch')"
        self.wait(launcher + " !== null", "the free-suite launcher did not load", seconds=60)
        self.assertIn("No model usage", self.js(launcher + ".textContent"))
        unit = next((item for item in self.options("Suite") if "unit" in item.lower()), None)
        self.assertTrue(unit, "the launcher offers no unit-test suite")
        self.choose_option("Suite", unit)
        # The whole suite: long enough to be stopped mid-flight.
        self.assertTrue(self.js("__labelled('Test scope').value").startswith("All tests"))
        self.click("Run " + unit)

        console = "document.querySelector('.run-console')"
        # The run just started is brought into view, below the header, with focus on its heading.
        heading = console + "?.querySelector('h2')"
        self.wait("document.activeElement === %s && document.activeElement !== null" % heading,
                  "focus did not move to the started run's heading", seconds=60)
        self.wait("(rect => rect.top >= document.querySelector('.studio-header').getBoundingClientRect()"
                  ".bottom && rect.bottom <= innerHeight)(%s.getBoundingClientRect())" % heading,
                  "the started run's heading is not in view", seconds=10)
        status = console + "?.querySelector('h2')?.closest('.mantine-Group-root')?.textContent || ''"
        self.wait("/running/.test(%s)" % status, "the run did not reach running", seconds=120)
        log = console + ".querySelector('[aria-label=\"Live log\"]').textContent"
        self.wait("%s.length > 0" % log, "the live log showed nothing", seconds=120)

        self.click("Pause updates")
        queued = ("[...document.querySelectorAll('button')].map(b => b.textContent.trim())"
                  ".find(text => /^Resume \\(\\d+ queued\\)$/.test(text))")
        self.wait(queued, "the console did not offer Resume")
        frozen = self.js(log)
        self.wait("/^Resume \\(([1-9]\\d*) queued\\)$/.test(%s || '')" % queued,
                  "no update was queued while paused", seconds=120)
        self.assertEqual(self.js(log), frozen, "the live log moved while updates were paused")
        # The queued count can change between a read and a click, so find the button by its
        # pattern in the same call that clicks it.
        resume = ("[...document.querySelectorAll('button')].find(b => "
                  "/^Resume \\(\\d+ queued\\)$/.test(b.textContent.trim()) && !b.disabled"
                  " && b.getAttribute('aria-disabled') !== 'true' && !b.dataset.loading)")
        self.wait(resume + " != null", "Resume never became ready")
        self.assertTrue(self.js("(b => Boolean(b) && (b.click(), true))(%s)" % resume),
                        "Resume was gone when it was clicked")
        self.wait("__button('Pause updates') != null", "Resume did not end the pause")
        self.wait("%s.length > %d" % (log, len(frozen)), "resuming delivered no queued update")

        self.click("Cancel")
        self.wait("/cancel/.test(%s)" % status, "the console did not show the cancel", seconds=60)
        recorded = self._await_run("unit-tests")
        self.assertEqual(recorded["status"], "cancelled", recorded)
        self.wait("/cancelled/.test(%s)" % status, "the console did not show the run cancelled",
                  seconds=60)
        self.wait("__button('Cancel') == null", "Cancel is still offered for a stopped run")
        self.assertIsNone(self.js("__button('Pause updates')?.textContent ?? null"),
                          "Pause updates is still offered for a stopped run")

        # The run history keeps it, and its detail page says it was cancelled.
        self.click("Refresh")
        link = ("[...document.querySelectorAll('[aria-label=\"Run history\"] a')]"
                ".find(a => a.getAttribute('href') === %s)"
                % json.dumps("#/evals/runs/" + recorded["run_id"]))
        self.wait(link + " != null", "the run history did not list the run", seconds=60)
        self.wait("/cancelled/.test(%s.closest('tr').textContent)" % link,
                  "the run history did not show the run cancelled", seconds=60)
        self.js(link + ".click()")
        self.wait("location.hash === %s" % json.dumps("#/evals/runs/" + recorded["run_id"]),
                  "the history link did not open the run")
        self.wait("document.querySelector('main')?.textContent.includes('cancelled')",
                  "the run's page did not show it cancelled", seconds=60)

    def _await_run(self, suite_id: str, seconds: float = 120.0) -> dict:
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
        self.fail("%s did not stop: %s" % (suite_id, latest))

    # Journey 5 (Sources part).
    def test_sources_drill_down_to_a_module_layer(self):
        """Flow 1's drill-down: from Home to Sources, into the module browser, and to the layer
        that switched a rule off."""
        self.open()
        self.wait("document.querySelector('.home-digest') !== null", "Home did not load",
                  seconds=180)
        self.nav("Sources")
        self.wait("document.querySelector('header code')?.textContent === 'citizen catalog --library'",
                  "the Sources header did not show its command")
        self.follow_link("Open the module browser")
        self.wait("location.hash === '#/harness/sources/modules'", "the link did not open the browser")
        self.wait("document.querySelector('h1')?.textContent === 'Every module, from source to runtime.'",
                  "the module browser did not open", seconds=60)
        self.wait("document.querySelectorAll('.library-module').length > 0",
                  "the module browser listed no module", seconds=120)

        status, library = self.api("GET", "/api/library")
        self.assertEqual(status, 200)
        by_name = {(m["kind"], m["name"]): m for m in library["modules"]}
        switched = by_name[("rules", RULE)]["state"]
        untouched = by_name[("rules", OTHER_RULE)]["state"]
        self.assertEqual(switched["value"], "off", switched)
        self.assertNotEqual(switched["layer"], untouched["layer"],
                            "the switched-off rule names the same layer as an untouched one")

        search = "document.querySelector('input[aria-label=\"Search modules\"]')"
        self.js("(input => { Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value')"
                ".set.call(input, %s); input.dispatchEvent(new Event('input', { bubbles: true })); })(%s)"
                % (json.dumps(RULE), search))
        module = ("[...document.querySelectorAll('.library-module')].find(d =>"
                  " d.querySelector('.library-module-name')?.textContent === %s)" % json.dumps(RULE))
        self.wait(module + " != null", "the search did not find " + RULE)
        self.assertIn("off", self.js(module + ".querySelector('.library-module-state').textContent"))
        self.js(module + ".querySelector('summary').click()")
        self.wait(module + ".open === true", "the module did not open")
        shown = self.js(module + ".innerText")
        self.assertIn("State provenance: %s" % switched["layer"], shown)

    # Journey 6.
    def test_a_settings_edit_sent_with_no_draft_opens_its_draft_in_changes(self):
        """Rules > Settings, no draft picked: the save makes a draft; its link opens that draft in
        Changes, listed as waiting and marked as coming from Rules."""
        live_before = self.config_path.read_bytes()
        self.open("#/harness/rules?tab=settings")
        self.open_rules_settings()
        self.assertTrue(self.rule_switch_on(RULE), RULE + " is not on before the edit")

        self.js(_switch("Rules: settings", RULE) + ".click()")
        self.wait("%s.dataset.draft === 'true'" % _row("Rules: settings", RULE),
                  "the edited row was not marked as drafted")
        self.assertFalse(self.rule_switch_on(RULE))
        self.assertIn("Draft, not applied", self.js(_row("Rules: settings", RULE) + ".textContent"))
        self.assertTrue(self.js("__has('1 unsent change')"), "the footer did not count the edit")
        self.click("Send to Changes")

        self.wait("__has('1 draft made; nothing live changed.')", "the save made no draft",
                  seconds=120)
        heading = ("[...document.querySelectorAll('h2')].map(h => h.textContent)"
                   ".find(text => text.startsWith('Draft without-%s-'))" % RULE)
        self.wait(heading, "the saved draft was not named", seconds=30)
        draft = self.js(heading)[len("Draft "):]
        self.discard_after(draft)
        self.assertEqual(self.config_path.read_bytes(), live_before, "saving changed live config")
        # The edit left the tab; the live setting it shows is still on.
        self.wait(_switch("Rules: settings", RULE) + "?.checked === true",
                  "the Settings tab no longer shows the live setting")

        self.follow_link("Review %s in Changes" % draft)
        self.wait("location.hash === %s" % json.dumps("#/changes?draft=" + draft),
                  "the link did not open the draft in Changes")
        self.wait_against(self.waiting_card(draft) + " != null",
                          "Changes did not list %s as waiting" % draft, "/api/changes/drafts")
        self.assertIn("From rules", self.js(self.waiting_card(draft) + ".textContent"))
        self.wait("document.getElementById('change-detail-title')?.textContent === %s"
                  % json.dumps(draft), "the draft did not open")
        self.review_passes()
        keys = self.js("[...document.querySelectorAll('#draft-apply li')].map(li => li.textContent)")
        self.assertTrue(any(RULE in key and key.rstrip().endswith("off") for key in keys),
                        "the review did not show %s switched off: %s" % (RULE, keys))
        self.assertEqual(self.config_path.read_bytes(), live_before, "review changed live config")

    # Journey 7.
    def test_a_rollback_from_the_log_shows_in_changes_history(self):
        """A draft applied in Changes and rolled back from the Hooks log appears in Changes
        history as rolled back, with no reload of the page."""
        made = self.cli_json("draft", "try-without", RULE, timeout=120)
        draft = made["draft"]["name"]
        self.discard_after(draft)
        self.open("#/changes")
        self.wait(self.waiting_card(draft) + " != null", "Changes did not list " + draft,
                  seconds=60)
        self.click("Open " + draft)
        self.review_passes()
        self.js("__setLabelValue('Confirm the draft to apply', %s)" % json.dumps(draft))
        self.click("Apply " + draft)
        self.wait("!__has('under the sync lock')", "apply did not finish", seconds=180)
        history = self.history_table()
        self.wait("[...(%s?.querySelectorAll('tbody tr') ?? [])].some(row =>"
                  " row.textContent.includes(%s))" % (history, json.dumps("Applied " + draft)),
                  "Changes history did not show the apply", seconds=60)

        self.js("location.hash = '#/harness/hooks?tab=log'")
        self.wait("%s === 'Safety log'" % _selected_tab("Hooks"), "the Hooks log did not open")
        self.click("Preview rollback", seconds=60)
        self.wait("__has('Preview ready. Nothing has changed.')", "rollback preview failed",
                  seconds=60)
        self.js("__setLabelValue('Confirm the applied draft to roll back', %s)" % json.dumps(draft))
        self.click("Roll back " + draft)
        self.wait("__has(%s)" % json.dumps("Rollback of " + draft),
                  "the log showed no rollback result", seconds=180)

        self.js("location.hash = '#/changes'")
        self.wait_against("[...(%s?.querySelectorAll('tbody tr') ?? [])].some(row =>"
                          " row.textContent.includes('Rolled back')"
                          " && row.textContent.includes(%s))" % (history, json.dumps(draft)),
                          "Changes history did not show the rollback", "/api/changes/history")

    # Journey 8.
    def test_a_hook_detail_opens_its_safety_log(self):
        """Hooks > a hook's detail page > "All blocks in the Safety log" opens the log tab."""
        self.open("#/harness/hooks")
        link = "document.querySelector('a[data-hook=\"grade-bash\"]')"
        self.wait(link + " !== null", "the Hooks page listed no grade-bash detail link", seconds=60)
        self.js(link + ".click()")
        self.wait("location.hash === '#/harness/hooks/grade-bash'", "the hook did not open")
        self.wait("document.querySelector('h1')?.textContent === 'Command grader'",
                  "the detail did not render", seconds=60)
        self.follow_link("All blocks in the Safety log")
        self.wait("location.hash === '#/harness/hooks?tab=log'", "the link did not open the log")
        self.wait("%s === 'Safety log'" % _selected_tab("Hooks"),
                  "'All blocks in the Safety log' did not open the Safety log tab", seconds=15)
        self.wait("document.querySelector('table[aria-label=\"Safety log, worst first\"]"
                  " tr[data-outcome=refused]') !== null",
                  "the Safety log did not list the hook's block", seconds=60)

    # Journey 9.
    def test_an_overdue_routine_on_home_opens_at_its_row(self):
        """Home lists an overdue routine as one item; its action opens Routines at that routine,
        not at the first row."""
        self.open("#/home")
        item = "document.querySelector('tr[data-item-id=\"routines:rule-adherence:overdue\"]')"
        self.wait(item + " !== null", "Home's queue did not list the overdue routine", seconds=180)
        self.assertEqual(self.js(item + ".querySelectorAll('a').length"), 1)
        self.assertEqual(self.js("[...document.querySelectorAll("
                                 "'tr[data-item-id^=\"routines:hook-liveness\"]')].length"), 0,
                         "the healthy routine was listed")
        self.js(item + ".querySelector('a').click()")
        self.wait("location.hash === '#/routines?routine=rule-adherence'",
                  "the action did not open Routines at the routine")
        self.wait("document.querySelector('tr[data-routine=\"rule-adherence\"]') !== null",
                  "Routines did not render", seconds=60)
        self.wait("document.querySelector('tr[aria-current=true]')?.dataset.routine"
                  " === 'rule-adherence'", "Routines did not land at the overdue routine",
                  seconds=10)


if __name__ == "__main__":
    unittest.main()
