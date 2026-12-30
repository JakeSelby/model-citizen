# SPDX-License-Identifier: MIT
# test-lane: serial (headless Chrome)
"""The Studio guide's screenshots, captured from the end-to-end run (AH-S317, #1001).

:class:`StudioScreenshots` seeds a fixture home with synthetic sessions, usage, hook decisions and
two finished replays, then visits every page of the Studio's navigation, plus one Harness page's
Settings tab, and writes one PNG per page at 1280x800, light theme, device scale 1. The images go
to ``$STUDIO_SCREENSHOTS_DIR``, or a temporary directory when it is unset; copying them into
``docs/images/studio`` is a deliberate step, so a run never rewrites the committed images.

Every name, path and figure in an image comes from the fixture: the home lives in a temporary
directory, transcripts sit under the made-up project ``/work/proj``, and no model client runs.
Like the other end-to-end modules it runs only with ``STUDIO_E2E=1``.
"""
from __future__ import annotations

import datetime
import json
import os
import tempfile
import unittest
import zlib
from pathlib import Path

import studio_e2e_support as support
from harness_core.studio import periods

OUTPUT_ENV = "STUDIO_SCREENSHOTS_DIR"
WIDTH, HEIGHT, SCHEME = 1280, 800, "light"
MODEL = "claude-opus-5-5"
# The class's own clone holds its drafts, so a fixed name cannot meet another run's.
DRAFT = "tighter-voice"

# One capture per page of the navigation (``studio/src/navigation.ts``), in its order, and one
# Settings tab: ``(image name, route, the nav label marked current, ready expression)``.
# ``tests/test_studio_docs.py`` holds this list equal to the navigation's.
PAGES = (
    ("home", "#/home", "Home", "document.querySelector('.home-digest') !== null"
     " && !__has('Still indexing') && !__has('Still checking')"),
    ("sessions", "#/sessions", "Sessions", "document.querySelector('main table') !== null"),
    ("rules", "#/harness/rules", "Rules", "document.querySelector('[role=tablist]') !== null"),
    ("rules-settings", "#/harness/rules?tab=settings", "Rules",
     "document.querySelector('table[aria-label=\"Rules: settings\"]') !== null"),
    ("stances", "#/harness/stances", "Stances", "document.querySelector('main table') !== null"),
    ("skills", "#/harness/skills", "Skills", "document.querySelector('[role=tablist]') !== null"),
    ("hooks", "#/harness/hooks", "Hooks",
     "document.querySelector('nav[aria-label=\"Hook details\"] a') !== null"),
    ("roles", "#/harness/roles", "Roles", "document.querySelector('main table') !== null"),
    ("workflows", "#/harness/workflows", "Workflows",
     "document.querySelector('main table') !== null"),
    ("sources", "#/harness/sources", "Sources", "document.querySelector('[role=tablist]') !== null"),
    ("routines", "#/routines", "Routines",
     "document.querySelector('table[aria-label^=\"Run history\"]') !== null"),
    ("changes", "#/changes", "Changes", "document.querySelector('input') !== null"),
    ("evals", "#/evals", "Evals",
     "document.querySelectorAll('[data-preregistration]').length > 0"),
    ("baseline", "#/baseline", "Baseline",
     "document.querySelector('table[aria-label=\"Recorded baselines, newest first\"]') !== null"),
)


def stamp(when: datetime.datetime) -> str:
    return when.astimezone(datetime.timezone.utc).isoformat().replace("+00:00", "Z")


