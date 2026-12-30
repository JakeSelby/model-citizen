# SPDX-License-Identifier: MIT
# test-lane: serial (headless Chrome)
"""Edge cases of the hand-written WCAG checker (`studio_a11y_checks.js`) that a looser reading
of the rules let through: each plant below passed before its fix.
Run: STUDIO_E2E=1 python3 -m unittest discover -s tests -p test_studio_accessibility_checker.py"""
from __future__ import annotations

import unittest

import test_studio_accessibility_browser as accessibility

PLANT = r"""(() => {
  const planted = document.createElement('div');
  planted.id = 'checker-plant';
  planted.innerHTML = `
    <div style="padding:8px">
      <input type="checkbox" id="checker-small-box" style="width:10px;height:10px;margin:0">
      <input type="checkbox" id="checker-neighbour-box" aria-label="Neighbour" style="width:10px;height:10px;margin:0">
      <label for="checker-small-box" style="display:inline-block;width:80px;height:12px;font-size:10px">Wide label</label>
    </div>
    <div role="progressbar" id="checker-progress" aria-valuenow="50">50%</div>
    <nav id="checker-nav-one"><a href="#/">Alpha</a></nav>
    <nav id="checker-nav-two"><a href="#/">Beta</a></nav>
    <div style="background:#ffffff"><div style="opacity:0.5">
      <p style="background:#000000;color:#ffffff;margin:0">Faded group text</p>
    </div></div>
    <div style="visibility:hidden">
      <p style="visibility:visible;color:#bbbbbb;background:#ffffff">Restored faint text</p>
    </div>`;
  document.querySelector('main').appendChild(planted);
})()"""


class CheckerEdgeCaseTests(accessibility.StudioAccessibilityBrowserTests):
    def test_each_edge_case_is_reported(self):
        self._open(accessibility.PHONE, "light")
        self._visit("/home", "light")
        self.devtools.evaluate(PLANT)
        try:
            violations = self._audit()["violations"]
        finally:
            self.devtools.evaluate("document.getElementById('checker-plant').remove()")
        expected = [
            # A label one dimension wide is no 24 px target, so the box needs its spacing.
            ("target-size", "#checker-small-box"),
            # A progress bar and a navigation landmark take no name from their contents.
            ("progressbar-name", "#checker-progress"),
            ("landmark-unique", None),
            # The opacity group fades the black box with its white text: grey behind white.
            ("color-contrast", "Faded group text"),
            # A child that sets visibility back to visible is painted, so it is checked.
            ("color-contrast", "Restored faint text"),
        ]
        missing = [(rule, marker) for rule, marker in expected
                   if not any(item["rule"] == rule and (marker is None or marker in item["node"])
                              for item in violations)]
        self.assertEqual(missing, [], violations)
        self.assertEqual(self._audit()["violations"], [])


def load_tests(loader, _tests, _pattern):
    """Only this module's cases; the inherited route audits run in their own module."""
    suite = unittest.TestSuite()
    suite.addTest(CheckerEdgeCaseTests("test_each_edge_case_is_reported"))
    return suite


if __name__ == "__main__":
    unittest.main()
