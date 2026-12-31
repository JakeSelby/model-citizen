# SPDX-License-Identifier: MIT
"""The Studio's shell, end to end in headless Chrome: its session boundary, its navigation, and
the Home, Sessions, Routines and Baseline pages, each with its negative paths.

Where ``test_e2e_studio_flows`` proves each page's main flow, this module covers the paths
around it: a browser with no session, a wrong or reused credential, a foreign host and a
state-changing request without the session; every link and control of the frame, deep links
and the browser's own back and forward; each kind of Home queue item and its one action, the
empty queue and the digest; Sessions sorted, filtered, empty and fed a malformed transcript;
a routine's detail, a failing run, a run refused while another holds the lock, and the install
and remove refusals of a home that is not the account's own; and Baseline recorded twice, its
label refusals, and the guided first run left midway and resumed. It also covers where a link
leaves a person: the scroll position, the keyboard focus and the nav. Each negative path asserts
the words the page shows and that nothing changed. The fixture and its seals are described in
``studio_e2e_support``; the module runs only with ``STUDIO_E2E=1``. No test reaches a model
client, the network or the real ``launchctl``.
"""
from __future__ import annotations

import datetime
import json
import os
import subprocess
import time
import unittest
from pathlib import Path
from typing import Iterable, List, Sequence

import studio_e2e_support as support
from harness_core.studio import lifecycle, periods, routines, state_root

FIRST_RUN_DRAFT = "first-run"
# What the server answers a browser it refuses, as Chrome shows a JSON body.
UNAUTHORIZED = '{"error":"unauthorized"}'
REFUSED = '{"error":"request_refused"}'


def _now() -> datetime.datetime:
    return datetime.datetime.now(datetime.timezone.utc)


def _stamp(when: datetime.datetime) -> str:
    return when.strftime("%Y-%m-%dT%H:%M:%S.000Z")


def write_transcript(home: Path, session_id: str, entries: Sequence[dict],
                     age: datetime.timedelta = datetime.timedelta(hours=2),
                     raw_lines: Iterable[str] = ()) -> Path:
    """One Claude Code transcript in ``home``, its first entry ``age`` ago.

    ``entries`` come from ``test_studio_transcripts``, stamped a day before its ``NOW``; each is
    moved so the session starts ``age`` before now, and the file's time is its last entry's.
    """
    from test_studio_transcripts import NOW

    shift = (_now() - age) - (NOW - datetime.timedelta(days=1))
    lines, last = [], None
    for entry in entries:
        moved = periods.parse_ts(entry["timestamp"]) + shift
        last = moved if last is None or moved > last else last
        lines.append(json.dumps(dict(entry, timestamp=_stamp(moved))))
    lines.extend(raw_lines)
    project = home / ".claude" / "projects" / "-e2e-proj"
    project.mkdir(parents=True, exist_ok=True)
    path = project / (session_id + ".jsonl")
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    if last is not None:
        os.utime(str(path), (last.timestamp(), last.timestamp()))
    return path


def calls_session(prefix: str, contexts: Sequence[int]) -> List[dict]:
    """A session of one prompt and one main-thread call per context size, in order."""
    import test_studio_transcripts as tx

    entries: List[dict] = []
    for index, context in enumerate(contexts):
        entries.append(tx.prompt(index * 2))
        entries.append(tx.reply(index * 2 + 1, "%s-m%d" % (prefix, index), input=10,
                                read=context - 10, output=50))
    return entries


# Three sessions two hours old, each first by a different ranking, and one ten days old.
SORT_SESSIONS = {
    "e2e-cost": [300000, 300000],      # highest cost: two calls of 300k
    "e2e-peak": [450000],              # highest peak: one call past 400k
    "e2e-calls": [50000] * 4,          # most calls: four small ones
}
OLD_SESSION = "e2e-old"


def seed_sort_sessions(home: Path) -> None:
    for name, contexts in SORT_SESSIONS.items():
        write_transcript(home, name, calls_session(name, contexts))
    write_transcript(home, OLD_SESSION, calls_session(OLD_SESSION, [20000]),
                     age=datetime.timedelta(days=10))


def seed_routine_run(home: Path, name: str, outcome: str, summary: str,
                     age: datetime.timedelta = datetime.timedelta(minutes=5),
                     run_id: str = "seeded") -> None:
    """One recorded run of routine ``name``, as `routines.run` writes it."""
    started = _now() - age
    stamp = started.isoformat().replace("+00:00", "Z")
    directory = routines.runs_dir(home, name)
    directory.mkdir(parents=True, exist_ok=True)
    record = {"run_id": run_id, "routine": name, "trigger": "scheduled", "started_at": stamp,
              "finished_at": None if outcome == "running" else stamp, "outcome": outcome,
              "summary": summary, "details": {}}
    (directory / ("%s-%s.json" % (started.strftime("%Y%m%dT%H%M%S%fZ"), run_id))).write_text(
        json.dumps(record), encoding="utf-8")


def install_plist(home: Path, name: str, age: datetime.timedelta = datetime.timedelta(0)) -> Path:
    """A launchd agent file for ``name``, as if installed ``age`` ago; nothing is loaded."""
    path = routines.plist_path(home, name)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("<plist/>\n", encoding="utf-8")
    when = (_now() - age).timestamp()
    os.utime(str(path), (when, when))
    return path