def transcript(start: datetime.datetime, turns, skills=(), compact_after=None):
    """A main-thread transcript in ``/work/proj``: one prompt and reply per ``(context, output)``
    turn, a skill listing up front, a Skill call per name in ``skills``, and a compaction with
    its reseed after turn ``compact_after``."""
    from harness_core.studio import transcripts

    def at(minute):
        return stamp(start + datetime.timedelta(minutes=minute))

    entries = [{"type": "attachment", "timestamp": at(0), "isSidechain": False,
                "attachment": {"type": "skill_listing", "isInitial": True, "content": "- listing",
                               "names": ["plan-authoring", "licensing-review", "sandbox"],
                               "skillCount": 3}}]
    for index, (context, output) in enumerate(turns):
        minute = 1 + index * 4
        entries.append({"type": "user", "timestamp": at(minute), "isSidechain": False,
                        "cwd": "/work/proj", "message": {"role": "user", "content": "next step"}})
        tools = [{"type": "tool_use", "id": "skill-%d" % index, "name": "Skill",
                  "input": {"skill": skills[index]}}] if index < len(skills) else []
        entries.append({"type": "assistant", "timestamp": at(minute + 1), "isSidechain": False,
                        "message": {"id": "msg-%d" % index, "model": MODEL, "role": "assistant",
                                    "usage": {"input_tokens": 20, "cache_read_input_tokens": context,
                                              "cache_creation_input_tokens": 4000,
                                              "output_tokens": output},
                                    "content": tools or [{"type": "text", "text": "done"}]}})
        if compact_after == index:
            entries.append({"type": "system", "subtype": "compact_boundary",
                            "timestamp": at(minute + 2), "isSidechain": False,
                            "content": "Conversation compacted",
                            "compactMetadata": {"trigger": "auto", "preTokens": context,
                                                "postTokens": 14000}})
            entries.append({"type": "attachment", "timestamp": at(minute + 3), "isSidechain": False,
                            "attachment": {"type": "hook_additional_context",
                                           "hookEvent": "SessionStart",
                                           "hookName": "SessionStart:compact",
                                           "content": [transcripts.RESET_MARK + "; pick up.]"]}})
    return entries


def seed_home(home: Path) -> None:
    """Synthetic sessions, usage, agent spawns, workflow runs and hook decisions in ``home``."""
    from test_studio_periods import usage_row
    from test_studio_surface_hooks import decision
    from test_studio_surface_roles import agent_row
    from test_studio_surface_workflows import workflow_row

    now = datetime.datetime.now(datetime.timezone.utc)
    project = home / ".claude" / "projects" / "-work-proj"
    project.mkdir(parents=True)
    sessions = (
        ("fixture-session-0001", 2, [(42000, 900), (96000, 1400), (151000, 2100)],
         ("plan-authoring",), None),
        ("fixture-session-0002", 5, [(60000, 700), (188000, 1800), (236000, 2600), (48000, 900)],
         ("licensing-review", "plan-authoring"), 2),
        ("fixture-session-0003", 9, [(30000, 400), (71000, 800)], (), None),
        ("fixture-session-0004", 1, [(120000, 1200), (214000, 3200), (410000, 2900)],
         ("sandbox",), None),
    )
    for session_id, hours_ago, turns, skills, compact_after in sessions:
        path = project / (session_id + ".jsonl")
        started = now - datetime.timedelta(hours=hours_ago)
        path.write_text("\n".join(json.dumps(entry) for entry in transcript(
            started, turns, skills, compact_after)) + "\n", encoding="utf-8")

    rows = [usage_row(now - datetime.timedelta(days=n), voice="answer-card", repo="proj")
            for n in (24, 20, 15, 12)]
    rows += [usage_row(now - datetime.timedelta(days=n), voice="concise", repo="proj",
                       output=60 + 10 * n) for n in (10, 7, 5, 3, 1)]
    for days, agent_type, output in ((9, "builder", 2600), (6, "builder", 1500),
                                     (4, "reviewer", 900), (2, "builder", 1800),
                                     (1, "reviewer", 700)):
        rows.append(agent_row(now - datetime.timedelta(days=days), agent_type, output=output))
    for days, run in ((8, "wf_fixture_a"), (8, "wf_fixture_a"), (3, "wf_fixture_b"),
                      (3, "wf_fixture_b"), (3, "wf_fixture_b")):
        rows.append(workflow_row(now - datetime.timedelta(days=days), run))
    state = periods.state_dir(home)
    state.mkdir(parents=True, exist_ok=True)
    (state / "usage.jsonl").write_text("".join(json.dumps(row) + "\n" for row in rows),
                                       encoding="utf-8")

    hours = datetime.timedelta(hours=1)
    decisions = [
        decision(now - 70 * hours, "grade-bash", "deny", session_id="fixture-session-0001"),
        decision(now - 50 * hours, "grade-bash", "ask", session_id="fixture-session-0002"),
        decision(now - 30 * hours, "grade-bash", "allow", session_id="fixture-session-0002"),
        decision(now - 20 * hours, "stop-gate", "blocked", session_id="fixture-session-0003"),
        decision(now - 5 * hours, "grade-bash", "deny", session_id="fixture-session-0004"),
        decision(now - 2 * hours, "stop-gate", "allow", session_id="fixture-session-0004"),
    ]
    (state / "decisions.jsonl").write_text("".join(json.dumps(row) + "\n" for row in decisions),
                                           encoding="utf-8")


