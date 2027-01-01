# SPDX-License-Identifier: MIT
"""The Harness pages and Changes, end to end in headless Chrome: every setting control, every way
an edit reaches a draft or is dropped, and every refusal a person meets on the way to an apply and
its rollback.

``test_e2e_studio_flows`` and ``test_e2e_studio_journeys`` already walk the happy paths: each
page's two tabs, a rule edit saved into a new draft and with none, a draft tested, applied and
rolled back. This module covers what they leave out, a control or a refusal at a time: the
switch and list controls of Roles, Workflows, Stances, Hooks and Sources saved into a chosen
draft; Discard, and unsent edits kept while another page is open; an edit sent with no draft where one is
required; draft names refused as invalid or taken; the empty states; the Safety log's filters
and its link into Sources; the module browser's filters and "Test this rule"; a draft test's
field checks and caps, planned and never started; an apply or rollback with a wrong or missing
name, against a held sync lock, and with no person at the Mac; a rollback repeated; and a draft
made from the CLI appearing in Changes. Each test drives the served bundle as a user would and
checks both what the page says and what the API or the fixture home holds afterwards. The
fixture and its seals are described in ``studio_e2e_support``; the module runs only with
``STUDIO_E2E=1``. Every test ends by proving the tab requested nothing outside the Studio's
loopback origin and no model client ran.
"""
from __future__ import annotations

import contextlib
import datetime
import json
import subprocess
import sys
import time
import unittest

import draft_support
import studio_e2e_support as support
from harness_core import reconcile
from harness_core.studio import drafts, periods
from test_studio_periods import usage_row
from test_studio_surface_hooks import decision

RULE = "cache-hygiene"
OTHER_RULE = "secrets"
# A send can finish on another page, where nothing shows it; the page marks it in its timeline.
SETTLED_SENDS = "performance.getEntriesByName('studio-send-settled').length"
CONFIGURED_VOICE = "scannable"
HELD = "e2e held lock"
PERSONAL_ROOT = "personal-e2e"


def _row(table: str, item: str) -> str:
    return ("document.querySelector('table[aria-label=%s] tr[data-item=%s]')"
            % (json.dumps(table), json.dumps(item)))


def _control(label: str) -> str:
    """The table control a person finds by its accessible name, such as ``Enabled: builder``."""
    return "document.querySelector('main [aria-label=%s]')" % json.dumps(label)


def _selected_tab(title: str) -> str:
    return ("document.querySelector('[role=tablist][aria-label=%s] [role=tab][aria-selected=true]')"
            "?.querySelector('p')?.textContent" % json.dumps(title + " views"))


def _status_starting(prefix: str) -> str:
    return ("[...document.querySelectorAll('[role=status]')].map(item => item.textContent)"
            ".find(text => text.startsWith(%s)) || ''" % json.dumps(prefix))


class HarnessChangesBase(support.StudioE2E):
    """Seals after every test, and the page helpers the tests below share."""

    def tearDown(self):
        if hasattr(self, "devtools"):
            self.assert_no_network()
        self.assert_no_model_calls()
        super().tearDown()

    # Reading the fixture.
    def draft_names(self):
        status, payload = self.api("GET", "/api/changes/drafts")
        self.assertEqual(status, 200, payload)
        return sorted(draft["name"] for draft in payload["drafts"])

    def history(self):
        status, payload = self.api("GET", "/api/changes/history")
        self.assertEqual(status, 200, payload)
        return payload["entries"]

    def selection(self, draft: str) -> dict:
        """``{"<kind>.<unit>": value}`` for every switch and stance in ``draft``."""
        status, payload = self.api("POST", "/api/configure/selection/read", {"draft": draft})
        self.assertEqual(status, 200, payload)
        values = {"stances." + stance["name"]: stance["value"]
                  for stance in payload["controls"]["stances"]}
        for group in payload["controls"]["switches"]:
            for row in group["rows"]:
                values["%s.%s" % (group["kind"], row["unit"])] = row["value"]
        return values

    def draft_values(self, draft: str) -> dict:
        status, payload = self.api("POST", "/api/configure/read", {"draft": draft})
        self.assertEqual(status, 200, payload)
        return payload["values"]

    def draft_modes(self, draft: str) -> dict:
        """The draft's decision mode per hook point (``governance.jev.modes``)."""
        return self.draft_values(draft).get("governance.jev.modes") or {}

    def revision(self, draft: str) -> str:
        return drafts.find(self.checkout.root, draft)[1]["revision"]

    def try_without(self, rule: str = RULE) -> str:
        made = self.cli_json("draft", "try-without", rule, timeout=120)
        name = made["draft"]["name"]
        self.discard_after(name)
        return name

    @contextlib.contextmanager
    def held_sync_lock(self):
        """The sync lock of the fixture home, held as another operation would hold it."""
        with reconcile.lock(periods.state_dir(self.home), holder=HELD):
            yield

    # Driving the page.
    def nav(self, label: str) -> None:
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

    def has(self, text: str) -> bool:
        return bool(self.js("__has(%s)" % json.dumps(text)))

    def wait_text(self, text: str, message: str = "", seconds: float = 60.0) -> None:
        self.wait("__has(%s)" % json.dumps(text), message or "the page never said %r" % text,
                  seconds=seconds)

    def open_settings(self, surface: str, title: str, first_control: str, draft: str = "") -> None:
        self.open("#/harness/%s?tab=settings%s" % (surface, "&draft=" + draft if draft else ""))
        self.wait("%s === 'Settings'" % _selected_tab(title), title + " did not open on Settings",
                  seconds=60)
        self.wait(_control(first_control) + " != null",
                  "%s Settings showed no control %r" % (title, first_control), seconds=120)
        if draft:
            self.wait_text("Edits save into draft %s." % draft, "the footer did not name " + draft)

    def wait_drafts_listed(self, label: str) -> None:
        """Wait until the draft picker labelled ``label`` has read the drafts and offers them."""
        self.wait("!__labelled(%s).disabled" % json.dumps(label),
                  "the %s picker never listed the drafts" % label, seconds=60)

    def toggle(self, label: str) -> None:
        self.js(_control(label) + ".click()")

    def pick(self, label: str, value: str) -> None:
        """Choose ``value`` in the native list labelled ``label``, as a person does."""
        self.js("(select => { Object.getOwnPropertyDescriptor(HTMLSelectElement.prototype, 'value')"
                ".set.call(select, %s); select.dispatchEvent(new Event('change', { bubbles: true })); })(%s)"
                % (json.dumps(value), _control(label)))

    def type_into(self, label: str, value: str) -> None:
        self.js("__setLabelValue(%s, %s)" % (json.dumps(label), json.dumps(value)))

    def type_aria(self, label: str, value: str) -> None:
        self.js("(input => { Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value')"
                ".set.call(input, %s); input.dispatchEvent(new Event('input', { bubbles: true })); })"
                "(document.querySelector('input[aria-label=%s]'))" % (json.dumps(value), json.dumps(label)))

    def choose_aria(self, label: str, option: str) -> None:
        """Pick ``option`` in the Mantine combobox whose input is named ``label``."""
        field = "document.querySelector('input[aria-label=%s]')" % json.dumps(label)
        self.js("(input => input.getAttribute('aria-expanded') === 'true' || input.click())(%s)" % field)
        listbox = "document.getElementById(%s.getAttribute('aria-controls'))" % field
        found = ("[...((%s)?.querySelectorAll('[role=option]') ?? [])].find(item =>"
                 " item.textContent.trim() === %s)" % (listbox, json.dumps(option)))
        self.wait(found + " != null", "%s offered no %r" % (label, option))
        self.js(found + ".click()")

    def send_and_wait_saved(self, draft: str) -> None:
        self.click("Send to Changes")
        saved = _status_starting("Saved to draft %s." % draft)
        self.wait(saved, "the save did not report draft " + draft, seconds=120)
        self.assertIn("Nothing is live until you apply it.", self.js(saved))

    def waiting_card(self, draft: str) -> str:
        return ("document.querySelector('section[aria-labelledby=changes-waiting] [data-draft=%s]')"
                % json.dumps(draft))

    def open_in_changes(self, draft: str) -> None:
        self.open("#/changes?draft=" + draft)
        self.wait("document.getElementById('change-detail-title')?.textContent === %s"
                  % json.dumps(draft), "Changes did not open " + draft, seconds=60)

    def review_passes(self) -> None:
        self.click("Review draft", seconds=60)
        self.wait("__has('Nothing has been applied.')", "the review did not finish", seconds=240)
        panel = self.js("document.querySelector('#draft-apply').innerText")
        self.assertIn("Review complete. Nothing has been applied.", panel, panel[-3000:])

    def apply_panel(self) -> str:
        return self.js("document.querySelector('#draft-apply').innerText")

    def apply_button_blocked(self, draft: str) -> bool:
        return self.js("__button(%s)?.getAttribute('aria-disabled') === 'true'"
                       % json.dumps("Apply " + draft))

    def apply_from_cli(self, draft: str) -> str:
        """Apply ``draft`` from the CLI as a person who confirmed; the apply's journal id."""
        result = self.cli_json("draft", "apply", draft, "--revision", self.revision(draft),
                               timeout=600)
        self.assertEqual(result["status"], "applied", result)
        return result["apply_id"]


