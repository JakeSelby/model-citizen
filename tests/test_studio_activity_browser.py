# SPDX-License-Identifier: MIT
"""Rendered Activity keeps evidence safe, pageable and phone-width usable."""
import json
import unittest
from unittest import mock

import test_studio_overview_browser as overview_support
from harness_core import decision as decision_contract


class StudioActivityBrowserTests(unittest.TestCase):
    setUp = overview_support.StudioOverviewBrowserTests.setUp
    _close_devtools = overview_support.StudioOverviewBrowserTests._close_devtools
    _stop_browser = overview_support.StudioOverviewBrowserTests._stop_browser
    _stop_studio = overview_support.StudioOverviewBrowserTests._stop_studio
    _bootstrap = overview_support.StudioOverviewBrowserTests._bootstrap
    _wait_for_shell = overview_support.StudioOverviewBrowserTests._wait_for_shell
    _wait = overview_support.StudioOverviewBrowserTests._wait
    _open = overview_support.StudioOverviewBrowserTests._open

    def test_activity_escapes_commands_pages_and_fits_phone_width(self):
        state = self.home / ".local" / "state" / "agent-harness"
        state.mkdir(parents=True, exist_ok=True)
        writer = decision_contract._ledger()
        with mock.patch.object(writer, "enabled", return_value=True):
            for index in range(30):
                writer.record(
                    "grade-bash", "deny",
                    "<script>globalThis.activityInjected = true</script>" if index == 29
                    else "command-%02d" % index,
                    {"session_id": "session-activity"}, runtime="codex",
                    key="activity-%02d" % index, target=state / "decisions.jsonl",
                    now=1_780_000_000 + index)

        self._open()
        self.devtools.evaluate("location.hash = '#/harness/hooks?tab=log'")
        self._wait("document.querySelectorAll('.activity-row').length === 25",
                   "Activity did not load its first bounded page")
        self.assertEqual(self.devtools.evaluate("globalThis.activityInjected"), None)
        self.assertIn("<script>globalThis.activityInjected = true</script>",
                      self.devtools.evaluate("document.querySelector('.code-view').textContent"))
        href = self.devtools.evaluate("document.querySelector('.activity-row a').getAttribute('href')")
        self.assertTrue(href.endswith("/harness/sources/modules?path=policy/hooks/grade-bash.py"), href)

        self.devtools.evaluate(
            "[...document.querySelectorAll('button')].find(node => node.textContent.includes('Load older')).click()")
        self._wait("document.querySelectorAll('.activity-row').length === 30",
                   "Activity did not append the older page")
        self.assertEqual(self.devtools.evaluate("document.querySelectorAll('.activity-row').length"), 30)

        self.devtools.call("Emulation.setDeviceMetricsOverride", {
            "width": 320, "height": 844, "deviceScaleFactor": 1, "mobile": True,
        })
        self.assertTrue(self.devtools.evaluate("document.documentElement.scrollWidth <= innerWidth"))
        self.devtools.evaluate("document.querySelector('.activity-row a').focus()")
        self.assertNotEqual(
            self.devtools.evaluate("getComputedStyle(document.activeElement).outlineWidth"), "0px")

        self.devtools.evaluate("""
          globalThis.activityOriginalFetch = globalThis.fetch;
          globalThis.fetch = (input, init) => String(input) === '/api/activity'
            ? Promise.resolve(new Response(JSON.stringify({ error: 'forced failure' }), {
                status: 500, headers: { 'Content-Type': 'application/json' }
              }))
            : globalThis.activityOriginalFetch(input, init);
          const input = document.querySelector('[aria-label="Filter by session"]');
          const setter = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value').set;
          setter.call(input, 'different-session');
          input.dispatchEvent(new Event('input', { bubbles: true }));
          input.dispatchEvent(new Event('change', { bubbles: true }));
          [...document.querySelectorAll('button')]
            .find(node => node.textContent.includes('Apply filters')).click();
        """)
        self._wait("document.body.textContent.includes('forced failure')",
                   "Activity did not report a failed filter request")
        self.assertEqual(self.devtools.evaluate("document.querySelectorAll('.activity-row').length"), 0)

    def test_a_multi_line_command_leaves_the_other_safety_columns_readable(self):
        """#1470: at 1280 px a 12-line command keeps Hook on two lines at most and Why readable."""
        state = self.home / ".local" / "state" / "agent-harness"
        state.mkdir(parents=True, exist_ok=True)
        script = ["python3 - <<'EOF'"] + [
            "print('row %02d of a script whose lines are long enough to fill a wide column')" % n
            for n in range(2, 12)] + ["EOF"]
        rows = [("hooks/grade-bash", "\n".join(script)),
                ("hooks/allow-readonly-bash", "x" * 600), ("hooks/grade-bash", "make check")]
        recorded = {"grade": 3, "reason": "Irreversible: this command rewrites remote history; "
                                          "this cannot be undone."}
        newest_last = reversed(list(enumerate(rows)))
        (state / "decisions.jsonl").write_text("".join(json.dumps({
            "kind": "decision", "decision_id": "columns-%d" % n, "point": "grade-bash",
            "module": hook, "deterministic_answer": "deny", "input": command,
            "session_id": "session-columns", "ts": "2026-10-0%dT12:00:00Z" % (9 - n),
            **(recorded if n < 2 else {}),
        }, sort_keys=True) + "\n" for n, (hook, command) in newest_last), encoding="utf-8")

        self._open()
        self.devtools.call("Emulation.setDeviceMetricsOverride", {
            "width": 1280, "height": 800, "deviceScaleFactor": 1, "mobile": False,
        })
        self.devtools.evaluate("location.hash = '#/harness/hooks?tab=log'")
        table = "document.querySelector('table[aria-label=\"Safety log, worst first\"]')"
        self._wait(table + "?.querySelectorAll('tbody tr').length === 3",
                   "the Safety log did not load its rows")
        measure = """[...TABLE.querySelectorAll('tbody tr')].map(row => {
          const lines = (node) => {
            const walker = document.createTreeWalker(node, NodeFilter.SHOW_TEXT);
            const tops = new Set();
            while (walker.nextNode()) {
              const range = document.createRange();
              range.selectNodeContents(walker.currentNode);
              for (const rect of range.getClientRects()) tops.add(Math.round(rect.top));
            }
            return tops.size;
          };
          const [, when, hook, why] = row.cells;
          return { when: lines(when), hook: lines(hook), why: lines(why), width: why.offsetWidth,
                   height: row.offsetHeight };
        })""".replace("TABLE", table)
        for row in self.devtools.evaluate(measure):
            self.assertEqual(row["when"], 1, row)
            self.assertLessEqual(row["hook"], 2, row)
            self.assertLessEqual(row["why"], 5, row)
            self.assertGreaterEqual(row["width"], 200, row)
            self.assertLess(row["height"], 160, row)
        shown = self.devtools.evaluate(
            "[..." + table + ".querySelectorAll('tbody tr')].map(row =>"
            " [row.cells[0].innerText.split(/\\s*\\n\\s*/).join(' '), row.cells[3].innerText])")
        self.assertEqual(shown, [
            ["Blocked grade 3", recorded["reason"]], ["Blocked grade 3", recorded["reason"]],
            # A row written before the hook recorded its reason.
            ["Blocked", "grade-bash refused this command under the active guardrails."]])
        self.assertTrue(self.devtools.evaluate(
            "(region => region.scrollWidth <= region.clientWidth)(" + table
            + ".closest('[role=region]'))"), "the table scrolls sideways at 1280 px")
        self.assertNotIn("row 11", self.devtools.evaluate(table + ".textContent"))

        press = ("[..." + table + ".querySelectorAll('button')]"
                 ".find(node => node.textContent === '%s').click()")
        self.devtools.evaluate(press % "Show all 12 lines")
        self._wait(table + ".textContent.includes('row 11')", "the control did not show the rest")
        opened = self.devtools.evaluate(measure)[0]
        self.assertLessEqual(opened["hook"], 2, opened)
        self.assertGreaterEqual(opened["width"], 200, opened)
        self.devtools.evaluate(press % "Show the first line")
        self._wait("!" + table + ".textContent.includes('row 11')", "the control did not close")


if __name__ == "__main__":
    unittest.main()