def seed_decisions(home: Path, rows: Sequence[dict]) -> None:
    log = periods.state_dir(home) / "decisions.jsonl"
    log.parent.mkdir(parents=True, exist_ok=True)
    log.write_text("".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8")


class ShellE2E(support.StudioE2E):
    """The shared driving helpers, and the seals every test of this module ends with."""

    # URL prefixes a test opened on purpose outside the Studio's origin (a launcher form, a
    # foreign host); every other request must stay on the loopback origin.
    def setUp(self):
        self.opened_elsewhere: List[str] = []
        super().setUp()

    def tearDown(self):
        if hasattr(self, "devtools"):
            self.assert_sealed()
        self.assert_no_model_calls()
        super().tearDown()

    def assert_sealed(self, settle: float = 0.5) -> None:
        """``assert_no_network``, allowing only what the test itself opened elsewhere."""
        if not self.opened_elsewhere:
            self.assert_no_network(settle)
            return
        time.sleep(settle)
        origin = self.started["url"].rstrip("/")
        local = ((origin + "/", "ws" + origin[len("http"):] + "/") + support.LOCAL_SCHEMES
                 + tuple(self.opened_elsewhere))
        urls = self.devtools.requested_urls()
        # As the base seal does: an empty capture proves nothing, so one request must be recorded
        # at the Studio's origin or at an address the test opened on purpose.
        self.assertTrue(any(url.startswith((origin + "/",) + tuple(self.opened_elsewhere))
                            for url in urls),
                        "no request was recorded at all, so the seal saw nothing")
        foreign = sorted({url for url in urls if not url.startswith(local)})
        self.assertEqual(foreign, [], "the tab requested outside the Studio's loopback origin")

    def wait(self, expression, message, seconds=30.0, section=None):
        """``StudioE2E.wait``, naming the address the tab was on when it gave up."""
        try:
            return super().wait(expression, message, seconds, section)
        except AssertionError as failure:
            try:
                where = self.devtools.evaluate("location.href")
            except RuntimeError:
                where = "unknown"
            raise AssertionError("%s\n(the tab was at %s)" % (failure, where)) from None

    # Driving.
    def navigate(self, url: str) -> None:
        """Point the tab at ``url`` without a session or the page helpers, and wait for it."""
        self.devtools.call("Page.enable")
        self.devtools.call("Page.navigate", {"url": url})
        self.wait("document.readyState === 'complete' && location.href.startsWith(%s)"
                  % json.dumps(url.split("#")[0]), "the tab did not load " + url)

    def body(self) -> str:
        return self.js("document.body ? document.body.innerText.trim() : ''")

    def nav(self, label: str) -> None:
        link = ("[...document.querySelectorAll('.nav-link')].find(a => a.textContent === %s)"
                % json.dumps(label))
        self.wait(link + " != null", "the nav has no %s link" % label, seconds=60)
        self.js(link + ".click()")
        self.wait_current(label)

    def wait_current(self, label: str) -> None:
        self.wait("document.querySelector('.nav-link[aria-current=page]')?.textContent === %s"
                  % json.dumps(label), label + " did not become the current page")

    def follow_link(self, text: str, seconds: float = 60.0) -> None:
        anchor = ("[...document.querySelectorAll('a')].find(a => a.textContent.trim() === %s)"
                  % json.dumps(text))
        self.wait(anchor + " != null", "no link reads %r" % text, seconds=seconds)
        self.js(anchor + ".click()")

    def heading(self) -> str:
        return self.js("document.querySelector('main h1')?.textContent ?? ''")

    def wait_heading(self, text: str, seconds: float = 60.0) -> None:
        self.wait("document.querySelector('main h1')?.textContent === %s" % json.dumps(text),
                  "the page heading never read %r" % text, seconds=seconds)

    def drop_session(self) -> None:
        """Forget the session cookie, as a browser that lost it would."""
        self.devtools.call("Network.clearBrowserCookies")

    def restore_session(self) -> None:
        name, value = self.cookie.split("=", 1)
        self.devtools.call("Network.setCookie", {
            "name": name, "value": value, "url": self.started["url"],
            "httpOnly": True, "sameSite": "Strict"})

    def page_fetch(self, expression: str) -> dict:
        """Run ``fetch`` in the page and return ``{status, body}`` once it settles."""
        self.js("globalThis.__fetched = null; (%s).then(async r => { globalThis.__fetched ="
                " { status: r.status, body: await r.text() }; }).catch(e => {"
                " globalThis.__fetched = { status: 0, body: String(e) }; })" % expression)
        return self.wait("globalThis.__fetched", "the page's request never settled")

    def segment(self, text: str) -> None:
        """Pick the segment reading ``text`` in a Mantine SegmentedControl."""
        label = ("[...document.querySelectorAll('.mantine-SegmentedControl-root label')]"
                 ".find(l => l.textContent.trim() === %s)" % json.dumps(text))
        self.wait(label + " != null", "no segment reads %r" % text)
        self.js(label + ".click()")

    def baselines_file(self) -> Path:
        return periods.baselines_path(self.home)


# ------------------------------------------------------------------------------------------
# The session and server boundary.

class SessionBoundary(ShellE2E):
    """What a browser meets at the Studio's door: the launcher form opens a session once, and a
    browser with no session, a wrong one or a foreign host is served nothing."""

    def asset_path(self) -> str:
        index = (self.checkout.root / "studio" / "dist" / "index.html").read_text(encoding="utf-8")
        start = index.index('src="./assets/') + len('src=".')
        return index[start:index.index('"', start)]

    def test_the_launcher_form_opens_a_session_once(self):
        """The form the launcher writes opens the Studio on Home; reused, it is refused."""
        form = lifecycle.prepare_browser(state_root(self.home))
        kept = Path(self.temporary.name) / "kept-form.html"
        kept.write_bytes(form.read_bytes())
        self.opened_elsewhere += [form.as_uri(), kept.as_uri()]
        self.devtools.call("Page.enable")
        self.devtools.call("Page.navigate", {"url": form.as_uri()})
        self.wait("document.querySelector('.studio-frame') !== null",
                  "the launcher form did not open the Studio", seconds=60)
        self.wait("location.hash === '#/home'", "the Studio did not open on Home")
        self.wait_heading("Home")
        self.assertFalse(form.exists(), "the consumed launcher form was left on disk")

        # The same token again, from a browser that holds no session: refused, no shell.
        self.drop_session()
        # Not navigate(): the kept form submits itself while it parses, so the tab may leave the
        # file: address before any poll sees it loaded. The refusal below is the wait.
        self.devtools.call("Page.navigate", {"url": kept.as_uri()})
        self.wait("location.protocol !== 'file:' && document.body"
                  " && document.body.innerText.trim() === %s" % json.dumps(UNAUTHORIZED),
                  "a reused launcher token was not refused", seconds=60)
        self.assertFalse(self.js("document.querySelector('.studio-frame') !== null"))
        self.assertEqual(self.js("document.cookie"), "")

    def test_a_browser_with_no_session_is_served_nothing(self):
        url = self.started["url"]
        self.navigate(url)
        self.assertEqual(self.body(), UNAUTHORIZED)
        self.assertFalse(self.js("document.querySelector('script') !== null"),
                         "the page without a session carried a script")
        self.navigate(url.rstrip("/") + self.asset_path())
        self.assertEqual(self.body(), UNAUTHORIZED, "the bundle was served without a session")
        self.navigate(url.rstrip("/") + "/api/home")
        self.assertEqual(self.body(), UNAUTHORIZED)

    def test_a_wrong_session_cookie_is_served_nothing(self):
        name = self.cookie.split("=", 1)[0]
        self.devtools.call("Network.setCookie", {
            "name": name, "value": "forged-" + "a" * 36, "url": self.started["url"],
            "httpOnly": True, "sameSite": "Strict"})
        self.navigate(self.started["url"] + "#/home")
        self.assertEqual(self.body(), UNAUTHORIZED)
        self.assertFalse(self.js("document.querySelector('.studio-frame') !== null"))

    def test_a_foreign_host_is_refused_even_with_the_session(self):
        """A name other than the one the Studio was started on (DNS rebinding) is refused."""
        port = self.started["port"]
        foreign = "http://localhost:%d/" % port
        self.assertNotEqual(self.record["host"], "localhost:%d" % port)
        name, value = self.cookie.split("=", 1)
        self.devtools.call("Network.setCookie", {"name": name, "value": value, "url": foreign,
                                                 "httpOnly": True, "sameSite": "Strict"})
        self.opened_elsewhere.append(foreign)
        self.navigate(foreign + "#/home")
        self.assertEqual(self.body(), REFUSED)
        self.assertFalse(self.js("document.querySelector('.studio-frame') !== null"))

    def test_a_lost_session_refuses_a_record_and_records_nothing(self):
        """Baseline loaded, then the session is gone: Record baseline says so and writes nothing."""
        self.open("#/baseline")
        self.wait_heading("Start from what you have")
        self.wait("__has('No baseline recorded yet')", "Baseline did not load", seconds=60)
        self.drop_session()
        self.js("__setLabelValue('Label (optional)', 'without a session')")
        self.click("Record baseline")
        alert = "document.querySelector('[role=alert]')?.innerText ?? ''"
        self.wait("(%s).includes('The baseline was not recorded')" % alert,
                  "the refused record showed no alert", seconds=60)
        self.assertIn("no longer signed in to the Studio", self.js(alert))
        self.assertNotIn("unauthorized", self.js(alert))
        self.assertFalse(self.baselines_file().exists(), "a refused record wrote a baseline")
        status, document = self.api("GET", "/api/baseline")
        self.assertEqual((status, document["baselines"]), (200, []))

    def test_a_lost_session_on_home_offers_try_again(self):
        """Home read without the session shows the refusal; Try again with it back reads Home."""
        self.open("#/sessions")
        self.wait_heading("Sessions")
        self.drop_session()
        self.nav("Home")
        self.wait("__has('Home could not be read')", "Home showed no read error", seconds=60)
        self.assertIn("no longer signed in to the Studio",
                      self.js("document.querySelector('main').innerText"))
        self.assertNotIn("unauthorized", self.js("document.querySelector('main').innerText"))
        self.restore_session()
        self.click("Try again")
        self.wait("document.querySelector('.home-digest') !== null || __has('Nothing needs you')"
                  " || document.querySelector('[aria-label=\"Attention queue, most pressing first\"]')",
                  "Try again did not read Home", seconds=180)
        self.assertFalse(self.js("__has('Home could not be read')"))

    def test_a_state_changing_request_without_its_token_or_origin_is_refused(self):
        """From the Studio's own page a POST without the CSRF token is refused; a request from a
        foreign origin is refused even with the token; neither records anything."""
        self.open("#/baseline")
        self.wait_heading("Start from what you have")
        answer = self.page_fetch(
            "fetch('/api/baseline/record', {method: 'POST', credentials: 'same-origin',"
            " headers: {'Content-Type': 'application/json'}, body: JSON.stringify({label: 'x'})})")
        self.assertEqual((answer["status"], answer["body"].strip()), (403, REFUSED))
        # A page on another origin cannot send the session at all (SameSite=Strict); one that
        # had the cookie and the token is still refused on its Origin.
        import http.client
        status, session = self.api("GET", "/api/session")
        self.assertEqual(status, 200)
        connection = http.client.HTTPConnection("127.0.0.1", self.started["port"], timeout=30)
        payload = json.dumps({"label": "foreign"}).encode("utf-8")
        try:
            connection.request("POST", "/api/baseline/record", body=payload, headers={
                "Host": self.record["host"], "Cookie": self.cookie,
                "Origin": "http://attacker.example", "X-Studio-CSRF": session["csrf_token"],
                "Content-Type": "application/json", "Content-Length": str(len(payload))})
            response = connection.getresponse()
            self.assertEqual((response.status, json.loads(response.read())),
                             (403, {"error": "request_refused"}))
        finally:
            connection.close()
        self.assertFalse(self.baselines_file().exists(), "a refused request wrote a baseline")


# ------------------------------------------------------------------------------------------
# Navigation: the side navigation, the header, deep links, history and old addresses.

# Every nav item: its label, its route, and the CLI command the header shows on it.
NAV_ITEMS = (
    ("Home", "#/home", "citizen home"),
    ("Sessions", "#/sessions", "citizen sessions list"),
    ("Rules", "#/harness/rules", "citizen usage --rules"),
    ("Stances", "#/harness/stances", "citizen stances"),
    ("Skills", "#/harness/skills", "citizen harness skills"),
    ("Hooks", "#/harness/hooks", "citizen activity"),
    ("Roles", "#/harness/roles", "citizen usage --by role"),
    ("Workflows", "#/harness/workflows", "citizen usage --by role"),
    ("Sources", "#/harness/sources", "citizen catalog --library"),
    ("Routines", "#/routines", "citizen studio routine list"),
    ("Changes", "#/changes", "citizen draft list"),
    ("Evals", "#/evals", "citizen runs history"),
    ("Baseline", "#/baseline", "citizen baseline show"),
)


class ShellNavigation(ShellE2E):
    def test_every_navigation_item_opens_its_page_with_its_title_and_command(self):
        self.open("#/routines")
        self.wait_current("Routines")
        labels = self.js("[...document.querySelectorAll('.nav-link')].map(a => a.textContent)")
        self.assertEqual(labels, [label for label, _route, _command in NAV_ITEMS])
        for label, route, command in NAV_ITEMS:
            with self.subTest(item=label):
                self.nav(label)
                self.wait("location.hash === %s" % json.dumps(route),
                          "%s did not open %s" % (label, route))
                self.wait("document.querySelector('.header-page')?.textContent === %s"
                          % json.dumps(label), "the header did not name " + label)
                self.assertEqual(self.js("document.querySelector('header code.page-command').textContent"),
                                 command)
                self.assertEqual(self.js("document.title"), "%s · Model Citizen Studio" % label)
                self.assertEqual(self.js("document.querySelectorAll('.nav-link[aria-current=page]').length"), 1)
                self.wait("document.querySelector('main h1') !== null", label + " rendered no heading",
                          seconds=60)
        # The brand goes Home from anywhere.
        self.js("document.querySelector('a.brand').click()")
        self.wait("location.hash === '#/home'", "the brand did not open Home")
        self.wait_current("Home")

    def test_the_drafts_button_opens_changes_at_its_drafts(self):
        self.open("#/sessions")
        self.wait_heading("Sessions")
        self.js("[...document.querySelectorAll('header a')].find(a => a.textContent === 'Drafts').click()")
        self.wait("location.hash === '#/changes#drafts'", "Drafts did not open Changes at its drafts")
        self.wait_current("Changes")
        self.assertEqual(self.js("document.querySelector('header code.page-command').textContent"),
                         "citizen draft list")

    def test_the_theme_switch_applies_and_persists_across_a_reload(self):
        self.open("#/home")
        picker = "document.querySelector('select[aria-label=\"Color theme\"]')"
        self.wait(picker + " && !%s.disabled" % picker, "the theme picker never became ready")
        self.assertEqual(self.js("[...%s.options].map(o => o.textContent)" % picker),
                         ["System theme", "Light theme", "Dark theme"])
        for value in ("dark", "light"):
            with self.subTest(theme=value):
                # The prototype's setter, as a user's pick does, so React sees the change.
                self.js("(s => { Object.getOwnPropertyDescriptor(HTMLSelectElement.prototype, 'value')"
                        ".set.call(s, %s); s.dispatchEvent(new Event('change', {bubbles: true})); })(%s)"
                        % (json.dumps(value), picker))
                self.wait("document.documentElement.dataset.mantineColorScheme === %s" % json.dumps(value),
                          "the page did not switch to " + value)
                deadline = time.monotonic() + 30
                saved = None
                while time.monotonic() < deadline:
                    status, saved = self.api("GET", "/api/ui/preferences")
                    if saved.get("color_scheme") == value:
                        break
                    time.sleep(0.2)
                self.assertEqual(saved["color_scheme"], value, "the choice was not saved")
        # A reload reads the saved choice back. Each poll must read the new document: the old one
        # already shows light, so a read of it would pass without observing the reload.
        before = self.js("performance.timeOrigin")
        self.devtools.call("Page.reload")
        self.wait("performance.timeOrigin !== %r" % before, "the tab did not reload", seconds=60)
        self.wait("document.querySelector('.studio-frame') !== null", "the reload lost the shell")
        self.wait("%s && !%s.disabled && %s.value === 'light'" % (picker, picker, picker),
                  "the reload did not keep the light theme")
        self.assertEqual(self.js("document.documentElement.dataset.mantineColorScheme"), "light")

    def test_pause_queues_live_updates_and_resume_releases_them(self):
        self.open("#/home")
        live = "document.querySelector('.workspace-tools .mantine-Badge-root')?.textContent"
        self.wait("%s === 'Live'" % live, "the live-updates badge never read Live", seconds=60)
        self.click("Pause")
        self.wait("__button('Resume') != null", "Pause did not offer Resume")
        # A live configuration change while paused is queued, not applied.
        config = json.loads(self.config_path.read_text(encoding="utf-8"))
        config.setdefault("identity", {})["name"] = "Queued While Paused"
        self.config_path.write_text(json.dumps(config, indent=2) + "\n", encoding="utf-8")
        self.wait("/^\\d+ queued$/.test([...document.querySelectorAll('.workspace-tools [aria-live]')]"
                  ".map(e => e.textContent).join(''))", "the paused change was not counted as queued",
                  seconds=60)
        self.click("Resume")
        self.wait("__button('Pause') != null", "Resume did not end the pause")
        self.assertFalse(self.js("__has(' queued')"), "the queue count stayed after Resume")

    def test_back_and_forward_follow_the_pages_visited(self):
        self.open("#/home")
        self.wait_current("Home")
        for label in ("Sessions", "Routines", "Baseline"):
            self.nav(label)
        history = self.devtools.call("Page.getNavigationHistory")
        current = history["currentIndex"]
        entries = history["entries"]
        self.assertTrue(entries[current]["url"].endswith("#/baseline"), entries[current])

        def go(offset: int) -> None:
            entry = self.devtools.call("Page.getNavigationHistory")
            target = entry["entries"][entry["currentIndex"] + offset]
            self.devtools.call("Page.navigateToHistoryEntry", {"entryId": target["id"]})

        for offset, route, label in ((-1, "#/routines", "Routines"), (-1, "#/sessions", "Sessions"),
                                     (1, "#/routines", "Routines"), (1, "#/baseline", "Baseline")):
            with self.subTest(step=route):
                go(offset)
                self.wait("location.hash === %s" % json.dumps(route), "history did not reach " + route)
                self.wait_current(label)
                self.wait("document.querySelector('main h1') !== null", route + " rendered nothing",
                          seconds=60)

    def test_deep_links_open_their_page_and_state_directly(self):
        """A pasted address opens its page with its query honoured, in a fresh tab."""
        self.open("#/routines?routine=rule-adherence")
        self.wait_current("Routines")
        self.wait("document.querySelector('tr[aria-current=true]')?.dataset.routine === 'rule-adherence'",
                  "the deep link did not select rule-adherence", seconds=60)
        self.assertEqual(self.js("document.querySelector('[data-selected]')?.dataset.selected"),
                         "rule-adherence")
        self.open("#/sessions?days=7")
        self.wait_current("Sessions")
        self.wait("document.querySelector('.mantine-SegmentedControl-root input[value=\"7\"]')?.checked",
                  "?days=7 did not select the seven-day window", seconds=60)
        self.open("#/baseline?guide=first-run")
        self.wait_current("Baseline")
        self.wait("__has('From this install to an applied setup.')", "the guide deep link did not open",
                  seconds=60)

    def test_unknown_addresses_land_on_home_or_their_old_parent_keeping_the_query(self):
        self.open("#/home")
        self.wait_current("Home")
        for old, new, label in (("#/harness/no-such-page?from=old", "#/home?from=old", "Home"),
                                ("#/no/such/depth?x=1#frag", "#/home?x=1#frag", "Home"),
                                ("#/library/rules/a.md?from=old", "#/harness/sources/modules?from=old",
                                 "Sources"),
                                ("#/activity?tab=summary", "#/harness/hooks?tab=summary", "Hooks")):
            with self.subTest(route=old):
                self.js("location.hash = '#/routines'")
                self.wait("location.hash === '#/routines'", "could not leave " + old)
                self.js("location.hash = %s" % json.dumps(old))
                self.wait("location.hash === %s" % json.dumps(new), "%s did not land on %s" % (old, new))
                self.wait_current(label)

    def test_the_skip_link_takes_the_keyboard_to_the_page(self):
        self.open("#/sessions")
        self.wait_heading("Sessions")
        self.js("document.activeElement && document.activeElement.blur()")
        for kind in ("rawKeyDown", "keyUp"):
            self.devtools.call("Input.dispatchKeyEvent", {
                "type": kind, "key": "Tab", "code": "Tab", "windowsVirtualKeyCode": 9})
        self.wait("document.activeElement?.classList.contains('skip-link')",
                  "Tab did not reach the skip link first")
        self.assertEqual(self.js("document.activeElement.textContent"), "Skip navigation")
        self.devtools.call("Input.dispatchKeyEvent", {
            "type": "keyDown", "key": "Enter", "code": "Enter", "windowsVirtualKeyCode": 13, "text": "\r"})
        self.devtools.call("Input.dispatchKeyEvent", {
            "type": "keyUp", "key": "Enter", "code": "Enter", "windowsVirtualKeyCode": 13})
        self.wait("document.activeElement?.id === 'main-content'", "Enter did not move focus to the page")
        self.assertEqual(self.js("location.hash"), "#/sessions", "the skip link changed the route")


# ------------------------------------------------------------------------------------------
# Home: the digest and the attention queue.

QUEUE = "document.querySelector('table[aria-label=\"Attention queue, most pressing first\"]')"
SEVERITY_RANK = {"high": 0, "medium": 1, "low": 2}


def _queue_row(item_id: str) -> str:
    return "document.querySelector('tr[data-item-id=%s]')" % json.dumps(item_id)


class HomeQueue(ShellE2E):
    """Each kind of queue item a fixture home can raise, its badge and its one action; the cap
    at five; the digest's figures; and a home with nothing to show."""

    def prepare_home(self):
        test = self._testMethodName
        if test in ("test_each_kind_of_queue_item_carries_one_action_to_its_page",
                    "test_the_queue_shows_the_five_most_pressing_of_more",
                    "test_the_digest_reads_the_last_day_and_links_to_sessions"):
            seed_sort_sessions(self.home)
        if test in ("test_each_kind_of_queue_item_carries_one_action_to_its_page",
                    "test_the_queue_shows_the_five_most_pressing_of_more"):
            seed_routine_run(self.home, "hook-liveness", "failed",
                             "0 live, 0 silent, 1 erroring; erroring: grade-bash")
        if test == "test_the_queue_shows_the_five_most_pressing_of_more":
            from test_studio_surface_hooks import decision

            install_plist(self.home, "rule-adherence", age=datetime.timedelta(days=3))
            seed_decisions(self.home, [decision(_now() - datetime.timedelta(days=10),
                                                "grade-bash", "allow")])
        if test == "test_a_home_with_nothing_to_raise_reads_nothing_needs_you":
            # Project the selection, so the doctor reads no drift and the queue has nothing.
            synced = self.cli("sync", timeout=180)
            self.assertEqual(synced.returncode, 0, synced.stderr or synced.stdout)
        if test == "test_an_eval_result_ready_opens_its_before_and_after":
            from test_studio_periods import usage_row

            now = _now()
            rows = [usage_row(now - datetime.timedelta(days=n), voice="answer-card") for n in (20, 15, 12)]
            rows += [usage_row(now - datetime.timedelta(days=n), voice="concise") for n in (10, 5, 1)]
            log = periods.state_dir(self.home) / "usage.jsonl"
            log.parent.mkdir(parents=True, exist_ok=True)
            log.write_text("".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8")

    def home_items(self, wanted: Sequence[str], seconds: float = 180.0) -> List[dict]:
        """Open Home and wait until every item in ``wanted`` is listed; the rows as shown."""
        self.open("#/home")
        self.wait(" && ".join(_queue_row(item) + " !== null" for item in wanted),
                  "Home's queue never listed %s" % ", ".join(wanted), seconds=seconds)
        return self.js("[...document.querySelectorAll('tr[data-item-id]')].map(r => ({"
                       " id: r.dataset.itemId, severity: r.dataset.severity,"
                       " badge: r.querySelector('.mantine-Badge-root').textContent,"
                       " title: r.querySelector('td:nth-child(2) p').textContent,"
                       " links: [...r.querySelectorAll('a')].map(a => a.textContent) }))")

    def follow_item(self, item_id: str, route: str, label: str) -> None:
        self.js("location.hash = '#/home'")
        self.wait(_queue_row(item_id) + " !== null", "Home lost item " + item_id, seconds=60)
        self.js(_queue_row(item_id) + ".querySelector('a').click()")
        self.wait("location.hash === %s" % json.dumps(route), "%s did not open %s" % (item_id, route))
        self.wait_current(label)

    def test_each_kind_of_queue_item_carries_one_action_to_its_page(self):
        """Context past each line, a failed routine and a waiting draft: one row each, with its
        urgency and one action that opens the page the item names."""
        draft = self.create_draft("e2e-home-")
        wanted = ("context:over-limit", "context:over-warn", "routines:hook-liveness:failed",
                  "drafts:" + draft, "drift:projection")
        rows = {row["id"]: row for row in self.home_items(wanted)}
        expected = {
            "context:over-limit": ("Act now", "See sessions"),
            "context:over-warn": ("Worth a look", "See sessions"),
            "routines:hook-liveness:failed": ("Act now", "Open Routines"),
            "drafts:" + draft: ("When you can", "Review draft"),
            "drift:projection": ("Worth a look", "See drift"),
        }
        for item, (badge, action) in expected.items():
            with self.subTest(item=item):
                self.assertEqual((rows[item]["badge"], rows[item]["links"]), (badge, [action]))
        self.assertEqual(rows["routines:hook-liveness:failed"]["title"], "Hook liveness failed")
        self.assertEqual(rows["drafts:" + draft]["title"], "Draft %s is waiting for a test" % draft)
        self.assertIn("1 session in the last day sent calls past 400k",
                      rows["context:over-limit"]["title"])
        order = [SEVERITY_RANK[row["severity"]] for row in rows.values()]
        self.assertEqual(order, sorted(order), "the queue is not most pressing first")

        self.follow_item("context:over-limit", "#/sessions", "Sessions")
        self.follow_item("routines:hook-liveness:failed", "#/routines?routine=hook-liveness", "Routines")
        self.wait("document.querySelector('tr[aria-current=true]')?.dataset.routine === 'hook-liveness'",
                  "Routines did not open at hook-liveness", seconds=60)
        self.wait("document.querySelector('table[aria-label=\"Run history: Hook liveness, newest first\"]"
                  " tr[data-outcome=failed]') !== null", "the failed run was not in its history",
                  seconds=60)
        self.follow_item("drafts:" + draft, "#/changes?draft=" + draft, "Changes")
        self.follow_item("drift:projection", "#/changes#governed-sync", "Changes")

    def test_the_queue_shows_the_five_most_pressing_of_more(self):
        """Two items past the limit or failed, the overdue routine, the warn line, a silent hook
        and drift: six items, of which Home shows the five most pressing and says so."""
        wanted = ("context:over-limit", "routines:hook-liveness:failed")
        self.home_items(wanted)
        deadline = time.monotonic() + 180
        queue = {}
        while time.monotonic() < deadline:
            status, home = self.api("GET", "/api/home")
            self.assertEqual(status, 200)
            queue = home["queue"]
            if "pending" not in queue["sources"].values():
                break
            time.sleep(1)
        self.assertEqual(queue["total"], 6, queue)
        self.assertEqual(len(queue["items"]), 5, "the route sent more than five items")
        self.nav("Sessions")
        self.nav("Home")
        self.wait("__has('The first 5 of 6, most pressing first')", "Home did not say it shows 5 of 6",
                  seconds=60)
        self.assertEqual(self.js("document.querySelectorAll('tr[data-item-id]').length"), 5)
        severities = self.js("[...document.querySelectorAll('tr[data-item-id]')].map(r => r.dataset.severity)")
        ranks = [SEVERITY_RANK[severity] for severity in severities]
        self.assertEqual(ranks, sorted(ranks), severities)
        self.assertEqual(severities[:2], ["high", "high"])
        self.assertEqual(self.js("[...document.querySelectorAll('tr[data-item-id]')].map(r =>"
                                 " r.querySelectorAll('a').length)"), [1] * 5)

    def test_the_digest_reads_the_last_day_and_links_to_sessions(self):
        self.open("#/home")
        figure = ("(label => [...document.querySelectorAll('.home-figure')].find(f =>"
                  " f.querySelector('.home-figure-label').textContent === label))")
        self.wait("%s('Sessions')?.querySelector('.home-figure-value').textContent === '3'" % figure,
                  "the digest never counted the three sessions of the last day", seconds=180)
        read = self.js("[...document.querySelectorAll('.home-figure')].map(f => ["
                       " f.querySelector('.home-figure-label').textContent,"
                       " f.querySelector('.home-figure-value').textContent,"
                       " f.querySelector('.home-figure-detail').textContent, f.dataset.over || ''])")
        figures = {label: (value, detail, over) for label, value, detail, over in read}
        self.assertEqual(figures["Sessions"], ("3", "7 model calls", ""))
        self.assertEqual(figures["Median context per call"][0], "50k")
        self.assertEqual(figures["Calls past 400k"], ("1", "1 of 3 sessions", "true"))
        self.assertTrue(figures["Spend"][0].startswith("$"), figures["Spend"])
        self.assertIn("observational reading", self.js("document.querySelector('main').innerText"))
        self.js("%s('Calls past 400k').click()" % figure)
        self.wait("location.hash === '#/sessions'", "a digest figure did not open Sessions")
        self.wait_current("Sessions")

    def test_a_home_with_nothing_to_raise_reads_nothing_needs_you(self):
        self.open("#/home")
        self.wait("__has('No rule or hook has gone silent, no draft is waiting')",
                  "a quiet home did not read Nothing needs you", seconds=180)
        self.assertTrue(self.js("__has('Nothing needs you')"))
        self.wait("__has('The projected files match the selection.')", "drift did not read current",
                  seconds=60)
        self.assertEqual(self.js("document.querySelectorAll('tr[data-item-id]').length"), 0)
        self.assertIn("No rule or hook has gone silent, no draft is waiting",
                      self.js("document.querySelector('main').innerText"))
        figures = self.js("[...document.querySelectorAll('.home-figure-value')].map(v => v.textContent)")
        self.assertEqual(figures[0], "0", "a home with no transcripts counted sessions")

    def test_an_eval_result_ready_opens_its_before_and_after(self):
        self.open("#/home")
        item = "document.querySelector('tr[data-item-id^=\"evals:\"]')"
        self.wait(item + " !== null", "Home listed no eval result ready", seconds=180)
        self.assertEqual(self.js(item + ".dataset.severity"), "low")
        self.assertEqual(self.js("[...%s.querySelectorAll('a')].map(a => a.textContent)" % item),
                         ["Open in Evals"])
        self.assertIn("Observational", self.js(item + ".textContent"))
        status, home = self.api("GET", "/api/home")
        href = next(i["action"]["href"] for i in home["queue"]["items"] if i["source"] == "evals")
        self.js(item + ".querySelector('a').click()")
        self.wait("location.hash === %s" % json.dumps("#" + href), "the item did not open " + href)
        self.wait_current("Evals")


# ------------------------------------------------------------------------------------------
# Sessions: the list, its rankings and window, one session, and bad input.

TOP_ROWS = ("[...document.querySelectorAll('section[aria-label=\"Top sessions\"] tr[data-session]')]"
            ".map(r => r.dataset.session)")


class SessionsPaths(ShellE2E):
    def prepare_home(self):
        test = self._testMethodName
        if test in ("test_rank_and_window_the_sessions_then_open_one",):
            seed_sort_sessions(self.home)
        if test == "test_a_malformed_transcript_is_read_around_not_failed_on":
            write_transcript(self.home, "e2e-garbled", calls_session("e2e-garbled", [120000]),
                             raw_lines=["{not json", "[1, 2]", "\x00\x01 binary"])
            project = self.home / ".claude" / "projects" / "-e2e-proj"
            (project / "e2e-junk.jsonl").write_text("{not json\nnull\n\"text\"\n", encoding="utf-8")

    def test_rank_and_window_the_sessions_then_open_one(self):
        self.open("#/sessions")
        self.wait("%s.length === 4" % TOP_ROWS, "Sessions did not list the four seeded sessions",
                  seconds=120)
        self.assertEqual(self.js(TOP_ROWS), ["e2e-cost", "e2e-peak", "e2e-calls", OLD_SESSION])
        for segment, order in (("Peak context", ["e2e-peak", "e2e-cost", "e2e-calls", OLD_SESSION]),
                               ("Calls", ["e2e-calls", "e2e-cost", OLD_SESSION, "e2e-peak"]),
                               ("Cost", ["e2e-cost", "e2e-peak", "e2e-calls", OLD_SESSION])):
            with self.subTest(rank=segment):
                self.segment(segment)
                self.wait("JSON.stringify(%s) === %s" % (TOP_ROWS, json.dumps(json.dumps(order, separators=(",", ":")))),
                          "ranking by %s did not reorder the table" % segment)
                self.assertTrue(self.js("__has(%s)" % json.dumps(
                    "Top 4 of 4 sessions by %s" % segment.lower())))
        # The seven-day window drops the ten-day-old session and is kept in the address.
        self.segment("Last 7 days")
        self.wait("location.hash === '#/sessions?days=7'", "the window was not kept in the address")
        self.wait("%s.length === 3" % TOP_ROWS, "the seven-day window kept the old session", seconds=60)
        self.assertNotIn(OLD_SESSION, self.js(TOP_ROWS))
        self.assertTrue(self.js("__has('3 sessions and 7 main-thread calls in the last 7 days.')"))
        self.segment("Last 30 days")
        self.wait("%s.length === 4" % TOP_ROWS, "the thirty-day window did not bring it back", seconds=60)

        # One session: its figures, its chart and its turns, and the breadcrumb back.
        self.js("document.querySelector('a[href=\"#/sessions/e2e-cost\"]').click()")
        self.wait("location.hash === '#/sessions/e2e-cost'", "the link did not open the session")
        chart = "document.querySelector('section[aria-label=\"Context per call\"] svg')"
        self.wait(chart + " !== null", "the session drew no chart", seconds=60)
        self.assertEqual(self.js(chart + ".querySelectorAll('[data-call]').length"), 2)
        self.assertTrue(self.js("__has('Costliest 2 of 2 turns')"))
        self.assertEqual(self.js("document.querySelector('[data-band]')?.dataset.band"), "warn")
        self.js("document.querySelector('nav[aria-label=Breadcrumb] a').click()")
        self.wait("location.hash === '#/sessions'", "the breadcrumb did not return to Sessions")
        self.wait("%s.length === 4" % TOP_ROWS, "Sessions did not list the sessions again", seconds=60)

    def test_a_home_with_no_transcripts_shows_empty_states(self):
        self.open("#/sessions")
        self.wait("__has('No sessions in this window')", "Sessions showed no empty state", seconds=120)
        main = self.js("document.querySelector('main').innerText")
        self.assertIn("No calls in this window yet.", main)
        self.assertIn("No resets in this window", main)
        self.assertIn("0 sessions and 0 main-thread calls in the last 30 days.", main)
        self.assertEqual(self.js("document.querySelectorAll('[data-state=error]').length"), 0)

    def test_a_malformed_transcript_is_read_around_not_failed_on(self):
        self.open("#/sessions")
        self.wait("%s.includes('e2e-garbled')" % TOP_ROWS, "the readable part was not listed",
                  seconds=120)
        self.assertNotIn("e2e-junk", self.js(TOP_ROWS), "a transcript with no call was listed")
        self.assertEqual(self.js("document.querySelectorAll('[data-state=error]').length"), 0)
        self.js("location.hash = '#/sessions/e2e-garbled'")
        self.wait("document.querySelector('section[aria-label=\"Context per call\"] [data-call]') !== null",
                  "the garbled session's calls did not draw", seconds=60)
        status, detail = self.api("GET", "/api/sessions/session?id=e2e-garbled")
        self.assertEqual((status, len(detail["calls"])), (200, 1))

    def test_an_unknown_or_malformed_session_address_says_so(self):
        self.open("#/sessions/no-such-session")
        self.wait("__has('No such session')", "an unknown session showed no not-found", seconds=60)
        self.assertIn("No transcript is named no-such-session.",
                      self.js("document.querySelector('main').innerText"))
        self.follow_link("Back to Sessions")
        self.wait("location.hash === '#/sessions'", "Back to Sessions did not return")
        self.js("location.hash = '#/sessions/bad%20id!'")
        self.wait("__has('The session could not be read')", "a malformed id showed no error",
                  seconds=60)
        shown = self.js("document.querySelector('[data-state=error]').innerText")
        self.assertIn("This address does not name a session", shown)
        self.assertNotIn("invalid_request", shown)


# ------------------------------------------------------------------------------------------
# Routines: a routine's detail, its runs and the install and remove refusals.

ROUTINE_ALERT = "document.querySelector('main [role=alert]')?.innerText ?? ''"


class RoutinesPaths(ShellE2E):
    def prepare_home(self):
        test = self._testMethodName
        if test == "test_remove_is_refused_for_a_home_that_is_not_the_accounts_own":
            install_plist(self.home, "hook-liveness")
        if test == "test_a_run_left_running_by_a_killed_process_reads_failed":
            seed_routine_run(self.home, "rule-adherence", "running", "", run_id="killed")
        if test == "test_a_failing_run_is_shown_failed_and_raised_on_home":
            from test_studio_surface_hooks import decision

            seed_decisions(self.home, [decision(_now() - datetime.timedelta(minutes=30), "grade-bash",
                                                "allow", error="hook crashed")])

    def open_routines(self, route: str = "#/routines") -> None:
        self.open(route)
        self.wait("document.querySelector('table[aria-label=\"Routines\"] tr[data-routine]') !== null",
                  "Routines did not render", seconds=60)

    def history_rows(self, title: str) -> List[str]:
        return self.js("[...document.querySelectorAll('table[aria-label=%s] tr[data-run]')]"
                       ".map(r => r.dataset.outcome)" % json.dumps("Run history: %s, newest first" % title))

    def test_select_a_routine_to_read_its_detail(self):
        self.open_routines()
        self.assertEqual(self.js("document.querySelector('[data-selected]').dataset.selected"),
                         "hook-liveness", "Routines did not open on its first routine")
        self.js("[...document.querySelectorAll('tr[data-routine] button')]"
                ".find(b => b.textContent === 'Rule adherence audit').click()")
        self.wait("location.hash === '#/routines?routine=rule-adherence'",
                  "selecting a routine did not keep it in the address")
        self.wait("document.querySelector('[data-selected]')?.dataset.selected === 'rule-adherence'",
                  "the detail did not follow the selection")
        detail = self.js("document.querySelector('[data-selected]').innerText")
        self.assertIn("Rule adherence audit", detail)
        self.assertIn("Never run", detail)
        self.assertIn("Daily · not installed", detail)
        self.assertIn("No runs yet", detail)
        self.assertIn("Rule adherence audit has not run on this Mac. Run it now, or install it to run daily.",
                      detail)
        self.assertIn("citizen studio routine run rule-adherence", detail)
        self.assertTrue(self.js("__button('Install rule-adherence') != null"))
        # An unknown routine in the address falls back to the first one rather than failing.
        self.js("location.hash = '#/routines?routine=no-such-routine'")
        self.wait("document.querySelector('[data-selected]')?.dataset.selected === 'hook-liveness'",
                  "an unknown routine in the address did not fall back")

    def test_a_failing_run_is_shown_failed_and_raised_on_home(self):
        self.open_routines()
        self.js("document.querySelector('button[aria-label=\"Run now: Hook liveness\"]').click()")
        self.wait("(%s).startsWith('hook-liveness: Failed.')" % ROUTINE_ALERT,
                  "the failed run raised no alert", seconds=120)
        self.assertIn("erroring: grade-bash", self.js(ROUTINE_ALERT))
        self.wait("JSON.stringify(%s) === '[\"failed\"]'" % (
            "[...document.querySelectorAll('table[aria-label=\"Run history: Hook liveness, newest first\"]"
            " tr[data-run]')].map(r => r.dataset.outcome)"), "the failed run was not in its history",
            seconds=60)
        self.assertEqual(self.js("document.querySelector('tr[data-routine=\"hook-liveness\"] [data-outcome]')"
                                 ".dataset.outcome"), "failed")
        self.nav("Home")
        self.wait(_queue_row("routines:hook-liveness:failed") + " !== null",
                  "Home did not raise the failed routine", seconds=180)

    def test_a_run_while_another_holds_the_routine_is_refused(self):
        self.open_routines()
        fd = routines._try_lock(self.home, "hook-liveness")
        self.assertIsNotNone(fd, "the test could not take the routine's lock")
        self.addCleanup(routines._unlock, fd)
        self.js("document.querySelector('button[aria-label=\"Run now: Hook liveness\"]').click()")
        self.wait("(%s) === 'This routine is already running.'" % ROUTINE_ALERT,
                  "a run under another's lock was not refused", seconds=60)
        self.assertEqual(self.history_rows("Hook liveness"), [])
        self.assertEqual(list(routines.runs_dir(self.home, "hook-liveness").glob("*.json")), [])

    def test_a_run_left_running_by_a_killed_process_reads_failed(self):
        self.open_routines("#/routines?routine=rule-adherence")
        self.wait("JSON.stringify(%s) === '[\"failed\"]'" % (
            "[...document.querySelectorAll('table[aria-label=\"Run history: Rule adherence audit, newest first\"]"
            " tr[data-run]')].map(r => r.dataset.outcome)"), "the interrupted run did not read failed",
            seconds=60)
        self.assertTrue(self.js("__has('interrupted before it finished')"))

    def assert_change_refused(self, verb: str, name: str) -> None:
        """Type the routine's name, press the change, and read the account-home refusal."""
        button = "%s %s" % (verb, name)
        self.wait("__button(%s) != null" % json.dumps(button), "no %s button" % button, seconds=60)
        blocker = "document.getElementById('routine-%s-blocker')?.textContent" % name
        self.assertEqual(self.js(blocker), "Type %s to confirm." % name)
        self.assertEqual(self.js("__button(%s).getAttribute('aria-disabled')" % json.dumps(button)), "true")
        # A blocked press sends nothing and says nothing.
        self.js("__click(%s)" % json.dumps(button))
        time.sleep(0.5)
        self.assertEqual(self.js(ROUTINE_ALERT), "")
        self.js("__setLabelValue(%s, %s)" % (json.dumps(
            "Confirm the routine to " + ("install" if verb == "Install" else "remove")), json.dumps(name[:-1])))
        self.wait("%s === %s" % (blocker, json.dumps("Type %s to confirm." % name)),
                  "a misspelt name unblocked the change")
        self.js("__setLabelValue(%s, %s)" % (json.dumps(
            "Confirm the routine to " + ("install" if verb == "Install" else "remove")), json.dumps(name)))
        self.wait("%s == null" % blocker, "the exact name did not unblock the change")
        self.click(button)
        self.wait("(%s).startsWith('launchd agents are installed only for this account')" % ROUTINE_ALERT,
                  "the change was not refused for this home", seconds=60)
        self.assertIn("own home", self.js(ROUTINE_ALERT))

    def test_install_is_refused_for_a_home_that_is_not_the_accounts_own(self):
        self.open_routines()
        self.assert_change_refused("Install", "hook-liveness")
        self.assertEqual(self.js("document.querySelector('tr[data-routine=\"hook-liveness\"]').dataset.installed"),
                         "no")
        self.assertFalse(routines.agents_dir(self.home).exists(), "a refused install wrote an agent")
        # The refusals a browser cannot send: a confirmation naming another routine, an unknown one.
        status, refused = self.api("POST", "/api/routines/install",
                                   {"name": "hook-liveness", "confirm": "rule-adherence"})
        self.assertEqual((status, refused["error"]), (400, "confirmation_required"))
        status, refused = self.api("POST", "/api/routines/install",
                                   {"name": "no-such-routine", "confirm": "no-such-routine"})
        self.assertEqual((status, refused["error"]), (400, "unknown_routine"))
        self.assertFalse(routines.agents_dir(self.home).exists())

    def test_remove_is_refused_for_a_home_that_is_not_the_accounts_own(self):
        plist = routines.plist_path(self.home, "hook-liveness")
        before = plist.read_bytes()
        self.open_routines()
        self.assertEqual(self.js("document.querySelector('tr[data-routine=\"hook-liveness\"]').dataset.installed"),
                         "yes")
        self.assert_change_refused("Remove", "hook-liveness")
        self.assertEqual(plist.read_bytes(), before, "a refused remove touched the agent")
        self.assertEqual(self.js("document.querySelector('tr[data-routine=\"hook-liveness\"]').dataset.installed"),
                         "yes")


# ------------------------------------------------------------------------------------------
# Baseline and the guided first run.

class BaselinePaths(ShellE2E):
    def prepare_home(self):
        if self._testMethodName in ("test_a_home_with_no_config_is_offered_the_guide_first",
                                    "test_a_fresh_install_opens_on_the_guide"):
            self.config_path.unlink()

    def open_baseline(self) -> None:
        self.open("#/baseline")
        self.wait_heading("Start from what you have")
        self.wait("__has('Your baselines')", "Baseline did not load", seconds=60)

    def recorded_rows(self) -> List[List[str]]:
        return self.js("[...document.querySelectorAll('table[aria-label=\"Recorded baselines, newest first\"]"
                       " tbody tr')].map(r => [...r.children].map(c => c.innerText.trim()))")

    def test_record_twice_on_the_same_day(self):
        # Baselines are stamped in UTC by the server's own clock, which this test cannot fix, so
        # it starts past any UTC midnight close enough for the two records to straddle it.
        now = time.time()
        to_midnight = 86400 - now % 86400
        if to_midnight < 180:
            time.sleep(to_midnight + 1)
        live_before = self.config_path.read_bytes()
        self.open_baseline()
        self.js("__setLabelValue('Label (optional)', 'morning')")
        self.click("Record baseline")
        self.wait("JSON.stringify(%s).includes('morning')" % "[...document.querySelectorAll('tbody tr')]"
                  ".map(r => r.innerText)", "the first baseline was not listed", seconds=60)
        self.assertEqual(self.js("__labelled('Label (optional)').value"), "", "the label was kept")
        self.click("Record baseline")
        self.wait("document.querySelectorAll('table[aria-label=\"Recorded baselines, newest first\"]"
                  " tbody tr').length === 2", "the second baseline was not listed", seconds=60)
        rows = self.recorded_rows()
        self.assertEqual([row[1] for row in rows], ["unlabelled", "morning"])
        days = self.js("[...document.querySelectorAll('table[aria-label=\"Recorded baselines, newest first\"]"
                       " time')].map(t => t.dateTime.slice(0, 10))")
        self.assertEqual(len(set(days)), 1, "both baselines were not recorded on one day")
        self.assertTrue(rows[0][3].startswith("latest"), rows[0])
        self.assertTrue(rows[1][3].startswith("recorded"), rows[1])
        lines = self.baselines_file().read_text(encoding="utf-8").splitlines()
        self.assertEqual([json.loads(line)["label"] for line in lines], ["morning", ""])
        self.assertEqual(len({json.loads(line)["id"] for line in lines}), 2)
        self.assertEqual(self.config_path.read_bytes(), live_before)
        # Each row links to Evals, where its period is compared.
        self.js("document.querySelector('a[aria-label^=\"Compare in Evals: baseline of\"]').click()")
        self.wait("location.hash === '#/evals'", "Compare in Evals did not open Evals")
        self.wait_current("Evals")

    def test_a_label_the_record_refuses_is_refused_before_and_after_sending(self):
        self.open_baseline()
        for value, shown in (("x" * 81, "Keep the label to 80 characters."),
                             ("tab\there", "The label cannot hold control characters.")):
            with self.subTest(label=value[:10]):
                self.js("__setLabelValue('Label (optional)', %s)" % json.dumps(value))
                self.wait("__has(%s)" % json.dumps(shown), "the label showed no %r" % shown)
                self.assertTrue(self.js("__button('Record baseline').disabled"),
                                "Record baseline stayed enabled on a refused label")
        # A line separator passes the page's check but not the server's printable rule.
        self.js("__setLabelValue('Label (optional)', 'line\\u2028separator')")
        self.wait("__buttonReady('Record baseline')", "a label the page accepts kept Record disabled")
        self.click("Record baseline")
        self.wait("__has('The baseline was not recorded')", "the server's refusal was not shown",
                  seconds=60)
        shown = self.js("document.querySelector('main [role=alert]').innerText")
        self.assertIn("The Studio refused the label", shown)
        self.assertNotIn("invalid_request", shown)
        self.assertFalse(self.baselines_file().exists(), "a refused label recorded a baseline")
        self.assertTrue(self.js("__has('No baseline recorded yet')"))

    def test_a_home_with_no_config_is_offered_the_guide_first(self):
        self.open_baseline()
        sections = self.js("[...document.querySelectorAll('main section[aria-label]')].map(s => s.getAttribute('aria-label'))")
        self.assertEqual(sections[0], "Set up from scratch", sections)
        main = self.js("document.querySelector('main').innerText")
        self.assertIn("There is no harness configuration here yet", main)
        self.assertIn("No stances chosen", main)
        self.follow_link("Open the guided first run")
        self.wait("location.hash === '#/baseline?guide=first-run'", "the link did not open the guide")
        self.wait("__has('From this install to an applied setup.')", "the guide did not open", seconds=60)
        self.follow_link("Baseline")
        self.wait("location.hash === '#/baseline'", "the guide's breadcrumb did not return to Baseline")
        self.wait_heading("Start from what you have")
        self.assertFalse(self.config_path.exists(), "reading Baseline wrote a config")

    def test_a_fresh_install_opens_on_the_guide(self):
        """docs/studio.md, First run: on a fresh install Home opens the guide on Baseline at
        /#/baseline?guide=first-run."""
        self.open("#/home")
        self.wait("location.hash !== '#/home'", "a fresh install stayed on Home", seconds=60)
        self.wait("location.hash === '#/baseline?guide=first-run'",
                  "a fresh install did not open the guide", seconds=15)
        self.wait("__has('From this install to an applied setup.')", "the guide did not render",
                  seconds=60)


class FirstRunPaths(ShellE2E):
    """The guided first run left midway and resumed, finished to its last page, and refused."""

    def setUp(self):
        super().setUp()
        self.discard_after(FIRST_RUN_DRAFT)

    def start_guide(self) -> None:
        self.open("#/baseline?guide=first-run")
        self.wait("__has('From this install to an applied setup.')", "the guide did not open",
                  seconds=60)

    def create_and_name(self, name: str) -> None:
        self.click("Continue")
        self.click("Create the draft")
        self.wait("__has('Draft first-run is ready.')", "the guide did not create its draft",
                  seconds=180)
        self.wait("[...document.querySelectorAll('label')]"
                  ".some(label => label.textContent.trim().startsWith('Name'))",
                  "the identity fields did not load", seconds=60)
        self.js("__setLabelValue('Name', %s)" % json.dumps(name))
        self.js("__setLabelValue('Role', 'Runs the demo')")
        self.click("Save and continue")
        self.wait("__has('Each pick previews its operative text')", "preferences did not render",
                  seconds=120)

    def step_buttons(self) -> List[List]:
        return self.js("[...document.querySelectorAll('nav[aria-label=\"Setup steps\"] button')]"
                       ".map(b => [b.textContent, b.disabled])")

    def test_leave_the_guide_midway_and_resume_from_home(self):
        live_before = self.config_path.read_bytes()
        self.start_guide()
        self.create_and_name("Midway Example")
        self.follow_link("Leave setup")
        self.wait("location.hash === '#/home'", "Leave setup did not go Home")
        self.wait("__has('Setup is waiting for you')", "Home offered no way back into setup",
                  seconds=60)
        self.assertIn("Draft first-run keeps your choices so far. Setup has changed nothing live.",
                      self.js("document.querySelector('.first-run-banner').innerText"))
        self.assertEqual(self.config_path.read_bytes(), live_before, "leaving changed live config")
        status = self.cli_json("draft", "first-run", FIRST_RUN_DRAFT, timeout=60)
        self.assertEqual(status["state"], "in-progress")
        self.follow_link("Resume setup")
        self.wait("location.hash === '#/baseline?guide=first-run'",
                  "Resume setup did not reopen the guide", seconds=15)
        self.wait("__labelled('Name').value === 'Midway Example'",
                  "the guide did not resume at the kept identity", seconds=60)

    def test_resume_the_kept_draft_from_the_baseline_link(self):
        live_before = self.config_path.read_bytes()
        self.start_guide()
        self.create_and_name("Kept Example")
        self.follow_link("Leave setup")
        self.wait("location.hash === '#/home'", "Leave setup did not go Home")
        self.nav("Baseline")
        self.follow_link("Open the guided first run")
        self.wait("location.hash === '#/baseline?guide=first-run'", "the link did not open the guide")
        self.wait("__has('Setup has changed nothing live. Draft first-run is kept so you can resume.')",
                  "the guide did not say the draft was kept", seconds=60)
        self.wait("[...document.querySelectorAll('label')].some(l => l.textContent.trim().startsWith('Name'))"
                  " && __labelled('Name').value === 'Kept Example'",
                  "the guide did not resume at the kept identity", seconds=60)
        self.assertEqual(self.js("document.querySelector('nav[aria-label=\"Setup steps\"] [aria-current=step] button')"
                                 ".textContent"), "3. " + self.js(
            "document.querySelector('.first-run-heading').textContent"))
        self.assertTrue(self.js("__has('The same setup from the CLI')"))
        self.assertEqual(self.config_path.read_bytes(), live_before)

    def test_the_guide_refuses_what_it_cannot_do_and_changes_nothing(self):
        live_before = self.config_path.read_bytes()
        self.start_guide()
        # Before the draft exists only the first two steps can be chosen.
        steps = self.step_buttons()
        self.assertEqual([disabled for _label, disabled in steps[:2]], [False, False], steps)
        self.assertTrue(all(disabled for _label, disabled in steps[2:]), steps)
        # A leftover draft branch that may hold work is left alone, and setup says so.
        root = str(self.checkout.root)
        commit = subprocess.run(["git", "-C", root, "commit-tree", "HEAD^{tree}", "-p", "HEAD", "-m",
                                 "leftover"], check=True, capture_output=True, text=True,
                                env=self.env).stdout.strip()
        subprocess.run(["git", "-C", root, "branch", "draft/" + FIRST_RUN_DRAFT, commit], check=True,
                       capture_output=True, env=self.env)
        self.addCleanup(subprocess.run, ["git", "-C", root, "branch", "-D", "draft/" + FIRST_RUN_DRAFT],
                        capture_output=True)
        self.click("Continue")
        self.click("Create the draft")
        self.wait("document.querySelector('[role=alert]')?.textContent.startsWith("
                  "'A leftover draft branch from an earlier attempt may hold work')",
                  "the kept leftover was not reported", seconds=180)
        self.assertEqual(subprocess.run(["git", "-C", root, "rev-parse", "draft/" + FIRST_RUN_DRAFT],
                                        capture_output=True, text=True).stdout.strip(), commit,
                         "setup moved the leftover branch")
        self.assertEqual(self.config_path.read_bytes(), live_before)
        self.assertTrue(all(disabled for _label, disabled in self.step_buttons()[2:]))

    def test_a_required_identity_field_left_empty_saves_nothing(self):
        self.start_guide()
        self.click("Continue")
        self.click("Create the draft")
        self.wait("__has('Draft first-run is ready.')", "the guide did not create its draft",
                  seconds=180)
        self.wait("[...document.querySelectorAll('label')]"
                  ".some(label => label.textContent.trim().startsWith('Name'))",
                  "the identity fields did not load", seconds=60)
        revision = self.cli_json("draft", "first-run", FIRST_RUN_DRAFT, timeout=60)["draft"]["revision"]
        self.js("__setLabelValue('Name', '')")
        self.click("Save and continue")
        self.wait("__has('Fix the highlighted fields. Nothing was saved.')",
                  "an empty required name was not refused", seconds=120)
        self.assertFalse(self.js("__has('Each pick previews its operative text')"),
                         "the guide moved on past a refused save")
        after = self.cli_json("draft", "first-run", FIRST_RUN_DRAFT, timeout=60)["draft"]["revision"]
        self.assertEqual(after, revision, "a refused save checkpointed the draft")

    def test_finish_the_guide_to_its_last_page_and_go_home(self):
        self.start_guide()
        self.create_and_name("Finished Example")
        self.click("Continue")
        self.click("Run the free check")
        self.wait("__has('The free check passed.')", "the free check did not pass", seconds=240)
        self.click("Continue to review")
        self.click("Review draft", seconds=60)
        self.wait("__has('Nothing has been applied.')", "the review did not finish", seconds=180)
        self.js("__setLabelValue('Confirm the draft to apply', %s)" % json.dumps(FIRST_RUN_DRAFT))
        self.click("Apply " + FIRST_RUN_DRAFT)
        self.wait("__has('Setup applied')", "the guide did not reach its last page", seconds=300)
        done = self.js("document.querySelector('.first-run-step').innerText")
        self.assertIn("Draft first-run was applied", done)
        self.assertEqual(self.js("document.querySelector('nav[aria-label=\"Setup steps\"] [aria-current=step]')"
                                 "?.textContent"), self.js(
            "[...document.querySelectorAll('nav[aria-label=\"Setup steps\"] button')].at(-1).textContent"))
        self.assertTrue(self.js("__has('The same setup from the CLI')"))
        live = json.loads(self.config_path.read_text(encoding="utf-8"))
        self.assertEqual(live["identity"]["name"], "Finished Example")
        self.follow_link("Go to Home")
        self.wait("location.hash === '#/home'", "Go to Home did not go Home")
        self.wait_heading("Home")
        time.sleep(2)
        self.assertEqual(self.js("document.querySelectorAll('.first-run-banner').length"), 0,
                         "Home still offered setup after it completed")


# ------------------------------------------------------------------------------------------
# Where a link leaves a person, Home after something on it was solved, and the example identity.

WIDTH, HEIGHT = 1280, 800
FOCUSED = "document.activeElement?.%s ?? ''"
OVERDUE = datetime.timedelta(days=3)
ROUTINES = ("hook-liveness", "rule-adherence")
CONTEXT_ITEM = "context:over-limit"


class ArrivalE2E(ShellE2E):
    def top(self, selector: str) -> float:
        return self.js("document.querySelector(%s).getBoundingClientRect().top" % json.dumps(selector))

    def scroll_y(self) -> float:
        return self.js("Math.round(window.scrollY)")

    def scroll_to(self, top: int) -> None:
        self.wait("(window.scrollTo(0, %d), Math.round(window.scrollY) === %d)" % (top, top),
                  "the page is not long enough to scroll to %d" % top, seconds=60)

    def press_enter_on(self, selector: str) -> None:
        """Focus a control and activate it with a real Enter key."""
        self.js("document.querySelector(%s).focus()" % json.dumps(selector))
        self.assertTrue(self.js("document.activeElement === document.querySelector(%s)" % json.dumps(selector)))
        key = {"key": "Enter", "code": "Enter", "windowsVirtualKeyCode": 13}
        self.devtools.call("Input.dispatchKeyEvent", dict(key, type="keyDown", text="\r"))
        self.devtools.call("Input.dispatchKeyEvent", dict(key, type="keyUp"))

    def open_home_with(self, item: str) -> str:
        self.viewport(WIDTH, HEIGHT)
        self.open("#/home")
        self.wait(_queue_row(item) + " !== null", "Home never listed " + item, seconds=180)
        return "tr[data-item-id=%s] a" % json.dumps(item)


class LinkArrival(ArrivalE2E):
    def prepare_home(self):
        seed_sort_sessions(self.home)

    def test_see_drift_ends_with_its_section_in_view_once_the_page_has_loaded(self):
        link = self.open_home_with("drift:projection")
        self.press_enter_on(link)
        self.wait("document.querySelector('#governed-sync') !== null", "Changes did not open", seconds=60)
        self.settle("Changes never finished loading", seconds=120)
        header = self.js("document.querySelector('.studio-header').getBoundingClientRect().bottom")
        top = self.top("#governed-sync-title")
        self.assertGreaterEqual(top, header - 1, "the section heading is under the header")
        # The section ends the page, so it lands whole at the foot of the window, not at its top.
        self.assertLessEqual(self.js("document.querySelector('#governed-sync').getBoundingClientRect().bottom"),
                             HEIGHT, "the page stopped short of the section the link names")
        self.assertEqual(self.js(FOCUSED % "id"), "governed-sync-title")

    def test_a_section_stops_being_held_once_the_person_scrolls(self):
        self.viewport(WIDTH, HEIGHT)
        self.open("#/changes#governed-sync")
        self.settle("Changes never finished loading", seconds=120)
        self.devtools.call("Input.dispatchMouseEvent", {
            "type": "mouseWheel", "x": 700, "y": 400, "deltaX": 0, "deltaY": -500})
        self.wait("document.querySelector('#governed-sync-title').getBoundingClientRect().top > 300",
                  "the wheel did not scroll the page")
        before = self.scroll_y()
        self.js("document.querySelector('#main-content').append(document.createElement('hr'))")
        self.js("new Promise(done => requestAnimationFrame(() => requestAnimationFrame(done)))")
        self.assertEqual(self.scroll_y(), before, "the page took the scroll back from the person")

    def test_a_new_page_opens_at_its_top_and_back_and_forward_restore(self):
        self.viewport(WIDTH, 400)  # Short, so that both pages are longer than the window.
        self.open("#/changes")
        self.settle("Changes never finished loading", seconds=120)
        self.scroll_to(700)
        self.nav("Sessions")
        self.wait_heading("Sessions")
        self.assertEqual(self.scroll_y(), 0, "a new page kept the old scroll position")
        self.settle("Sessions never finished loading", seconds=120)
        self.scroll_to(200)
        self.js("history.back()")
        self.wait_heading("Changes")
        self.wait("Math.abs(window.scrollY - 700) < 5", "back did not restore the earlier position")
        self.js("history.forward()")
        self.wait_heading("Sessions")
        self.wait("Math.abs(window.scrollY - 200) < 5", "forward did not restore the earlier position")

    def test_the_navigation_stays_in_view_on_a_long_page(self):
        self.viewport(WIDTH, HEIGHT)
        self.open("#/changes")
        self.settle("Changes never finished loading", seconds=120)
        self.scroll_to(1200)
        for label, selector in (("first", ".nav-link"), ("Baseline", ".nav-foot .nav-link")):
            with self.subTest(link=label):
                box = self.js("(b => [b.top, b.bottom])(document.querySelector(%s).getBoundingClientRect())"
                              % json.dumps(selector))
                self.assertGreaterEqual(box[0], 0)
                self.assertLessEqual(box[1], HEIGHT)
        # A window shorter than the nav scrolls the nav itself, so its last link is still reached.
        self.viewport(WIDTH, 360)
        self.wait("document.querySelector('.studio-navbar').getBoundingClientRect().height === 360",
                  "the nav is taller than the window")
        self.js("document.querySelector('.nav-foot .nav-link').focus()")
        self.wait("document.querySelector('.nav-foot .nav-link').getBoundingClientRect().bottom <= 360",
                  "Baseline could not be reached in a short window")
        # On a phone the nav is a strip at the top of the page and scrolls away with it.
        self.viewport(400, HEIGHT)
        self.scroll_to(1200)
        self.assertLess(self.js("document.querySelector('.studio-navbar').getBoundingClientRect().bottom"), 0)

    def test_enter_on_see_sessions_moves_focus_to_the_new_pages_heading(self):
        self.press_enter_on(self.open_home_with(CONTEXT_ITEM))
        self.wait_heading("Sessions")
        self.wait("document.activeElement === document.querySelector('main h1')",
                  "focus was left on the page body")

    def test_the_first_page_of_a_tab_takes_no_focus(self):
        self.viewport(WIDTH, HEIGHT)
        self.open("#/sessions")
        self.wait_heading("Sessions")
        self.settle("Sessions never finished loading")
        self.assertEqual(self.js(FOCUSED % "tagName"), "BODY", "opening the Studio skipped the skip link")


class SolvedItems(ArrivalE2E):
    def prepare_home(self):
        for name in ROUTINES:
            install_plist(self.home, name, age=OVERDUE)

    def test_a_routine_run_takes_focus_to_its_result_and_leaves_home(self):
        items = ["routines:%s:overdue" % name for name in ROUTINES]
        for item in items:
            self.open_home_with(item)
        self.nav("Routines")
        for name in ROUTINES:
            button = "tr[data-routine=%s] button[aria-label^=\"Run now\"]" % json.dumps(name)
            self.wait("document.querySelector(%s)?.disabled === false" % json.dumps(button),
                      "Run now was not ready", seconds=60)
            self.press_enter_on(button)
            self.wait("document.querySelector('main .mantine-Alert-root')?.textContent.startsWith(%s)"
                      % json.dumps(name), "the run showed no result", seconds=180)
            self.wait("document.activeElement?.matches('main .mantine-Alert-root')",
                      "focus was not on the run's result")
        self.nav("Home")
        self.wait(" && ".join(_queue_row(item) + " === null" for item in items),
                  "Home still called a routine that ran overdue", seconds=5)

    def test_drift_a_sync_repaired_is_never_shown_again(self):
        self.open_home_with("drift:projection")
        self.nav("Sessions")
        synced = self.cli("sync", timeout=180)
        self.assertEqual(synced.returncode, 0, synced.stderr or synced.stdout)
        status, home = self.api("GET", "/api/home")
        self.assertEqual(status, 200)
        self.assertNotEqual(home["drift"]["status"], "drift", "Home answered the state before the sync")
        self.nav("Home")
        self.wait("__has('The projected files match the selection.')",
                  "the open page never reached the current state", seconds=120)
        self.assertTrue(self.js(_queue_row("drift:projection") + " === null"))


class ExampleIdentity(ArrivalE2E):
    def setUp(self):
        super().setUp()
        self.discard_after(FIRST_RUN_DRAFT)

    def test_the_example_identity_is_a_placeholder_and_is_not_accepted(self):
        example = json.loads((self.checkout.root / "config.example.json").read_text(encoding="utf-8"))["identity"]
        self.open("#/baseline?guide=first-run")
        self.click("Continue", seconds=60)
        self.click("Create the draft")
        self.wait("[...document.querySelectorAll('label')].some(l => l.textContent.trim().startsWith('Name'))",
                  "the identity fields did not load", seconds=180)
        for label, key in (("Name", "name"), ("Role", "role"), ("GitHub", "github")):
            with self.subTest(field=label):
                shown = self.js("(i => [i.value, i.placeholder])(__labelled(%s))" % json.dumps(label))
                self.assertEqual(shown, ["", example[key]])
        self.click("Save and continue")
        self.wait("__has('Fix the highlighted fields. Nothing was saved.')", "the example identity was accepted",
                  seconds=120)
        self.assertEqual(self.js("[__labelled('Name'), __labelled('Role')].map(i => i.getAttribute('aria-invalid'))"),
                         ["true", "true"])
        self.js("__setLabelValue('Name', %s)" % json.dumps(example["name"]))
        self.js("__setLabelValue('Role', 'Runs the demo')")
        self.click("Save and continue")
        self.wait("__has('is still the example value; enter your own')", "the typed example was accepted", seconds=120)
        self.js("__setLabelValue('Name', 'Casey Example')")
        self.click("Save and continue")
        # A status read can hold the draft for a moment, and the guide then asks to try again.
        self.wait("__has('try again in a moment') && __buttonReady('Save and continue') && __click('Save and continue'),"
                  " __has('Each pick previews its operative text')", "a real identity was refused", seconds=120)


if __name__ == "__main__":
    unittest.main()