class HarnessSettingsFlows(HarnessChangesBase):
    """The Settings tab of each Harness page: its controls, drafts, Discard and refusals."""

    def prepare_home(self):
        if self._testMethodName == "test_a_personal_source_switched_off_saves_into_a_draft":
            root = support.write_library(self.home / PERSONAL_ROOT, 1)
            config = json.loads(self.config_path.read_text(encoding="utf-8"))
            config["primitive_roots"] = [str(root)]
            self.config_path.write_text(json.dumps(config, indent=2) + "\n", encoding="utf-8")

    def test_discard_drops_unsent_rule_edits_and_makes_no_draft(self):
        live_before = self.config_path.read_bytes()
        before = self.draft_names()
        self.open_settings("rules", "Rules", "On: " + RULE)
        self.toggle("On: " + RULE)
        self.wait_text("1 unsent change")
        self.toggle("On: " + OTHER_RULE)
        self.wait_text("2 unsent changes")
        for rule in (RULE, OTHER_RULE):
            self.assertEqual(self.js(_row("Rules: settings", rule) + ".dataset.draft"), "true")
            self.assertIn("was: on", self.js(_row("Rules: settings", rule) + ".textContent"))

        self.click("Discard")
        self.wait("__button('Send to Changes') === undefined", "Discard left the save bar")
        for rule in (RULE, OTHER_RULE):
            self.assertTrue(self.js(_control("On: " + rule) + ".checked"), rule + " stayed off")
            self.assertIsNone(self.js(_row("Rules: settings", rule) + ".dataset.draft"))
        self.assertFalse(self.has("unsent change"))
        self.assertFalse(self.has("Not sent yet"))
        self.assertEqual(self.draft_names(), before, "Discard made a draft")
        self.assertEqual(self.config_path.read_bytes(), live_before)

    def test_unsent_edits_outlive_another_page_and_change_nothing(self):
        live_before = self.config_path.read_bytes()
        before = self.draft_names()
        self.open_settings("rules", "Rules", "On: " + RULE)
        self.toggle("On: " + RULE)
        self.wait_text("1 unsent change")
        self.nav("Stances")
        self.nav("Rules")
        self.js("location.hash = '#/harness/rules?tab=settings'")
        self.wait(_control("On: " + RULE) + "?.checked === false",
                  "the unsent edit was lost with the page", seconds=60)
        self.assertTrue(self.has("1 unsent change"))
        self.assertEqual(self.draft_names(), before, "leaving the page made a draft")
        self.assertEqual(self.config_path.read_bytes(), live_before)

    def test_a_roles_edit_sent_with_no_draft_is_refused_with_its_reason(self):
        before = self.draft_names()
        self.open_settings("roles", "Roles", "Enabled: builder")
        self.assertTrue(self.has("Pick or create a draft to edit these settings."))
        self.toggle("Enabled: builder")
        self.wait_text("1 unsent change")
        self.click("Send to Changes")
        self.wait_text("The draft was not saved", "the refusal was not shown")
        self.assertTrue(self.has("Pick or create a draft above before saving."))
        # The edit is kept for the person to place in a draft.
        self.assertFalse(self.js(_control("Enabled: builder") + ".checked"))
        self.assertTrue(self.has("1 unsent change"))
        self.assertEqual(self.draft_names(), before, "a refused save made a draft")

    def test_role_and_workflow_switches_save_into_a_chosen_draft(self):
        draft = self.create_draft("e2e-roles-")
        live_before = self.config_path.read_bytes()
        self.open_settings("roles", "Roles", "Enabled: builder")
        self.wait_drafts_listed("Save into draft")
        self.choose_option("Save into draft", "%s (drafted)" % draft)
        self.wait("new URLSearchParams(location.hash.split('?')[1]).get('draft') === %s"
                  % json.dumps(draft), "choosing the draft did not select it")
        self.wait_text("Edits save into draft %s." % draft)
        self.assertTrue(self.has(
            "Tier, model and effort are read-only here: they live in the role definition and its "
            "adapter binding. Only Enabled saves to a draft."))
        # The /build workflow depends on the builder role, so the draft refuses it alone.
        revision = self.revision(draft)
        self.toggle("Enabled: builder")
        self.wait_text("1 change in draft")
        self.click("Send to Changes")
        self.wait_text("The draft was not saved", "a role a workflow needs was switched off",
                       seconds=120)
        self.assertTrue(self.has(
            "module manifest: workflows/build depends on roles/builder, which is not switched on"))
        self.assertEqual((self.selection(draft)["roles.builder"], self.revision(draft)),
                         ("on", revision), "the refused save changed the draft")
        self.click("Discard")

        self.toggle("Enabled: log-compressor")
        self.wait_text("1 change in draft")
        self.send_and_wait_saved(draft)
        self.assertEqual(self.selection(draft)["roles.log-compressor"], "off")

        self.js("location.hash = %s" % json.dumps("#/harness/workflows?tab=settings&draft=" + draft))
        self.wait(_control("Enabled: /build") + " != null", "Workflows showed no switch",
                  seconds=120)
        self.wait_text("Edits save into draft %s." % draft)
        self.toggle("Enabled: /build")
        self.wait_text("1 change in draft")
        self.send_and_wait_saved(draft)

        # With /build off, its role can go too.
        self.js("location.hash = %s" % json.dumps("#/harness/roles?tab=settings&draft=" + draft))
        self.wait(_control("Enabled: builder") + "?.checked === true", "Roles showed no builder",
                  seconds=120)
        self.toggle("Enabled: builder")
        self.wait_text("1 change in draft")
        self.send_and_wait_saved(draft)
        saved = self.selection(draft)
        self.assertEqual((saved["roles.log-compressor"], saved["workflows.build"],
                          saved["roles.builder"]), ("off", "off", "off"))
        self.assertEqual(self.config_path.read_bytes(), live_before, "saving changed live")

        self.follow_link("Review %s in Changes" % draft)
        self.wait("location.hash === %s" % json.dumps("#/changes?draft=" + draft),
                  "the link did not open the draft in Changes")
        self.wait("document.getElementById('change-detail-title')?.textContent === %s"
                  % json.dumps(draft), "the draft did not open in Changes", seconds=60)

    def test_a_stance_variant_saves_into_a_draft_created_from_the_footer(self):
        name = draft_support.draft_name("e2e-stance-")
        self.discard_after(name)
        live_before = self.config_path.read_bytes()
        self.open("#/harness/stances?tab=settings")
        self.wait("document.querySelector('table[aria-label=\"Stances: settings\"]') != null",
                  "Stances Settings did not render", seconds=60)
        self.wait_text("Pick or create a draft to edit these settings.")
        self.assertIsNone(self.js(_control("Variant: Cost")), "a variant was editable with no draft")

        self.type_into("New draft name", name)
        self.click("Create draft")
        self.wait(_control("Variant: Cost") + " != null", "the new draft did not load", seconds=120)
        self.assertEqual(self.js(_control("Variant: Cost") + ".value"), "balanced")
        self.pick("Variant: Cost", "frugal")
        self.wait_text("was: balanced")
        self.wait_text("1 change in draft")
        self.send_and_wait_saved(name)
        self.assertEqual(self.selection(name)["stances.cost"], "frugal")
        self.assertEqual(self.config_path.read_bytes(), live_before, "saving changed live")
        status, listed = self.api("GET", "/api/changes/drafts")
        made = [draft for draft in listed["drafts"] if draft["name"] == name]
        self.assertEqual([draft["source"] for draft in made], ["stances"])

    def test_a_hook_switch_and_decision_mode_save_into_a_draft(self):
        draft = self.create_draft("e2e-hooks-")
        self.open("#/harness/hooks?tab=settings")
        self.wait("document.querySelector('table[aria-label=\"Hooks: settings\"]') != null",
                  "Hooks Settings did not render", seconds=60)
        # No draft: each hook's state is a read-only badge, not a switch.
        self.assertIsNone(self.js(_control("On: Trim noisy command output")))
        self.js("location.hash = %s" % json.dumps("#/harness/hooks?tab=settings&draft=" + draft))
        self.wait(_control("Decision mode: Command grader") + " != null",
                  "the draft's hook controls did not load", seconds=120)
        self.toggle("On: Trim noisy command output")
        self.pick("Decision mode: Command grader", "advise")
        self.wait_text("2 changes in draft")
        self.send_and_wait_saved(draft)
        self.assertEqual(self.selection(draft)["hooks.filter-output"], "off")
        self.assertEqual(self.draft_modes(draft), {"grade-bash": "advise"})

        # A second mode keeps the first, and the reloaded draft shows both.
        self.pick("Decision mode: Quality gate before a turn ends", "act")
        self.wait_text("1 change in draft")
        self.send_and_wait_saved(draft)
        self.assertEqual(self.draft_modes(draft), {"grade-bash": "advise", "stop-gate": "act"},
                         "saving one hook's mode dropped another's")
        self.wait(_control("Decision mode: Command grader") + "?.value === 'advise'",
                  "the reloaded draft did not show the mode it holds", seconds=60)

    def test_a_personal_source_switched_off_saves_into_a_draft(self):
        draft = self.create_draft("e2e-sources-")
        root = str(self.home / PERSONAL_ROOT)
        self.assertEqual(self.draft_values(draft).get("primitive_roots"), [root])
        self.open_settings("sources", "Sources", "On: Personal: " + PERSONAL_ROOT, draft)
        self.toggle("On: Personal: " + PERSONAL_ROOT)
        self.wait_text("1 change in draft")
        self.send_and_wait_saved(draft)
        self.assertEqual(self.draft_values(draft).get("primitive_roots"), [])
        live = json.loads(self.config_path.read_text(encoding="utf-8"))
        self.assertEqual(live["primitive_roots"], [root], "saving changed live")

    def test_a_rule_edit_saves_into_a_chosen_draft_not_a_new_one(self):
        draft = self.create_draft("e2e-rule-")
        self.open_settings("rules", "Rules", "On: " + RULE, draft)
        self.toggle("On: " + RULE)
        self.wait_text("1 change in draft")
        self.send_and_wait_saved(draft)
        self.assertEqual(self.selection(draft)["rules." + RULE], "off")
        self.assertEqual(self.draft_names(), [draft], "a chosen draft's save made another draft")
        self.assertFalse(self.has("draft made; nothing live changed"))

    def test_the_draft_picker_refuses_an_invalid_or_taken_name(self):
        taken = self.create_draft("e2e-taken-")
        self.open("#/harness/stances?tab=settings")
        self.wait_text("Pick or create a draft to edit these settings.")
        self.wait_drafts_listed("Save into draft")
        self.assertFalse(self.js("__buttonReady('Create draft')"), "Create draft was ready unnamed")
        self.type_into("New draft name", "bad name!")
        self.click("Create draft")
        self.wait_text("Use letters, numbers, dots, underscores and hyphens, starting with a "
                       "letter or number.")
        self.type_into("New draft name", taken)
        self.click("Create draft")
        self.wait_text("A draft named %s already exists; pick it instead." % taken)
        self.assertEqual(self.draft_names(), [taken])
        self.assertIsNone(self.js("new URLSearchParams(location.hash.split('?')[1]).get('draft')"))
        # The route refuses the same names when they arrive another way.
        self.assertEqual(self.api("POST", "/api/changes/drafts/create",
                                  {"draft": "bad name!", "source": "stances"}),
                         (400, {"error": "invalid_request"}))
        self.assertEqual(self.api("POST", "/api/changes/drafts/create",
                                  {"draft": taken, "source": "stances"}),
                         (409, {"error": "draft-exists"}))
        self.assertEqual(self.draft_names(), [taken])


