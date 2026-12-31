# SPDX-License-Identifier: MIT
"""The two platform-only checks report a result when their opt-in variable is set.

`STUDIO_NETNS=1` turns a Linux host that cannot run the network-namespace probe into a failure,
and `STUDIO_HELPER_BUILD=1` turns a host that cannot compile the presence helper into one; without
them the probe skips where it cannot run and the real helper build never runs.

Run: python3 -m unittest test_platform_opt_ins   (from tests/)
"""
import os
import sys
import types
import unittest
from unittest import mock

import test_presence_helper
import test_studio_targets
from harness_core.studio import targets

NETNS = test_studio_targets.StudioTargetTests.NETNS_OPT_IN_ENV
BUILD = test_presence_helper.BUILD_OPT_IN_ENV


def run(tests):
    result = unittest.TestResult()
    tests.run(result)
    return result


def environment(name, value):
    """The process environment with the opt-in set to value, or removed when value is None."""
    changed = {k: v for k, v in os.environ.items() if k != name}
    if value is not None:
        changed[name] = value
    return mock.patch.dict(os.environ, changed, clear=True)


class NamespaceProbeOptIn(unittest.TestCase):
    """A Linux host where the wrapper is missing or refused never reports a silent pass."""

    # Missing `unshare` makes `_sync_command` raise; `false` stands in for a refused wrapper.
    WRAPPERS = (("missing", None), ("refused", "/usr/bin/false"))

    def probe(self, which):
        linux = types.SimpleNamespace(platform="linux", executable=sys.executable)
        with mock.patch.object(test_studio_targets, "sys", linux), \
                mock.patch.object(targets.platform, "system", return_value="Linux"), \
                mock.patch.object(targets.shutil, "which", return_value=which):
            return run(test_studio_targets.StudioTargetTests(
                "test_linux_sync_uses_a_network_namespace_or_fails_closed"))

    def test_set_the_probe_that_cannot_run_fails(self):
        for name, which in self.WRAPPERS:
            with self.subTest(wrapper=name), environment(NETNS, "1"):
                result = self.probe(which)
                self.assertEqual((len(result.failures), len(result.errors), len(result.skipped)),
                                 (1, 0, 0), result.errors)
                self.assertIn("namespace probe could not run", result.failures[0][1])

    def test_unset_the_probe_that_cannot_run_does_not_fail(self):
        for name, which in self.WRAPPERS:
            with self.subTest(wrapper=name), environment(NETNS, None):
                result = self.probe(which)
                self.assertEqual((result.failures, result.errors), ([], []))


class HelperBuildOptIn(unittest.TestCase):
    """The real helper build runs only when asked, and fails rather than skips where it cannot."""

    def build(self, tools):
        mac = types.SimpleNamespace(platform="darwin")
        # Nothing here compiles: a build that is reached raises instead.
        with mock.patch.object(test_presence_helper, "sys", mac), \
                mock.patch.object(test_presence_helper.presence_helper, "developer_tools",
                                  return_value=tools), \
                mock.patch.object(test_presence_helper.presence_helper, "build",
                                  side_effect=RuntimeError("the real build was reached")):
            return run(unittest.defaultTestLoader.loadTestsFromTestCase(
                test_presence_helper.RealBuild))

    def test_unset_it_is_skipped_even_with_the_developer_tools(self):
        with environment(BUILD, None):
            result = self.build(tools=True)
        self.assertEqual((len(result.skipped), result.failures, result.errors), (1, [], []),
                         result.errors)

    def test_set_without_the_developer_tools_it_fails(self):
        with environment(BUILD, "1"):
            result = self.build(tools=False)
        self.assertEqual((len(result.failures), len(result.errors), len(result.skipped)),
                         (1, 0, 0), result.errors)
        self.assertIn(BUILD, result.failures[0][1])

    def test_set_with_the_developer_tools_it_reaches_the_build(self):
        with environment(BUILD, "1"):
            result = self.build(tools=True)
        self.assertEqual(len(result.errors), 1, result.failures)
        self.assertIn("the real build was reached", result.errors[0][1])


if __name__ == "__main__":
    unittest.main()
