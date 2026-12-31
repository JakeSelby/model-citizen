# SPDX-License-Identifier: MIT
# test-lane: serial (wall-clock limit)
"""Draft module editing tests that measure time or wait on a short deadline.

They stand apart from `test_studio_module_editing.py` so that only they need the machine to
themselves; the fixture is that file's.

Run: python3 -m unittest discover -s tests -p test_studio_module_editing_timing.py
"""
from __future__ import annotations

import hashlib
import threading
import time
from unittest import mock

import test_studio_module_editing as editing  # also puts lib on the import path

from harness_core.studio import drafts, module_editing, selection  # noqa: E402

ROOT = editing.ROOT


class ModuleEditingTimingTests(editing.ModuleEditingCase):
    def test_two_concurrent_public_exact_saves_share_one_durable_response(self):
        source_digest = hashlib.sha256(self.source.read_bytes()).hexdigest()
        barrier = threading.Barrier(3)
        durable = {}
        results = []
        previews = 0
        original_snapshot = module_editing._preview_snapshot

        def replay(_repo, _name, _key, _identity):
            return durable.get("response")

        def checkpoint(_repo, _name, _revision, _key, **kwargs):
            time.sleep(0.1)
            result = {"revision": "b" * 40, "replayed": False}
            response = dict(kwargs["canonical_response"])
            response["result"] = result
            durable["response"] = response
            return result

        def snapshot(*args, **kwargs):
            nonlocal previews
            previews += 1
            return original_snapshot(*args, **kwargs)

        def invoke():
            barrier.wait()
            results.append(module_editing.save(
                self.worktree, "draft-one", self.item["key"], self.state["revision"],
                source_digest, "same-key", "# Sample\nConcurrent candidate.\n",
            ))

        first, second, third, fourth = self.patches()
        with first, second, third, fourth, \
                mock.patch.object(module_editing.drafts, "replay_request_response",
                                  side_effect=replay), \
                mock.patch.object(module_editing.drafts, "checkpoint", side_effect=checkpoint), \
                mock.patch.object(module_editing, "_preview_snapshot", side_effect=snapshot):
            threads = [threading.Thread(target=invoke) for _ in range(2)]
            for thread in threads:
                thread.start()
            barrier.wait()
            for thread in threads:
                thread.join(5)
        self.assertEqual(len(results), 2)
        self.assertEqual(results[0], results[1])
        self.assertEqual(previews, 1)

    def test_markdown_link_definition_with_many_escapes_parses_in_linear_time(self):
        """A backslash once matched both the escape and the plain character, so an unclosed
        pointy destination of many escapes backtracked exponentially."""
        harness = selection._harness_module(ROOT)
        for unclosed in ("[r]: <" + "\\=" * 5000 + "\n", "[r]: <" + "\\" * 10001 + "\n"):
            started = time.monotonic()
            list(harness._markdown_links(unclosed))
            self.assertLess(time.monotonic() - started, 2.0)

    def test_markdown_unterminated_inline_link_is_literal_text(self):
        harness = selection._harness_module(ROOT)
        for text in ("[example](missing.md", "[example](<missing.md", "[example](missing.md \"t\""):
            self.assertEqual(list(harness._markdown_links(text)), [], text)
        self.assertEqual([d for _n, _s, d in harness._markdown_links("[a](m.md 'title' )")], ["m.md"])
        for unterminated in ("[a](" * 10000, "[a](<" * 8000, "[a](b (" * 6000, "[" * 40000):
            started = time.monotonic()
            self.assertEqual(list(harness._markdown_links(unterminated)), [])
            self.assertLess(time.monotonic() - started, 2.0)

    def _await(self, predicate, what, timeout=2):
        deadline = time.monotonic() + timeout
        while not predicate():
            if time.monotonic() > deadline:
                self.fail("timed out waiting for " + what)
            time.sleep(0.005)

    def _await_waiter(self, name):
        def queued():
            with module_editing._PREVIEW_GUARD:
                state = module_editing._PREVIEW_STATES.get(name)
                return state is not None and state.users == 2 and state.pending is not None
        self._await(queued, "the second preview to queue behind the first")

    def test_latest_preview_supersedes_the_queued_request_and_cleans_registry(self):
        started = threading.Event()
        release = threading.Event()
        ran = []
        results = {}

        def operation(label):
            ran.append(label)
            if label == "first":
                started.set()
                release.wait(5)
            return {"label": label}

        def invoke(label):
            try:
                results[label] = module_editing._latest_preview(
                    "bounded", lambda: operation(label),
                )
            except module_editing.ModuleEditError as exc:
                results[label] = exc.code

        threads = [threading.Thread(target=invoke, args=(label,))
                   for label in ("first", "second", "third")]
        threads[0].start()
        self.assertTrue(started.wait(2))
        threads[1].start()
        self._await_waiter("bounded")
        threads[2].start()
        self._await(lambda: "second" in results, "the third preview to supersede the second")
        release.set()
        for thread in threads:
            thread.join(5)
        self.assertEqual(ran, ["first", "third"])
        self.assertEqual(results["second"], "preview-superseded")
        self.assertNotIn("bounded", module_editing._PREVIEW_STATES)

    def test_three_public_previews_run_only_the_first_and_newest_request(self):
        started = threading.Event()
        release = threading.Event()
        ran = []
        results = {}

        def evaluate(_repo, _name, _key, content):
            ran.append(content)
            if content == "first":
                started.set()
                release.wait(5)
            return {
                "valid": True, "error": "", "error_code": "", "base_revision": "a" * 40,
                "source_digest": "source", "content_digest": content, "unchanged": False,
                "module": {}, "diagnostics": [], "budgets": [], "projections": [],
                "nothing_applied": True, "_relative": "rules/sample.md",
                "_content": content.encode(), "_config": {},
            }

        def invoke(content):
            results[content] = module_editing.preview(
                self.worktree, "public-bounded", self.item["key"], content,
            )

        with mock.patch.object(module_editing, "_preview", side_effect=evaluate):
            threads = [threading.Thread(target=invoke, args=(content,))
                       for content in ("first", "second", "third")]
            threads[0].start()
            self.assertTrue(started.wait(2))
            threads[1].start()
            self._await_waiter("public-bounded")
            threads[2].start()
            self._await(lambda: "second" in results, "the third preview to supersede the second")
            release.set()
            for thread in threads:
                thread.join(5)
        self.assertEqual(ran, ["first", "third"])
        self.assertEqual(results["second"]["error_code"], "preview-superseded")
        self.assertEqual(results["third"]["content_digest"], "third")
        self.assertNotIn("public-bounded", module_editing._PREVIEW_STATES)

    def test_public_previews_are_globally_bounded_across_drafts(self):
        guard = threading.Lock()
        active = 0
        maximum = 0
        arrived = 0
        entered = 0
        release = threading.Event()
        slots = module_editing._GLOBAL_PREVIEWS

        class CountingSlots:
            def __enter__(self):
                nonlocal arrived
                with guard:
                    arrived += 1
                return slots.__enter__()

            def __exit__(self, *exc):
                return slots.__exit__(*exc)

        def evaluate(_repo, _name, _key, content):
            nonlocal active, maximum, entered
            with guard:
                active += 1
                entered += 1
                maximum = max(maximum, active)
            release.wait(5)
            with guard:
                active -= 1
            return {
                "valid": True, "error": "", "error_code": "", "base_revision": "a" * 40,
                "source_digest": "source", "content_digest": content, "unchanged": False,
                "module": {}, "diagnostics": [], "budgets": [], "projections": [],
                "nothing_applied": True, "_relative": "rules/sample.md",
                "_content": content.encode(), "_config": {},
            }

        with mock.patch.object(module_editing, "_preview", side_effect=evaluate), \
                mock.patch.object(module_editing, "_GLOBAL_PREVIEWS", CountingSlots()):
            threads = [threading.Thread(
                target=module_editing.preview,
                args=(self.worktree, "global-" + str(index), self.item["key"], str(index)),
            ) for index in range(8)]
            for thread in threads:
                thread.start()
            # Every caller has reached the bound and four hold a slot; the rest must stay out.
            self._await(lambda: arrived == 8 and active == 4, "four held slots and four waiters")
            time.sleep(0.1)
            self.assertEqual((maximum, entered), (4, 4))
            release.set()
            for thread in threads:
                thread.join(5)
        self.assertEqual((maximum, entered), (4, 8))