class HarnessEmptyAndLogFlows(HarnessChangesBase):
    """Pages with nothing to show, the Safety log, hook detail links and the module browser."""

    def prepare_home(self):
        if self._testMethodName != "test_the_safety_log_filters_and_opens_a_hook_in_sources":
            return
        now = datetime.datetime.now(datetime.timezone.utc)
        rows = [decision(now - datetime.timedelta(hours=3), "grade-bash", "deny",
                         session_id="e2e-refused", input="rm -rf e2e-target"),
                decision(now - datetime.timedelta(hours=2), "grade-bash", "ask",
                         session_id="e2e-asked", input="git push e2e"),
                decision(now - datetime.timedelta(hours=1), "allow-readonly-bash", "allow",
                         session_id="e2e-allowed", input="ls e2e")]
        log = periods.state_dir(self.home) / "decisions.jsonl"
        log.parent.mkdir(parents=True, exist_ok=True)
        log.write_text("".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8")

    def test_pages_with_nothing_to_show_say_so(self):
        self.open("#/harness/roles")
        for surface, title, noun in (("roles", "Roles", "role"), ("workflows", "Workflows", "workflow"),
                                     ("skills", "Skills", "skill")):
            with self.subTest(page=title):
                self.js("location.hash = %s" % json.dumps("#/harness/" + surface))
                self.wait("%s === 'Efficacy'" % _selected_tab(title), title + " did not open")
                self.wait_text("No measurement periods yet", title + " showed no empty state")
                self.wait_text("Each %s gets a row once a session has run under its setting." % noun)
        self.js("location.hash = '#/harness/hooks?tab=log'")
        self.wait_text("Nothing blocked or warned", "the empty Safety log said nothing")
        self.assertTrue(self.has("No hook refused, asked about or warned on an action in the recent log."))
        self.wait_text("No activity matches")

        self.js("location.hash = '#/harness/hooks/no-such-hook'")
        self.wait_text("No such hook", "an unknown hook showed no not-found state")
        self.assertTrue(self.has("No hook is named no-such-hook."))
        self.follow_link("Back to Hooks")
        self.wait("location.hash === '#/harness/hooks'", "Back to Hooks did not open Hooks")

        self.js("location.hash = '#/changes'")
        self.wait_text("Nothing waiting", "Changes showed no empty inbox")
        self.wait_text("Nothing has been applied yet")
        self.js("location.hash = '#/changes?draft=gone-e2e'")
        self.wait_text("No draft named gone-e2e", "a missing draft showed no not-found state")
        self.assertTrue(self.has("It may have been discarded. Pick another draft above."))

    def test_the_safety_log_filters_and_opens_a_hook_in_sources(self):
        self.open("#/harness/hooks?tab=log")
        table = "document.querySelector('table[aria-label=\"Safety log, worst first\"]')"
        self.wait(table + " != null", "the Safety log listed nothing", seconds=60)
        outcomes = self.js("[...%s.querySelectorAll('tbody tr')].map(row => row.dataset.outcome)" % table)
        self.assertEqual(outcomes, ["refused", "confirmation-required"], "not worst first, or an allow was listed")
        entries = "[...document.querySelectorAll('article.activity-row')]"
        self.wait(entries + ".length === 3", "the activity list did not show all three decisions",
                  seconds=60)

        self.choose_aria("Filter by outcome", "Allowed")
        self.click("Apply filters")
        self.wait(entries + ".length === 1 && " + entries + "[0].textContent.includes('e2e-allowed')",
                  "the outcome filter did not narrow to the allowed decision", seconds=60)
        self.click("Clear")
        self.wait(entries + ".length === 3", "Clear did not bring every entry back", seconds=60)
        self.assertEqual(self.js("document.querySelector('input[aria-label=\"Filter by outcome\"]').value"), "")

        self.type_aria("Filter by session", "no-such-session")
        self.click("Apply filters")
        self.wait_text("No activity matches", "a filter matching nothing showed no empty state")
        self.click("Clear")
        self.wait(entries + ".length === 3", "Clear did not bring every entry back", seconds=60)

        self.type_aria("Filter by hook", "hooks/grade-bash")
        self.click("Apply filters")
        self.wait(entries + ".length === 2", "the hook filter did not narrow to grade-bash", seconds=60)
        self.follow_link("Open hooks/grade-bash in Sources")
        self.wait("location.hash.startsWith('#/harness/sources/modules')",
                  "the module link did not open the module browser")
        self.wait("document.querySelector('input[aria-label=\"Search modules\"]')?.value"
                  " === 'policy/hooks/grade-bash.py'", "the module browser did not search the module",
                  seconds=60)
        self.wait("[...document.querySelectorAll('.library-module-name')].map(n => n.textContent)"
                  ".includes('grade-bash')", "the module browser did not show grade-bash", seconds=120)

    def test_a_hook_detail_links_to_its_draft_settings_and_back(self):
        self.open("#/harness/hooks/grade-bash")
        self.wait("document.querySelector('h1')?.textContent === 'Command grader'",
                  "the hook detail did not open", seconds=60)
        self.wait_text("No decisions in this window", "a quiet hook showed no empty state")
        self.follow_link("Change in a draft")
        self.wait("location.hash === '#/harness/hooks?tab=settings'", "the link did not open Settings")
        self.wait("%s === 'Settings'" % _selected_tab("Hooks"), "Hooks Settings was not selected")
        self.js("history.back()")
        self.wait("document.querySelector('h1')?.textContent === 'Command grader'",
                  "back did not return to the detail", seconds=60)
        self.js("document.querySelector('nav[aria-label=Breadcrumb] a').click()")
        self.wait("location.hash === '#/harness/hooks'", "the breadcrumb did not open Hooks")

    def test_the_module_browser_filters_and_offers_test_this_rule(self):
        self.open("#/harness/sources/modules")
        modules = "document.querySelectorAll('.library-module')"
        self.wait(modules + ".length > 0", "the module browser listed nothing", seconds=120)
        self.choose_aria("Filter by kind", "rules")
        # Nonempty first: every() holds for an empty list, which would pass a filter hiding all.
        self.wait("%s.length > 0 && [...%s].every(m => m.closest('[aria-label]')"
                  "?.getAttribute('aria-label') === 'rules modules')"
                  % (modules, modules), "the kind filter left another kind listed, or none")
        self.type_aria("Search modules", "no-module-matches-this")
        self.wait_text("No modules match", "a search matching nothing showed no empty state")
        self.type_aria("Search modules", RULE)
        module = ("[...document.querySelectorAll('.library-module')].find(d =>"
                  " d.querySelector('.library-module-name')?.textContent === %s)" % json.dumps(RULE))
        self.wait(module + " != null", "the search did not find " + RULE)
        self.js(module + ".querySelector('summary').click()")
        self.wait(module + ".open === true", "the module did not open")
        test = ("[...%s.querySelectorAll('button')].find(b => b.textContent.trim() === 'Test this rule')"
                % module)
        self.wait(test + " != null", "the rule offered no Test this rule", seconds=60)
        self.js(test + ".click()")
        preview = ("[...%s.querySelectorAll('button')].find(b => b.textContent.trim() === 'Preview spend')"
                   % module)
        self.wait(preview + " != null", "Test this rule opened no form")
        # Nothing can be previewed, let alone spent, until a target is named.
        self.assertTrue(self.js(preview + ".disabled"))
        self.assertFalse(self.js("__has('Confirm and spend up to')"))

        self.follow_link("Rule health")
        self.wait("location.hash === '#/harness/rules'", "Rule health did not open Rules")


class ChangesFlows(HarnessChangesBase):
    """Changes: drafts made, chosen and loaded; a draft's test planned; apply and rollback refused."""

    def test_create_choose_and_load_drafts_and_refuse_bad_names(self):
        other = self.create_draft("e2e-other-")
        name = draft_support.draft_name("e2e-new-")
        self.discard_after(name)
        self.open("#/changes")
        self.wait(self.waiting_card(other) + " != null", "Changes did not list " + other, seconds=60)
        self.assertFalse(self.js("__buttonReady('Create draft')"))
        self.type_into("New draft name", "-starts-badly")
        self.click("Create draft")
        self.wait_text("Use letters, numbers, dots, underscores and hyphens, starting with a "
                       "letter or number.")
        self.type_into("New draft name", other)
        self.click("Create draft")
        self.wait_text("A draft named %s already exists; pick it instead." % other)
        self.assertEqual(self.draft_names(), [other])

        self.type_into("New draft name", name)
        self.click("Create draft")
        self.wait("location.hash === %s" % json.dumps("#/changes?draft=" + name),
                  "creating the draft did not select it", seconds=120)
        self.wait("document.getElementById('change-detail-title')?.textContent === %s"
                  % json.dumps(name), "the new draft did not open", seconds=60)
        self.wait(self.waiting_card(name) + " != null", "the new draft was not listed")
        self.assertIn("From you", self.js(self.waiting_card(name) + ".textContent"))
        self.assertTrue(self.js("__button(%s)?.getAttribute('aria-pressed') === 'true'"
                                % json.dumps("Showing " + name)))

        self.choose_option("Draft", "%s (drafted)" % other)
        self.wait("location.hash === %s" % json.dumps("#/changes?draft=" + other),
                  "choosing a draft did not select it")
        self.wait("document.getElementById('change-detail-title')?.textContent === %s"
                  % json.dumps(other), "the chosen draft did not open", seconds=60)
        self.click("Open " + name)
        self.wait("document.getElementById('change-detail-title')?.textContent === %s"
                  % json.dumps(name), "Open did not show the draft", seconds=60)

        self.type_into("Draft name", "no-such-draft-e2e")
        self.click("Load draft")
        self.wait_text("draft does not exist: no-such-draft-e2e", "loading a missing draft said nothing")
        self.type_into("Draft name", name)
        self.click("Load draft")
        self.wait_text("Selection controls are ready.", "loading the draft did not open its editor",
                       seconds=120)

    def test_an_empty_draft_reviews_as_refused_and_has_nothing_to_test(self):
        draft = self.create_draft("e2e-empty-")
        live_before = self.config_path.read_bytes()
        self.open_in_changes(draft)
        self.click("Review draft", seconds=60)
        self.wait_text("Apply is refused. Nothing has been applied.", "the review did not refuse",
                       seconds=240)
        panel = self.apply_panel()
        self.assertIn("nothing-to-apply", panel)
        self.assertIn("the live harness already matches this draft", panel)
        self.assertIsNone(self.js("__button(%s)" % json.dumps("Apply " + draft)))

        self.wait("[...document.querySelectorAll('h2')].some(h => h.textContent === 'Test this draft')",
                  "the draft test panel did not mount", seconds=60)
        self.choose_option("Tasks", self.options("Tasks")[0])
        self.click("Check power and spend")
        self.wait_text("This draft has no checkpoint beyond its base yet, so there is nothing to test.",
                       "planning an empty draft was not refused", seconds=60)
        self.assertFalse(self.js("__buttonReady('Confirm and test')"))
        self.assertEqual(self.config_path.read_bytes(), live_before)

    def test_a_draft_test_checks_its_fields_and_caps_and_never_starts(self):
        draft = self.try_without()
        self.open_in_changes(draft)
        self.wait("[...document.querySelectorAll('h2')].some(h => h.textContent === 'Test this draft')",
                  "the draft test panel did not mount", seconds=60)
        self.wait_text("No tests of this draft yet.", "the verdicts route did not answer")
        self.assertTrue(self.has("Choose at least one task."))
        self.assertFalse(self.js("__buttonReady('Check power and spend')"))

        self.choose_option("Tasks", self.options("Tasks")[0])
        self.wait("!__has('Choose at least one task.')", "the task was not chosen")
        self.type_into("Per-run budget (USD)", "nothing")
        self.wait_text("Per-run budget must be a positive dollar amount.")
        self.assertFalse(self.js("__buttonReady('Check power and spend')"))

        self.type_into("Per-run budget (USD)", "30")
        self.wait("!__has('Per-run budget must be a positive dollar amount.')", "the budget was not taken")
        self.click("Check power and spend")
        refusal = ("[...document.querySelectorAll('[aria-live=polite]')].map(e => e.textContent)"
                   ".find(text => text.includes('refused')) || ''")
        self.wait(refusal, "a per-run budget over the cap was not refused", seconds=60)
        self.assertFalse(self.has("Spend guard"))
        refused = self.js(refusal)

        self.type_into("Per-run budget (USD)", "2")
        self.click("Check power and spend")
        self.wait_text("Power and spend are ready. Nothing has started.", "the plan was not made",
                       seconds=120)
        self.assertTrue(self.has("Spend guard"))
        self.assertTrue(self.has("Enough trials") or self.has("Too few trials"))
        self.assertTrue(self.js("__buttonReady('Confirm and test')"))
        # An edit after the plan drops it, so a confirmation never covers other fields.
        self.type_into("Whole test cap (USD)", "25")
        self.wait("!__has('Spend guard')", "an edit kept the stale plan")
        self.assertFalse(self.js("__buttonReady('Confirm and test')"))
        self.assertEqual([item for item in self.cli_json("runs", "history").get("items", [])
                          if item.get("suite_id") == "live-replay"], [], "planning started a replay")
        # The refusal must say what to fix: the per-run budget is over the whole test's cap.
        self.assertRegex(refused, "(?i)cap", "the refusal did not name the cap")

    def test_apply_waits_for_the_typed_name_and_refuses_a_wrong_one(self):
        draft = self.try_without()
        live_before = self.config_path.read_bytes()
        self.open_in_changes(draft)
        self.review_passes()
        blocker = "Type %s to confirm." % draft
        self.assertTrue(self.apply_button_blocked(draft))
        self.assertIn(blocker, self.apply_panel())
        for typed in ("", draft + "x"):
            with self.subTest(typed=typed):
                self.type_into("Confirm the draft to apply", typed)
                self.js("__click(%s)" % json.dumps("Apply " + draft))
                time.sleep(1)
                self.assertTrue(self.apply_button_blocked(draft))
                self.assertIn(blocker, self.apply_panel())
                self.assertNotIn("under the sync lock", self.apply_panel())
        self.assertEqual(self.config_path.read_bytes(), live_before)
        self.assertEqual(self.history(), [])
        # The route refuses the same as the page, whatever reaches it.
        revision = self.revision(draft)
        self.assertEqual(self.api("POST", "/api/configure/apply",
                                  {"draft": draft, "revision": revision, "confirm": draft + "x"}),
                         (400, {"error": "confirmation_required"}))
        self.assertEqual(self.api("POST", "/api/configure/apply",
                                  {"draft": draft, "revision": revision, "confirm": ""}),
                         (400, {"error": "invalid_request"}))
        self.assertEqual(self.config_path.read_bytes(), live_before)
        self.assertEqual(self.history(), [])

    def test_apply_is_refused_while_another_operation_holds_the_sync_lock(self):
        draft = self.try_without()
        live_before = self.config_path.read_bytes()
        self.open_in_changes(draft)
        self.review_passes()
        self.type_into("Confirm the draft to apply", draft)
        with self.held_sync_lock():
            self.click("Apply " + draft)
            self.wait_text("Not applied: %s (pid " % HELD, "the held lock did not refuse the apply",
                           seconds=240)
        self.assertIn("holds the sync lock. Nothing changed.", self.apply_panel())
        self.assertEqual(self.config_path.read_bytes(), live_before)
        self.assertEqual(self.history(), [])

    def test_rollback_refusals_then_a_rollback_then_its_repeat(self):
        draft = self.try_without()
        live_before = self.config_path.read_bytes()
        apply_id = self.apply_from_cli(draft)
        applied = self.config_path.read_bytes()
        self.assertNotEqual(applied, live_before)
        self.open("#/changes")
        history = ("document.querySelector('section[aria-labelledby=changes-history-title]')"
                   "?.querySelector('table')")
        self.wait("(%s)?.textContent.includes(%s)" % (history, json.dumps("Applied " + draft)),
                  "history did not list the apply", seconds=60)
        self.click("Roll back…")
        self.click("Preview rollback", seconds=60)
        self.wait_text("Preview ready. Nothing has changed.", "the preview did not finish", seconds=60)
        blocker = "Type %s to confirm." % draft
        roll = "__button(%s)" % json.dumps("Roll back " + draft)
        for typed in ("", "not-" + draft):
            with self.subTest(typed=typed):
                self.type_into("Confirm the applied draft to roll back", typed)
                self.js(roll + ".click()")
                time.sleep(1)
                self.assertEqual(self.js(roll + ".getAttribute('aria-disabled')"), "true")
                self.assertTrue(self.has(blocker))
        self.assertEqual(self.config_path.read_bytes(), applied)
        status, refused = self.api("POST", "/api/configure/apply/rollback",
                                   {"apply_id": apply_id, "confirm": "not-" + draft})
        self.assertEqual((status, refused["status"], refused["error_code"]),
                         (200, "refused", "confirmation-mismatch"), refused)
        self.assertEqual(self.config_path.read_bytes(), applied)

        self.type_into("Confirm the applied draft to roll back", draft)
        with self.held_sync_lock():
            self.click("Roll back " + draft)
            self.wait_text("Not rolled back: %s (pid " % HELD, "the held lock did not refuse",
                           seconds=240)
        self.assertTrue(self.has("holds the sync lock. Nothing changed."))
        self.assertEqual(self.config_path.read_bytes(), applied)
        self.click("Dismiss rollback result")
        self.wait("!__has('Not rolled back')", "Dismiss left the result")

        # A finished attempt closes its panel; the next one starts from a fresh preview.
        self.click("Roll back…")
        self.click("Preview rollback", seconds=60)
        self.wait_text("Preview ready. Nothing has changed.", "the preview did not finish", seconds=60)
        self.type_into("Confirm the applied draft to roll back", draft)
        self.click("Roll back " + draft)
        self.wait_text("Rolled back. The doctor checks", "the rollback did not finish", seconds=240)
        self.assertEqual(self.config_path.read_bytes(), live_before,
                         "rollback did not restore live byte for byte")
        self.wait("(%s)?.textContent.includes('Rolled back')" % history,
                  "history did not list the rollback", seconds=60)

        # The original apply is reversed already: a second rollback of it is refused.
        apply_row = ("[...(%s)?.querySelectorAll('tbody tr')].find(row => row.textContent.includes(%s))"
                     % (history, json.dumps("Applied " + draft)))
        self.click("Dismiss rollback result")
        self.js("[...%s.querySelectorAll('button')].find(b => b.textContent.trim() === 'Roll back…').click()"
                % apply_row)
        self.click("Preview rollback", seconds=60)
        self.wait_text("Rollback is refused. Nothing has changed.", "the repeat was not refused",
                       seconds=60)
        self.assertTrue(self.has("already-rolled-back"))
        self.assertIsNone(self.js(roll))
        self.assertEqual(self.config_path.read_bytes(), live_before)
        self.click("Hide")
        self.wait("__button('Preview rollback') === undefined", "Hide left the rollback panel")

    def test_a_draft_made_from_the_cli_appears_in_changes(self):
        self.open("#/changes")
        self.wait_text("Nothing waiting", "Changes did not load", seconds=60)
        name = self.create_draft("e2e-cli-")
        # docs/studio.md: pages refresh within two seconds of a change made from the CLI.
        self.wait(self.waiting_card(name) + " != null",
                  "a draft made from the CLI did not appear without a reload", seconds=20)


class PresenceRefusedFlows(HarnessChangesBase):
    """A Studio served with no person at the Mac: apply and rollback refuse, nothing changes."""

    def prepare_home(self):
        # The CLI keeps its confirmed launcher; the Studio it starts runs the plain CLI, whose
        # children find presence switched off (`isolation.stub_presence`) and refuse.
        self.confirmed = list(self.present)
        self.present = [sys.executable, str(self.checkout.cli)]

    def confirmed_cli(self, *args: str) -> dict:
        done = subprocess.run([*self.confirmed, *args, "--json"], cwd=str(self.checkout.root),
                              env=self.env, capture_output=True, text=True, timeout=600)
        self.assertEqual(done.returncode, 0, done.stderr or done.stdout)
        return json.loads(done.stdout)

    def test_apply_and_rollback_are_refused_without_a_person_at_the_mac(self):
        draft = self.try_without()
        live_before = self.config_path.read_bytes()
        self.open_in_changes(draft)
        self.review_passes()
        self.type_into("Confirm the draft to apply", draft)
        self.click("Apply " + draft)
        self.wait_text("Not applied. Nothing changed.", "the apply was not refused", seconds=240)
        self.assertIn("needs a person's confirmation at this Mac", self.apply_panel())
        self.assertEqual(self.config_path.read_bytes(), live_before)
        self.assertEqual(self.history(), [])

        applied = self.confirmed_cli("draft", "apply", draft, "--revision", self.revision(draft))
        self.assertEqual(applied["status"], "applied", applied)
        after_apply = self.config_path.read_bytes()
        # A fresh document, as a person reopening the Studio has.
        self.devtools.call("Page.navigate", {"url": "about:blank"})
        self.wait("location.href === 'about:blank'", "the blank page did not load")
        self.open("#/changes")
        row = ("[...(document.querySelector('section[aria-labelledby=changes-history-title]')"
               "?.querySelectorAll('tbody tr') ?? [])].find(row => row.textContent.includes(%s))"
               % json.dumps("Applied " + draft))
        undo = "%s?.querySelector('button')" % row
        try:
            self.wait("%s?.textContent.trim() === 'Roll back…'" % undo,
                      "history offered no rollback of the apply made from the CLI", seconds=60)
        except AssertionError as failure:
            raise AssertionError("%s\nrow: %s\nhistory route: %s" % (
                failure, self.js("%s?.innerText" % row), self.history())) from None
        self.js(undo + ".click()")
        self.click("Preview rollback", seconds=60)
        self.wait_text("Preview ready. Nothing has changed.", "the preview did not finish", seconds=60)
        self.type_into("Confirm the applied draft to roll back", draft)
        self.click("Roll back " + draft)
        self.wait_text("Not rolled back. Nothing changed.", "the rollback was not refused", seconds=240)
        self.assertTrue(self.has("needs a person's confirmation at this Mac"))
        self.assertEqual(self.config_path.read_bytes(), after_apply)
        self.assertEqual([entry["kind"] for entry in self.history()], ["apply"])


class OpenItemFlows(HarnessChangesBase):
    """The paths the first pass left open: paging the activity log, the module browser's root,
    state and cost filters, pre-registering a draft test, and a rollback from the draft's panel."""

    PAGED = 30  # more than the 25 the activity log reads per page
    TASKS = 6  # enough that a 15% change is detectable within 20 trials, so it can be registered
    WIDE_PACK = "wide-pack"

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        from test_replay_pack import make_pack, task_spec

        # The shared fixture pack has two tasks, too few to register any test the evidence
        # standard allows; a second pack beside it holds more.
        make_pack(cls.checkout.pack.parent / cls.WIDE_PACK, name=cls.WIDE_PACK,
                  tasks=[task_spec("e2e-task-%d" % index) for index in range(cls.TASKS)])

    def prepare_home(self):
        name = self._testMethodName
        if name == "test_the_activity_log_loads_older_entries_to_its_end":
            now = datetime.datetime.now(datetime.timezone.utc)
            rows = [decision(now - datetime.timedelta(minutes=10 * index), "grade-bash", "deny",
                             session_id="e2e-page-%02d" % index, input="rm e2e-%02d" % index)
                    for index in range(self.PAGED)]
            log = periods.state_dir(self.home) / "decisions.jsonl"
            log.parent.mkdir(parents=True, exist_ok=True)
            log.write_text("".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8")
        if name == "test_the_module_browser_filters_by_root_state_and_cost":
            root = support.write_library(self.home / PERSONAL_ROOT, 2)
            config = json.loads(self.config_path.read_text(encoding="utf-8"))
            config["primitive_roots"] = [str(root)]
            config.setdefault("rules", {})[RULE] = "off"
            self.config_path.write_text(json.dumps(config, indent=2) + "\n", encoding="utf-8")

    def aria_options(self, label: str):
        field = "document.querySelector('input[aria-label=%s]')" % json.dumps(label)
        self.js("(input => input.getAttribute('aria-expanded') === 'true' || input.click())(%s)" % field)
        listbox = "document.getElementById(%s.getAttribute('aria-controls'))" % field
        self.wait("(%s)?.querySelector('[role=option]') != null" % listbox, label + " listed no options")
        return self.js("[...%s.querySelectorAll('[role=option]')].map(item => item.textContent.trim())"
                       % listbox)

    def clear_aria(self, label: str) -> None:
        """Press the clear control of the Mantine select whose input is named ``label``."""
        self.js("document.querySelector('input[aria-label=%s]').closest('.mantine-InputWrapper-root,"
                " .mantine-Select-root, div').parentElement.querySelector('button, [data-combobox-clear]')"
                "?.click()" % json.dumps(label))

    def test_the_activity_log_loads_older_entries_to_its_end(self):
        self.open("#/harness/hooks?tab=log")
        entries = "document.querySelectorAll('article.activity-row').length"
        self.wait(entries + " === 25", "the first page did not hold 25 entries", seconds=60)
        sessions = ("[...new Set([...document.querySelectorAll('article.activity-row dd code')]"
                    ".map(code => code.textContent).filter(text => text.startsWith('e2e-page-')))]")
        first = self.js(sessions)
        self.assertEqual(len(first), 25, first)
        self.click("Load older entries")
        self.wait(entries + " === %d" % self.PAGED, "the older entries did not load", seconds=60)
        self.assertEqual(sorted(self.js(sessions)),
                         ["e2e-page-%02d" % index for index in range(self.PAGED)],
                         "the pages together did not hold every entry once")
        # Everything is loaded: no continuation is offered any more.
        self.wait("__button('Load older entries') === undefined && __button('Search older activity')"
                  " === undefined", "the log still offered older entries at its end")

    def test_the_module_browser_filters_by_root_state_and_cost(self):
        self.open("#/harness/sources/modules")
        modules = "document.querySelectorAll('.library-module')"
        self.wait(modules + ".length > 0", "the module browser listed nothing", seconds=120)
        total = self.js(modules + ".length")
        names = "[...document.querySelectorAll('.library-module-name')].map(n => n.textContent)"

        status, library = self.api("GET", "/api/library")
        self.assertEqual(status, 200)
        mine = [m for m in library["modules"]
                if m["root"]["path"].startswith(str(self.home / PERSONAL_ROOT))]
        label = {m["root"]["label"] for m in mine}
        self.assertEqual(len(label), 1, label)
        label = label.pop()
        self.assertIn(label, self.aria_options("Filter by root"))
        self.choose_aria("Filter by root", label)
        self.wait("JSON.stringify(%s.sort()) === %s" % (names, json.dumps(json.dumps(
            sorted(m["name"] for m in mine), separators=(",", ":")))),
                  "the root filter did not narrow to its modules")
        self.assertLess(len(mine), total)

        self.choose_aria("Filter by state", "off")
        self.wait_text("No modules match", "a root and state with nothing in common showed no empty state")
        self.assertTrue(self.has("Clear a filter to widen the result."))
        self.clear_aria("Filter by root")
        self.wait(names + ".includes(%s) && %s.length < %d" % (json.dumps(RULE), modules, total),
                  "the state filter alone did not narrow to the switched-off rule", seconds=30)
        self.assertTrue(self.js("[...document.querySelectorAll('.library-module-state')]"
                                ".every(state => state.textContent.includes('off'))"))
        self.clear_aria("Filter by state")
        self.wait(modules + ".length === %d" % total, "clearing the filters did not widen the list")

        # The 100-999 band, because no module in this fixture reaches 1,000 tokens: that band
        # empties the list, and an empty list passed a check that only counted and compared.
        # The expected modules come from the library route, and must be nonempty.
        banded = sorted(m["name"] for m in library["modules"]
                        if 100 <= m["context_cost"]["tokens"] < 1000)
        self.assertTrue(banded, "the fixture has no module of 100-999 tokens to filter for")
        self.choose_aria("Filter by cost", "100\u2013999")
        self.wait("JSON.stringify(%s.sort()) === %s" % (names, json.dumps(json.dumps(
            banded, separators=(",", ":")))), "the cost filter did not keep exactly its band")
        self.assertLess(len(banded), total)
        tokens = self.js("[...document.querySelectorAll('.library-module .mantine-Badge-root')]"
                         ".map(b => b.textContent).filter(text => text.endsWith(' tokens'))"
                         ".map(text => Number(text.replace(/[^0-9]/g, '')))")
        self.assertEqual(len(tokens), len(banded), tokens)
        self.assertTrue(all(100 <= value < 1000 for value in tokens), tokens)
        self.type_aria("Search modules", "fixture-rule")
        self.wait_text("No modules match", "a cost and search with nothing in common showed no empty state")

    def test_pre_register_a_draft_test_without_starting_it(self):
        draft = self.try_without()
        self.open_in_changes(draft)
        self.wait("[...document.querySelectorAll('h2')].some(h => h.textContent === 'Test this draft')",
                  "the draft test panel did not mount", seconds=60)
        self.wait_text("No tests of this draft yet.", "the verdicts route did not answer")
        self.js("__labelled('Pre-register this test').click()")
        self.wait_text("No current registration. Check power, then register before you start.")
        self.assertTrue(self.has("Register the test before you start it, or untick pre-register."))
        self.assertFalse(self.js("__buttonReady('Register this test')"))

        # The pack list appears once the replay catalog is read.
        self.wait("[...document.querySelectorAll('label')].some(label =>"
                  " label.textContent.trim().startsWith('Evaluator pack'))",
                  "the draft test offered no evaluator pack", seconds=60)
        packs = [label for label in self.options("Evaluator pack") if self.WIDE_PACK in label]
        self.assertEqual(len(packs), 1, self.options("Evaluator pack"))
        self.choose_option("Evaluator pack", packs[0])
        self.wait("__labelled('Evaluator pack').value === %s" % json.dumps(packs[0]),
                  "the wider pack was not chosen")
        tasks = self.options("Tasks")
        self.assertEqual(len(tasks), self.TASKS, tasks)
        for task in tasks:
            self.choose_option("Tasks", task)
        self.wait("!__has('Choose at least one task.')", "the tasks were not chosen")

        def plan_enough():
            self.click("Check power and spend")
            self.wait_text("Power and spend are ready. Nothing has started.", "the plan was not made",
                           seconds=120)
            if self.has("Too few trials"):
                use = ("[...document.querySelectorAll('button')].find(b =>"
                       " /^Use \\d+ trials per task$/.test(b.textContent.trim()))")
                if self.js(use + " != null"):
                    self.js(use + ".click()")
                else:
                    self.type_into("Trials per task", "20")
                self.click("Check power and spend")
                try:
                    self.wait_text("Enough trials", "no trial count was enough", seconds=120)
                except AssertionError as failure:
                    raise AssertionError("%s\npower: %s" % (failure, self.js(
                        "[...document.querySelectorAll('.mantine-Alert-root')].map(a => a.innerText)"
                        ".join(' | ')"))) from None

        # A coefficient of variation is never registered: the repository's declared one is.
        self.type_into("Coefficient of variation (optional)", "0.5")
        self.wait_text("A registration plans from the repository's declared variance; clear the "
                       "coefficient of variation to register.")
        self.assertFalse(self.js("__buttonReady('Register this test')"))
        self.type_into("Coefficient of variation (optional)", "")

        # Over the evidence standard's 15% the route refuses, and nothing is written.
        self.type_into("Change worth detecting (%)", "20")
        plan_enough()
        self.click("Register this test")
        self.wait_text("The evidence standard caps the change to register at 15%.",
                       "a 20% change was registered", seconds=120)
        status, verdicts = self.api("POST", "/api/configure/test/verdicts", {"draft": draft})
        self.assertEqual((status, verdicts["registrations"]), (200, []))

        self.type_into("Change worth detecting (%)", "15")
        plan_enough()
        self.click("Register this test")
        self.wait_text("Registered. It backs one run and is fixed", "the registration was not made",
                       seconds=180)
        status, verdicts = self.api("POST", "/api/configure/test/verdicts", {"draft": draft})
        self.assertEqual(status, 200, verdicts)
        registered = verdicts["registrations"]
        self.assertEqual(len(registered), 1, registered)
        self.assertEqual((registered[0]["revision"], sorted(registered[0]["tasks"]),
                          registered[0]["effect"], registered[0]["stale"], registered[0]["used_by"]),
                         (self.revision(draft), sorted(tasks), 0.15, False, None), registered[0])
        self.wait_text("Registered checkpoint %s" % self.revision(draft)[:12],
                       "the registration was not listed")
        self.wait("!__has('Register the test before you start it, or untick pre-register.')",
                  "the start stayed blocked after registering")

        plan_enough()
        self.wait_text("Matches the registration", "the plan was not compared with the registration")
        self.assertTrue(self.js("__buttonReady('Confirm and test')"))
        trials = self.js("__labelled('Trials per task').value")
        self.type_into("Trials per task", str(int(trials) + 1))
        self.click("Check power and spend")
        self.wait_text("Differs from the registration", "a changed plan was not marked as deviating",
                       seconds=120)
        self.assertTrue(self.has("It would run exploratory."))
        # Confirm and test is never pressed: it would start a paid replay.
        self.assertEqual([item for item in self.cli_json("runs", "history").get("items", [])
                          if item.get("suite_id") == "live-replay"], [], "registering started a replay")

    def test_roll_back_from_the_drafts_own_panel(self):
        draft = self.try_without()
        live_before = self.config_path.read_bytes()
        self.apply_from_cli(draft)
        applied = self.config_path.read_bytes()
        self.open_in_changes(draft)
        panel = "document.querySelector('section[aria-labelledby=change-rollback-title]')"
        self.wait(panel + " != null", "the applied draft offered no rollback panel", seconds=60)
        self.js("[...%s.querySelectorAll('button')].find(b => b.textContent.trim() === 'Preview rollback')"
                ".click()" % panel)
        self.wait_text("Preview ready. Nothing has changed.", "the preview did not finish", seconds=60)
        roll = "__button(%s)" % json.dumps("Roll back " + draft)
        self.type_into("Confirm the applied draft to roll back", "not-" + draft)
        self.js(roll + ".click()")
        time.sleep(1)
        self.assertEqual(self.js(roll + ".getAttribute('aria-disabled')"), "true")
        self.assertTrue(self.has("Type %s to confirm." % draft))
        self.assertEqual(self.config_path.read_bytes(), applied)

        self.type_into("Confirm the applied draft to roll back", draft)
        self.click("Roll back " + draft)
        self.wait_text("Rolled back. The doctor checks", "the rollback did not finish", seconds=240)
        self.assertTrue(self.has("Rollback of " + draft))
        self.assertEqual(self.config_path.read_bytes(), live_before,
                         "rollback did not restore live byte for byte")
        history = ("document.querySelector('section[aria-labelledby=changes-history-title]')"
                   "?.querySelector('table')")
        self.wait("[...((%s)?.querySelectorAll('tbody tr') ?? [])].some(row =>"
                  " row.textContent.includes('Rolled back') && row.textContent.includes(%s))"
                  % (history, json.dumps(draft)), "history did not list the rollback", seconds=60)
        self.wait(panel + " == null", "the rolled-back draft still offered its rollback panel",
                  seconds=60)
        self.assertEqual([entry["kind"] for entry in self.history()], ["rollback", "apply"])


class PageStateFlows(HarnessChangesBase):
    """What a page says is what is so: the configured stance, a draft's real steps, one editor and
    one set of panels for the open draft, and edits and keyboard focus that are never dropped."""

    def prepare_home(self):
        if self._testMethodName == "test_stances_settings_shows_the_configured_variant":
            config = json.loads(self.config_path.read_text(encoding="utf-8"))
            config.setdefault("stances", {})["voice"] = CONFIGURED_VOICE
            self.config_path.write_text(json.dumps(config, indent=2) + "\n", encoding="utf-8")
            # Configured after the last session, which still ran the variant switched to before it.
            now = datetime.datetime.now(datetime.timezone.utc)
            ledger = periods.state_dir(self.home) / "usage.jsonl"
            ledger.parent.mkdir(parents=True, exist_ok=True)
            ledger.write_text("".join(json.dumps(usage_row(
                now - datetime.timedelta(days=days), voice=voice)) + "\n" for days, voice in
                ((18, "answer-card"), (11, "answer-card"), (3, "concise"), (1, "concise"))),
                encoding="utf-8")

    def press_enter(self, text: str) -> None:
        """Focus the button reading ``text`` and press the real Enter key on it."""
        self.wait("__buttonReady(%s)" % json.dumps(text), "%s never became ready" % text)
        self.js("__button(%s).focus()" % json.dumps(text))
        key = {"key": "Enter", "code": "Enter", "windowsVirtualKeyCode": 13}
        self.devtools.call("Input.dispatchKeyEvent", dict(key, type="keyDown", text="\r"))
        self.devtools.call("Input.dispatchKeyEvent", dict(key, type="keyUp"))

    def wait_focus(self, text: str) -> None:
        self.wait("document.activeElement !== document.body && document.activeElement.id !=="
                  " 'main-content' && document.activeElement.textContent.includes(%s)"
                  % json.dumps(text), "focus did not move to %r" % text, seconds=120)

    def headings(self, text: str) -> int:
        return self.js("[...document.querySelectorAll('h2')].filter(h => h.textContent === %s).length"
                       % json.dumps(text))

    def duplicate_ids(self) -> list:
        return self.js("(ids => ids.filter((id, index) => ids.indexOf(id) !== index))"
                       "([...document.querySelectorAll('[id]')].map(item => item.id))")

    def test_stances_settings_shows_the_configured_variant(self):
        self.open("#/harness/stances?tab=settings")
        self.wait(_row("Stances: settings", "voice") + " != null", "Stances listed no voice",
                  seconds=120)
        voice = self.js(_row("Stances: settings", "voice") + ".textContent")
        self.assertIn(CONFIGURED_VOICE, voice)
        self.assertNotIn("concise", voice)
        self.assertIsNone(self.js(_control("Variant: Voice")), "a variant was editable with no draft")

    def test_an_applied_draft_that_was_never_tested_says_so(self):
        draft = self.try_without()
        self.apply_from_cli(draft)
        self.open_in_changes(draft)
        steps = "document.querySelector('[data-draft=%s] .change-steps')" % json.dumps(draft)
        self.wait("[...%s.querySelectorAll('li[data-reached]')].map(li => li.textContent).join() ==="
                  " 'Drafted,Applied'" % steps, "an untested draft's Tested step read as reached")
        self.assertEqual(self.js("[...%s.children].map(li => li.textContent)" % steps),
                         ["Drafted", "Not tested", "Applied"])
        self.assertEqual(self.js(steps + ".getAttribute('aria-label')"),
                         draft + ": Applied, not tested")

    def test_the_editor_holds_the_open_draft_and_a_discard_clears_the_page(self):
        draft, other = self.create_draft("e2e-gone-"), self.create_draft("e2e-stays-")
        live_before = self.config_path.read_bytes()
        self.open_in_changes(draft)
        self.wait("__labelled('Draft name').value === %s" % json.dumps(draft),
                  "the editor ignored the open draft")
        self.wait_text("Selection controls are ready.", "the editor did not load the open draft",
                       seconds=120)
        self.assertEqual([self.headings(text) for text in
                          ("Test this draft", "Review and apply this draft")], [1, 1])
        self.assertEqual(self.duplicate_ids(), [])

        # Loading another draft by name opens it, so one draft is on the page however it was picked.
        self.type_into("Draft name", other)
        self.click("Load draft")
        self.wait("location.hash === %s" % json.dumps("#/changes?draft=" + other),
                  "loading a draft in the editor did not open it", seconds=60)
        self.wait("document.getElementById('change-detail-title')?.textContent === %s"
                  % json.dumps(other), "the loaded draft's panels did not follow", seconds=60)
        self.assertEqual(self.headings("Test this draft"), 1)
        self.click("Open " + draft)
        self.wait("__labelled('Draft name').value === %s" % json.dumps(draft),
                  "the editor did not follow the open draft")

        stray = drafts.find(self.checkout.root, draft)[0] / "unsaved-note.txt"
        stray.write_text("keep me\n", encoding="utf-8")
        ask, confirm = "Discard %s\u2026" % draft, "Yes, discard " + draft
        self.click(ask)
        self.wait_text("cannot be undone")
        self.click("Keep " + draft)
        self.wait("__button(%s) === undefined" % json.dumps(confirm), "Keep left the confirmation")
        self.assertEqual(self.draft_names(), sorted([draft, other]))

        self.click(ask)
        self.press_enter(confirm)
        self.wait_focus("The draft was not discarded")
        self.assertIn("unsaved-note.txt", self.js("document.activeElement.textContent"))
        self.assertTrue(stray.exists())
        self.assertEqual(self.draft_names(), sorted([draft, other]), "a refused discard discarded")

        stray.unlink()
        self.press_enter(confirm)
        self.wait_focus("Discarded " + draft)
        self.wait("document.querySelector('[data-draft=%s]') === null" % json.dumps(draft),
                  "the discarded draft kept its card", seconds=60)
        self.wait("__labelled('Draft name').value === ''", "the editor kept the discarded draft")
        self.assertEqual([self.headings(text) for text in
                          ("Test this draft", "Review and apply this draft", "Edit module text")],
                         [0, 0, 0])
        self.assertEqual(self.duplicate_ids(), [])
        self.assertEqual(self.draft_names(), [other])
        self.assertEqual(self.config_path.read_bytes(), live_before, "a discard changed live")

    def test_an_unsent_edit_keeps_its_footer_in_view_and_its_draft_across_pages(self):
        draft = self.create_draft("e2e-kept-")
        self.viewport(1280, 800)
        self.open_settings("rules", "Rules", "On: " + RULE, draft)
        self.toggle("On: " + RULE)
        self.wait_text("1 change in draft")
        self.js("window.scrollTo(0, 0)")
        self.wait("(box => box.top >= 0 && box.bottom <= innerHeight)"
                  "(__button('Send to Changes').getBoundingClientRect())",
                  "the unsent change's footer is below the fold")
        self.nav("Hooks")
        self.nav("Rules")
        self.wait("new URLSearchParams(location.hash.split('?')[1]).get('draft') === %s"
                  % json.dumps(draft), "the edit came back without its draft")
        self.wait("document.querySelector('.harness-tabs [role=tablist]').textContent"
                  ".includes('1 change in draft')", "the Settings tab does not say an edit waits")
        self.js("[...document.querySelectorAll('[role=tab]')].find(tab =>"
                " tab.textContent.startsWith('Settings')).click()")
        self.wait(_control("On: " + RULE) + "?.checked === false", "the unsent edit was lost")
        self.send_and_wait_saved(draft)
        self.assertEqual(self.selection(draft)["rules." + RULE], "off")

    def hold_requests(self, path: str) -> None:
        """Hold the page's next answers from ``path`` until ``__release()``."""
        self.js("""(() => {
          const original = globalThis.__fetch ??= globalThis.fetch.bind(globalThis);
          const gate = new Promise(resolve => { globalThis.__release = () => { resolve(); return true; }; });
          globalThis.__held = 0;
          globalThis.fetch = async (input, init) => {
            const response = await original(input, init);
            const url = typeof input === 'string' ? input : input.url;
            if (url.endsWith(%s)) { globalThis.__held += 1; await gate; }
            return response;
          };
          return true;
        })()""" % json.dumps(path))

    def test_a_late_send_leaves_another_drafts_edits_alone(self):
        first, second = self.create_draft("e2e-late-a-"), self.create_draft("e2e-late-b-")
        self.open_settings("rules", "Rules", "On: " + RULE, first)
        self.toggle("On: " + RULE)
        self.wait_text("1 change in draft")
        self.hold_requests("/api/configure/selection/save")
        self.click("Send to Changes")
        self.wait("__held === 1", "the send was not held", seconds=120)

        self.nav("Hooks")
        self.js("location.hash = %s" % json.dumps("#/harness/rules?tab=settings&draft=" + second))
        self.wait(_control("On: " + OTHER_RULE) + " != null", "Rules did not come back", seconds=60)
        self.toggle("On: " + OTHER_RULE)
        self.wait_text("2 changes in draft")
        self.nav("Hooks")
        self.assertEqual(self.js(SETTLED_SENDS), 0)
        self.js("__release()")
        self.wait(SETTLED_SENDS + " === 1", "the released send never settled", seconds=60)
        self.nav("Rules")
        self.wait("new URLSearchParams(location.hash.split('?')[1]).get('draft') === %s"
                  % json.dumps(second), "the late send changed where the edits go")
        self.wait_text("2 changes in draft", "the late send dropped another draft's edit")

    def test_a_late_discard_leaves_the_draft_and_field_in_use_alone(self):
        gone, kept = self.create_draft("e2e-late-gone-"), self.create_draft("e2e-late-kept-")
        self.open_in_changes(gone)
        self.wait_text("Selection controls are ready.", seconds=120)
        self.hold_requests("/api/changes/drafts/discard")
        self.click("Discard %s\u2026" % gone)
        self.click("Yes, discard " + gone)
        self.wait("__held === 1", "the discard was not held", seconds=120)

        self.click("Open " + kept)
        self.wait("document.getElementById('change-detail-title')?.textContent === %s"
                  % json.dumps(kept), "the other draft did not open", seconds=60)
        self.js("__labelled('New draft name').focus()")
        self.js("__release()")
        self.wait_text("Discarded " + gone, "the discard did not report", seconds=60)
        self.wait("document.querySelector('[data-draft=%s]') === null" % json.dumps(gone),
                  "the discarded draft kept its card", seconds=60)
        self.assertEqual(self.js("location.hash"), "#/changes?draft=" + kept)
        self.assertEqual(self.js("__labelled('Draft name').value"), kept, "the open editor was closed")
        self.assertTrue(self.js("document.activeElement === __labelled('New draft name')"),
                        "the discard took the focus from the field in use")

        # A refusal leaves the focus alone too.
        (drafts.find(self.checkout.root, kept)[0] / "unsaved-note.txt").write_text("x\n", encoding="utf-8")
        self.hold_requests("/api/changes/drafts/discard")
        self.click("Discard %s\u2026" % kept)
        self.click("Yes, discard " + kept)
        self.wait("__held === 1", "the discard was not held", seconds=120)
        self.js("__labelled('New draft name').focus()")
        self.js("__release()")
        self.wait_text("The draft was not discarded")
        self.assertTrue(self.js("document.activeElement === __labelled('New draft name')"),
                        "the refusal took the focus from the field in use")
        (drafts.find(self.checkout.root, kept)[0] / "unsaved-note.txt").unlink()

    def test_a_late_discard_leaves_a_draft_made_since_under_its_name_open(self):
        name, other = self.create_draft("e2e-again-"), self.create_draft("e2e-again-other-")
        self.open_in_changes(name)
        self.wait_text("Selection controls are ready.", seconds=120)
        gone = drafts.find(self.checkout.root, name)[1]["draft_id"]
        self.hold_requests("/api/changes/drafts/discard")
        self.click("Discard %s\u2026" % name)
        self.click("Yes, discard " + name)
        self.wait("__held === 1", "the discard was not held", seconds=120)

        # The name is used again while the answer is out, and creating another draft reads the list.
        status, made = self.api("POST", "/api/changes/drafts/create", {"draft": name, "source": ""})
        self.assertEqual(status, 200, made)
        self.assertNotEqual(made["draft_id"], gone)
        third = other + "-b"
        self.js("__setLabelValue('New draft name', %s)" % json.dumps(third))
        self.click("Create draft")
        self.wait("location.hash === %s" % json.dumps("#/changes?draft=" + third),
                  "the new draft did not open", seconds=120)
        self.discard_after(third)
        self.click("Open " + name)
        opened = "document.getElementById('change-detail-title')?.textContent === %s" % json.dumps(name)
        self.wait(opened, "the draft made since did not open", seconds=60)
        self.wait_text("Selection controls are ready.", seconds=120)
        self.js("__release()")
        self.wait_text("Discarded " + name, "the discard did not report", seconds=60)
        time.sleep(0.5)
        self.assertEqual(self.js("location.hash"), "#/changes?draft=" + name)
        self.assertTrue(self.js(opened), "the late discard closed the draft made since")
        self.assertTrue(self.has("Selection controls are ready."), "the late discard closed its editor")

    def test_sending_from_the_keyboard_moves_focus_to_the_outcome(self):
        self.open_settings("rules", "Rules", "On: " + RULE)
        self.toggle("On: " + RULE)
        self.press_enter("Send to Changes")
        self.wait_focus("1 draft made; nothing live changed.")
        made = self.draft_names()
        self.assertEqual(len(made), 1, made)
        self.discard_after(made[0])

        draft = self.create_draft("e2e-focus-")
        self.js("location.hash = %s" % json.dumps("#/harness/rules?tab=settings&draft=" + draft))
        self.wait_text("Edits save into draft %s." % draft)
        self.toggle("On: " + OTHER_RULE)
        self.press_enter("Send to Changes")
        self.wait_focus("Saved to draft %s." % draft)

        self.js("location.hash = '#/harness/roles?tab=settings'")
        self.wait(_control("Enabled: builder") + " != null", "Roles showed no switch", seconds=120)
        self.toggle("Enabled: builder")
        self.press_enter("Send to Changes")
        self.wait_text("Pick or create a draft above before saving.")
        self.assertNotEqual(self.js("document.activeElement.tagName"), "BODY",
                            "a refused save dropped the focus")


if __name__ == "__main__":
    unittest.main()