def output_dir() -> Path:
    """``$STUDIO_SCREENSHOTS_DIR``, or a new temporary directory."""
    named = os.environ.get(OUTPUT_ENV)
    if named:
        return Path(named)
    return Path(tempfile.mkdtemp(prefix="studio-screenshots-"))


class RecompressTests(unittest.TestCase):
    """The recompression keeps every pixel; it runs in the plain unit suite."""

    @staticmethod
    def png(rows):
        def chunk(kind, body):
            return (len(body).to_bytes(4, "big") + kind + body
                    + (zlib.crc32(kind + body) & 0xFFFFFFFF).to_bytes(4, "big"))
        header = (2).to_bytes(4, "big") + len(rows).to_bytes(4, "big") + bytes([8, 2, 0, 0, 0])
        raw = b"".join(b"\x00" + row for row in rows)
        return (support.PNG_SIGNATURE + chunk(b"IHDR", header) + chunk(b"sRGB", b"\x00")
                + chunk(b"tEXt", b"Comment\x00fixture") + chunk(b"IDAT", zlib.compress(raw, 0))
                + chunk(b"IEND", b""))

    def test_the_image_data_is_unchanged_and_smaller(self):
        rows = [bytes([255, 255, 255, 10, 20, 30])] * 64
        before = self.png(rows)
        after = support.recompress_png(before)
        self.assertLess(len(after), len(before))

        def read(data):
            chunks, offset = [], len(support.PNG_SIGNATURE)
            while offset < len(data):
                length = int.from_bytes(data[offset:offset + 4], "big")
                kind, body = data[offset + 4:offset + 8], data[offset + 8:offset + 8 + length]
                crc = int.from_bytes(data[offset + 8 + length:offset + 12 + length], "big")
                self.assertEqual(crc, zlib.crc32(kind + body) & 0xFFFFFFFF)
                chunks.append((kind, body))
                offset += 12 + length
            return chunks

        chunks = read(after)
        self.assertEqual([kind for kind, _body in chunks], [b"IHDR", b"sRGB", b"IDAT", b"IEND"])
        self.assertEqual(zlib.decompress(chunks[2][1]),
                         zlib.decompress(read(before)[3][1]))

    def test_anything_but_a_png_is_refused(self):
        with self.assertRaises(ValueError):
            support.recompress_png(b"GIF89a")


class StudioScreenshots(support.StudioE2E):
    @classmethod
    def setUpClass(cls):
        # The fixture home and checkout live under /tmp, so a path a page prints names no
        # user's own temporary folder.
        cls._tempdir = tempfile.tempdir
        tempfile.tempdir = "/tmp"
        try:
            super().setUpClass()
        except BaseException:
            tempfile.tempdir = cls._tempdir
            raise

    @classmethod
    def tearDownClass(cls):
        try:
            super().tearDownClass()
        finally:
            tempfile.tempdir = cls._tempdir

    def tearDown(self):
        if hasattr(self, "devtools"):
            self.assert_no_network()
        self.assert_no_model_calls()
        super().tearDown()

    def prepare_home(self):
        from test_e2e_studio_flows import seed_finished_replays

        seed_home(self.home)
        seed_finished_replays(self.home, self.checkout.root)
        self.cli_json("baseline", "record", "--label", "Before the voice change", timeout=60)

    def test_capture_every_page(self):
        self.cli_json("draft", "create", DRAFT, timeout=60)
        self.discard_after(DRAFT)
        self.viewport(WIDTH, HEIGHT, SCHEME)
        self.open("#/routines")
        self.wait("document.documentElement.dataset.mantineColorScheme === %s" % json.dumps(SCHEME),
                  "the shell did not switch to the %s scheme" % SCHEME)
        run_now = "document.querySelector('button[aria-label=\"Run now: Hook liveness\"]')"
        self.wait(run_now + " !== null", "the Routines table did not render", seconds=60)
        self.js(run_now + ".click()")
        directory = output_dir()
        written = []
        for name, route, label, ready in PAGES:
            with self.subTest(page=name):
                self.js("location.hash = %s" % json.dumps(route))
                self.wait("document.querySelector('.nav-link[aria-current=page]')?.textContent"
                          " === %s" % json.dumps(label), label + " was not the current page")
                self.wait(ready, route + " did not render its data", seconds=90)
                self.settle(route + " did not settle")
                self.assertNotIn("Something went wrong", self.js("document.body.innerText"))
                written.append(self.screenshot(directory / (name + ".png")))
        self.assertEqual(len(written), len(PAGES))
        print("\nscreenshots: %s" % directory)
