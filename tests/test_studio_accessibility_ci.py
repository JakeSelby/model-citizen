# SPDX-License-Identifier: MIT
"""The rendered accessibility checks run in CI with Chrome required, not skipped when it is missing."""
from __future__ import annotations

import os
import re
import unittest
from pathlib import Path
from unittest import mock

import studio_e2e_support as e2e_support
import test_studio_accessibility_browser as accessibility

WORKFLOW = Path(__file__).resolve().parents[1] / ".github" / "workflows" / "studio-e2e.yml"


def step_block(text, name):
    """The lines of the workflow step called `name`, up to the next step or the job's end."""
    lines = text.splitlines()
    start = next(i for i, line in enumerate(lines) if line.strip() == "- name: " + name)
    indent = len(lines[start]) - len(lines[start].lstrip())
    block = [lines[start]]
    for line in lines[start + 1:]:
        if line.strip() and not line.lstrip().startswith("#") \
                and len(line) - len(line.lstrip()) <= indent:
            break
        block.append(line)
    return "\n".join(block)


class AccessibilityInCiTests(unittest.TestCase):
    def test_the_studio_e2e_job_runs_the_accessibility_module_opted_in(self):
        text = WORKFLOW.read_text(encoding="utf-8")
        step = step_block(text, "Accessibility rule set and keyboard walk")
        self.assertIn("run: python3 -m unittest -v test_studio_accessibility_browser test_studio_accessibility_checker\n",
                      step + "\n")
        self.assertIn('STUDIO_E2E: "1"', step)
        self.assertNotIn("coverage:", step)
        self.assertIn("google-chrome --version", text[:text.index("- name: Accessibility")])

    def test_every_end_to_end_module_has_a_step_or_a_runner_of_its_own(self):
        # The coverage modules each run on a runner named in a matrix; one the workflow does not
        # name would never run in CI and nothing would say so.
        text = WORKFLOW.read_text(encoding="utf-8")
        areas = re.search(r"(?m)^        area: \[([a-z_, ]+)\]$", text)
        self.assertIsNotNone(areas, "the coverage job names no areas")
        named = {"test_e2e_studio_" + area.strip() for area in areas.group(1).split(",")}
        self.assertIn("run: python3 -m unittest -v test_e2e_studio_${{ matrix.area }}\n", text)
        named.update(re.findall(r"\btest_e2e_studio_[a-z_]+\b", text))
        modules = {path.stem for path in WORKFLOW.parents[2].joinpath("tests").glob("test_e2e_studio_*.py")}
        self.assertEqual(sorted(modules - named), [])
        self.assertEqual(sorted(named - modules - {"test_e2e_studio_"}), [])

    def test_only_pull_request_runs_share_a_concurrency_group(self):
        # A group keeps one pending run, so a shared group for pushes would cancel a queued commit.
        text = WORKFLOW.read_text(encoding="utf-8")
        block = text[text.index("\nconcurrency:"):text.index("\njobs:")]
        group = next(line for line in block.splitlines() if line.strip().startswith("group:"))
        self.assertIn("github.event_name == 'pull_request' && github.event.pull_request.number"
                      " || github.run_id", group)
        self.assertNotIn("github.ref", group)
        self.assertIn("cancel-in-progress: ${{ github.event_name == 'pull_request' }}", block)

    def test_opted_in_a_missing_chrome_fails_instead_of_skipping(self):
        case = accessibility.StudioAccessibilityBrowserTests("test_tab_reaches_every_route_control_with_visible_focus_and_no_trap")
        with mock.patch.dict(os.environ, {e2e_support.OPT_IN_ENV: "1"}), \
                mock.patch.object(accessibility.browser_support, "_chrome", return_value=None):
            with self.assertRaises(AssertionError):
                case.setUp()

    def test_not_opted_in_a_missing_chrome_skips(self):
        case = accessibility.StudioAccessibilityBrowserTests("test_tab_reaches_every_route_control_with_visible_focus_and_no_trap")
        environment = {key: value for key, value in os.environ.items() if key != e2e_support.OPT_IN_ENV}
        with mock.patch.dict(os.environ, environment, clear=True), \
                mock.patch.object(accessibility.browser_support, "_chrome", return_value=None):
            with self.assertRaises(unittest.SkipTest):
                case.setUp()


if __name__ == "__main__":
    unittest.main()
