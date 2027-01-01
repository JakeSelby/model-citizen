# SPDX-License-Identifier: MIT
"""Unit tests for the guard that keeps edits out of a repository's primary checkout.

Every test runs under a temporary HOME with its own git repository and linked worktree, so no test
reads or writes the real config or state directories.

Run: python3 -m unittest discover tests
"""
import importlib.util
import io
import json
import os
import shlex
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from isolation import isolate_home

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "lib"))

from harness_core import intents, lifecycle  # noqa: E402

HOOK = REPO / "policy" / "hooks" / "worktree-guard.py"


def git(cwd, *args):
    subprocess.run(["git", "-C", str(cwd), "-c", "user.name=test", "-c", "user.email=test",
                    "-c", "protocol.file.allow=always"] + list(args),
                   check=True, capture_output=True, text=True)


def block(*lines):
    return "# Project\n\n## Worktree guard\n\nWhy.\n\n```text\n" + "\n".join(lines) + "\n```\n"


class Base(unittest.TestCase):
    def setUp(self):
        saved = dict(os.environ)
        self.addCleanup(lambda: (os.environ.clear(), os.environ.update(saved)))
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.home = self.root / "home"
        self.home.mkdir()
        isolate_home(self.home)
        for name in ("CLAUDE_CODE_ENTRYPOINT", "HARNESS_WORKTREE_GUARD_HEADLESS"):
            os.environ.pop(name, None)
        self.main = self.repository("repo")
        self.linked = self.root / "linked"
        git(self.main, "worktree", "add", "-q", "-b", "linked", str(self.linked))
        self.log = self.home / ".local" / "state" / "agent-harness" / "decisions.jsonl"

    def repository(self, name):
        path = self.root / name
        path.mkdir()
        git(path, "init", "-q", "-b", "main")
        (path / "app.py").write_text("x = 1\n")
        (path / ".gitignore").write_text("build/\n")
        git(path, "add", ".")
        git(path, "commit", "-q", "-m", "init")
        return path

    def edit(self, path, session="S", tool="Edit", key="file_path", cwd=None):
        return lifecycle.dispatch("claude-code", {
            "hook_event_name": "PreToolUse", "tool_name": tool, "session_id": session,
            "cwd": str(cwd or self.main), "tool_input": {key: str(path)}})

    def rows(self):
        if not self.log.exists():
            return []
        rows = [json.loads(line) for line in self.log.read_text().splitlines()]
        return [r for r in rows if r.get("point") == "worktree-guard"]

    def assertWarned(self, answer):
        self.assertNotIn("permissionDecision", answer["hookSpecificOutput"])
        self.assertIn("worktree-guard warning", answer["hookSpecificOutput"]["additionalContext"])

    def assertDenied(self, answer):
        self.assertEqual(answer["hookSpecificOutput"]["permissionDecision"], "deny")

    def assertUnaffected(self, path, **kwargs):
        """Twice, so a guard that only warned the first time is caught too."""
        for _ in range(2):
            self.assertEqual(self.edit(path, **kwargs), {})
        self.assertEqual(self.rows(), [])


class DefaultTests(Base):
    def test_with_no_instructions_file_the_first_edit_warns_and_a_repeat_is_denied(self):
        first = self.edit(self.main / "app.py")
        self.assertWarned(first)
        second = self.edit(self.main / "app.py")
        self.assertDenied(second)
        for text in (first["hookSpecificOutput"]["additionalContext"],
                     second["hookSpecificOutput"]["permissionDecisionReason"]):
            self.assertIn("citizen worktree create <task> " + str(self.main), text)
            self.assertIn("`## Worktree guard` in its AGENTS.md", text)
            self.assertIn("`off`", text)
        self.assertIn("worktree-guard", first["systemMessage"])
        rows = self.rows()
        self.assertEqual([r["deterministic_answer"] for r in rows], ["warn", "deny"])
        self.assertEqual({r["module"] for r in rows}, {"hooks/worktree-guard"})
        self.assertEqual({r["session_id"] for r in rows}, {"S"})
        self.assertEqual((rows[0]["path"], rows[0]["checkout"]), ("app.py", str(self.main)))

    def test_instructions_that_declare_nothing_leave_it_on(self):
        for text in ("# Project\n", "## Worktree guard\n\nProse only: off.\n",
                     block("# off"), "## Other\n\n```text\noff\n```\n"):
            with self.subTest(text=text):
                (self.main / "AGENTS.md").write_text(text)
                self.assertWarned(self.edit(self.main / "app.py", session="s%d" % hash(text)))

    def test_a_repeat_is_any_later_edit_in_that_checkout_by_that_session(self):
        self.assertWarned(self.edit(self.main / "app.py"))
        self.assertDenied(self.edit(self.main / "new" / "deep.py", tool="Write"))
        self.assertWarned(self.edit(self.main / "app.py", session="T"))
        self.assertWarned(self.edit(self.repository("other") / "app.py"))

    def test_every_edit_tool_is_checked(self):
        for tool, key in (("Write", "file_path"), ("MultiEdit", "file_path"),
                          ("NotebookEdit", "notebook_path")):
            with self.subTest(tool=tool):
                self.assertWarned(self.edit(self.main / "n", session=tool, tool=tool, key=key))

    def test_the_target_decides_not_the_working_directory(self):
        self.assertWarned(self.edit(self.main / "app.py", cwd=self.linked))
        self.assertWarned(self.edit("app.py", session="T"))

    def test_an_inherited_git_location_does_not_hide_the_checkout(self):
        other = self.repository("other")
        with patch.dict(os.environ, {"GIT_DIR": str(other / ".git"), "GIT_WORK_TREE": str(other)}):
            self.assertWarned(self.edit(self.main / "app.py"))
            self.assertDenied(self.edit(self.main / "app.py"))
        self.assertEqual({r["checkout"] for r in self.rows()}, {str(self.main)})

    def test_a_link_into_the_checkout_is_an_edit_to_it(self):
        link = self.home / "app.py"
        link.symlink_to(self.main / "app.py")
        self.assertWarned(self.edit(link))

    def test_a_session_without_an_id_only_warns(self):
        for _ in range(3):
            self.assertWarned(self.edit(self.main / "app.py", session=""))


class ReleaseTests(Base):
    def test_releasing_a_claim_does_not_reset_the_guard(self):
        intents.claim(["app.py"], cwd=self.main, session="S", pid=os.getpid())
        self.assertWarned(self.edit(self.main / "app.py"))
        self.assertDenied(self.edit(self.main / "app.py"))
        self.assertTrue(intents.release("S", cwd=self.main))
        self.assertDenied(self.edit(self.main / "app.py"))


class RecoveryCommandTests(Base):
    FLAGS = " --no-fetch --base HEAD`"

    def command(self, session):
        text = self.edit(self.main / "app.py", session=session)["hookSpecificOutput"]["additionalContext"]
        return text.split("Run `citizen ")[1].split("`")[0]

    def create(self, command, name):
        words = shlex.split(command.replace("<task>", name))
        return subprocess.run([sys.executable, str(REPO / "bin" / "citizen")] + words,
                              capture_output=True, text=True)

    def test_with_no_remote_the_named_command_works(self):
        command = self.command("S")
        self.assertTrue(command.endswith(" --no-fetch --base HEAD"), command)
        done = self.create(command, "task-one")
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertIn("branch refs/heads/task-one", intents._git(self.main, "worktree", "list", "--porcelain"))
        self.assertIn(self.FLAGS, self.edit(self.main / "app.py")["hookSpecificOutput"]
                      ["permissionDecisionReason"])

    def test_with_an_origin_main_the_defaults_are_named_and_work(self):
        git(self.main, "remote", "add", "origin", str(self.repository("upstream")))
        self.assertIn("--base HEAD", self.command("never-fetched"))
        git(self.main, "fetch", "-q", "origin")
        command = self.command("S")
        self.assertNotIn("--", command)
        done = self.create(command, "task-two")
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)


class HeadlessTests(Base):
    def test_a_headless_run_is_never_denied_and_logs_would_deny(self):
        os.environ["CLAUDE_CODE_ENTRYPOINT"] = "sdk-cli"
        first = self.edit(self.main / "app.py")
        self.assertWarned(first)
        self.assertIn("citizen worktree create", first["systemMessage"]
                      + first["hookSpecificOutput"]["additionalContext"])
        for _ in range(2):
            later = self.edit(self.main / "app.py")
            self.assertWarned(later)
            self.assertIn("let through", later["hookSpecificOutput"]["additionalContext"])
        self.assertEqual([r["deterministic_answer"] for r in self.rows()],
                         ["warn", "would-deny", "would-deny"])

    def first_warning(self, session):
        return self.edit(self.main / "app.py", session=session)["hookSpecificOutput"]["additionalContext"]

    def test_the_first_headless_warning_says_later_edits_are_logged(self):
        os.environ["CLAUDE_CODE_ENTRYPOINT"] = "sdk-cli"
        text = self.first_warning("S")
        self.assertIn("Later edits in this checkout are logged, not denied", text)
        self.assertNotIn("is denied", text)

    def test_the_first_warning_says_the_next_edit_is_denied_where_it_is(self):
        interactive = self.first_warning("S")
        os.environ["CLAUDE_CODE_ENTRYPOINT"] = "sdk-cli"
        os.environ["HARNESS_WORKTREE_GUARD_HEADLESS"] = "enforce"
        for text in (interactive, self.first_warning("T")):
            self.assertIn("This session's next edit in this checkout is denied. Run `citizen", text)
            self.assertNotIn("logged, not denied", text)

    def test_a_test_can_switch_enforcement_on(self):
        os.environ["CLAUDE_CODE_ENTRYPOINT"] = "sdk-cli"
        os.environ["HARNESS_WORKTREE_GUARD_HEADLESS"] = "enforce"
        self.assertWarned(self.edit(self.main / "app.py"))
        self.assertDenied(self.edit(self.main / "app.py"))
        self.assertEqual(self.rows()[-1]["deterministic_answer"], "deny")

    def test_an_interactive_run_is_still_denied(self):
        os.environ["CLAUDE_CODE_ENTRYPOINT"] = "cli"
        self.assertWarned(self.edit(self.main / "app.py"))
        self.assertDenied(self.edit(self.main / "app.py"))
        self.assertEqual(self.rows()[-1]["deterministic_answer"], "deny")


class DeclarationTests(Base):
    def test_a_repository_that_opts_out_is_left_alone(self):
        for name in ("AGENTS.md", "CLAUDE.md"):
            with self.subTest(name=name):
                (self.main / name).write_text(block("off"))
                self.assertUnaffected(self.main / "app.py")
                (self.main / name).unlink()
        self.assertWarned(self.edit(self.main / "app.py"))

    def test_the_message_names_the_instructions_file_the_repository_has(self):
        (self.main / "CLAUDE.md").write_text("# Project\n")
        self.assertIn("in its CLAUDE.md", self.edit(self.main / "app.py")["systemMessage"])

    def test_exempt_paths_stay_editable_and_the_rest_does_not(self):
        (self.main / "AGENTS.md").write_text(block("# planning", "plans/**/*.md", "./notes/",
                                                   "TODO.txt"))
        for name in ("plans/a.md", "plans/deep/b.md", "notes/x.py", "TODO.txt"):
            with self.subTest(name=name):
                self.assertUnaffected(self.main / name)
        self.assertWarned(self.edit(self.main / "plans" / "script.py"))
        self.assertDenied(self.edit(self.main / "app.py"))
        self.assertEqual(self.edit(self.main / "plans" / "a.md"), {})

    def test_this_repository_exempts_its_planning_files_and_nothing_else(self):
        (self.main / "AGENTS.md").write_text((REPO / "AGENTS.md").read_text())
        for name in ("_bmad-output/planning-artifacts/prds/x/prd.md",
                     "_bmad-output/implementation-artifacts/AH-S001.md",
                     "_bmad-output/implementation-artifacts/sprint-status.yaml",
                     "_bmad-output/issue-map.json", ".agent-harness/progress.md"):
            with self.subTest(name=name):
                self.assertUnaffected(self.main / name)
        for name in ("AGENTS.md", "bin/harness", "docs/usage.md", "_bmad/custom/config.toml",
                     "_bmad-output/planning-artifacts/tool.py"):
            with self.subTest(name=name):
                self.assertWarned(self.edit(self.main / name, session=name.replace("/", "-")))


class UnaffectedTests(Base):
    def test_a_linked_worktree(self):
        self.assertUnaffected(self.linked / "app.py")
        inside = self.main / "trees" / "one"
        git(self.main, "worktree", "add", "-q", "-b", "one", str(inside))
        self.assertUnaffected(inside / "app.py")

    def test_an_ignored_file(self):
        self.assertUnaffected(self.main / "build" / "out.txt")

    def test_a_file_outside_any_repository(self):
        self.assertUnaffected(self.home / "notes.md")
        self.assertUnaffected(self.root / "absent" / "notes.md")

    def test_the_harness_artefacts_at_the_repository_root(self):
        for name in ("plans/plan.md", "handoffs/one.md", "progress.md", "task.json"):
            with self.subTest(name=name):
                self.assertUnaffected(self.main / ".agent-harness" / name)
        self.assertWarned(self.edit(self.main / "sub" / ".agent-harness" / "progress.md"))
        self.assertDenied(self.edit(self.main / ".agent-harness-notes.md"))

    def test_a_repository_with_no_commit(self):
        fresh = self.root / "fresh"
        fresh.mkdir()
        git(fresh, "init", "-q", "-b", "main")
        self.assertUnaffected(fresh / "app.py")
        (fresh / "app.py").write_text("x = 1\n")
        git(fresh, "add", ".")
        git(fresh, "commit", "-q", "-m", "init")
        self.assertWarned(self.edit(fresh / "app.py"))

    def test_a_submodule(self):
        source = self.repository("source")
        git(self.main, "submodule", "add", "-q", str(source), "sub")
        self.assertUnaffected(self.main / "sub" / "app.py")

    def test_gits_own_directory(self):
        self.assertUnaffected(self.main / ".git" / "info" / "exclude")

    def test_the_hook_id_switched_off(self):
        path = self.home / ".config" / "agent-harness" / "config.json"
        path.parent.mkdir(parents=True)
        path.write_text(json.dumps({"hooks": {"worktree-guard": "off"}}))
        self.assertUnaffected(self.main / "app.py")


class FailOpenTests(Base):
    def run_main(self, text, break_it=lambda module: None):
        """`main()` on raw stdin, with a module `break_it` may damage first; its printed answer."""
        spec = importlib.util.spec_from_file_location("worktree_guard_under_test", str(HOOK))
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        break_it(module)
        out = io.StringIO()
        with patch.object(sys, "stdin", io.StringIO(text)), patch.object(sys, "stdout", out):
            module.main()
        return out.getvalue()

    def payload(self):
        return json.dumps({"tool_name": "Edit", "session_id": "S", "cwd": str(self.main),
                           "tool_input": {"file_path": str(self.main / "app.py")}})

    def test_a_payload_it_cannot_read_gets_no_decision(self):
        self.assertIn("worktree-guard", self.run_main(self.payload()))
        for text in ("{not json", "[]", "", '{"tool_name": "Edit", "tool_input": {"file_path": 3}}',
                     '{"tool_name": "Edit", "tool_input": "x"}'):
            with self.subTest(text=text):
                self.assertEqual(self.run_main(text), "")

    def test_a_crash_or_a_missing_library_gets_no_decision(self):
        def missing(module):
            module.INTENTS = self.root / "absent.py"

        def crash(module):
            module.declaration = lambda *args: 1 / 0

        for break_it in (missing, crash):
            with self.subTest(break_it=break_it.__name__):
                self.assertEqual(self.run_main(self.payload(), break_it), "")

    def test_a_hook_file_that_will_not_load_lets_the_edit_through(self):
        policies = self.root / "hooks"
        policies.mkdir()
        for source in HOOK.parent.iterdir():
            if source.name != HOOK.name:
                (policies / source.name).symlink_to(source)
        with patch.object(lifecycle, "POLICIES", policies):
            self.assertUnaffected(self.main / "app.py")
            (policies / HOOK.name).write_text("def broken(:\n")
            self.assertUnaffected(self.main / "app.py")
        self.assertWarned(self.edit(self.main / "app.py"))

    def test_an_instructions_file_that_cannot_be_read_gets_no_decision(self):
        (self.main / "AGENTS.md").write_text("# Project\n")
        real = open

        def refuse(path, *args, **kwargs):
            if str(path).endswith("AGENTS.md"):
                raise PermissionError(13, "Permission denied", str(path))
            return real(path, *args, **kwargs)

        with patch("builtins.open", refuse):
            self.assertUnaffected(self.main / "app.py")
        self.assertWarned(self.edit(self.main / "app.py"))

    def test_a_read_that_fails_after_the_file_opens_gets_no_decision(self):
        (self.main / "AGENTS.md").write_text(block("off"))
        real_open, real_read = open, Path.read_text

        def failing_open(path, *args, **kwargs):
            stream = real_open(path, *args, **kwargs)
            if not str(path).endswith("AGENTS.md"):
                return stream
            stream.close()
            broken = MagicMock()
            broken.__enter__.return_value.read.side_effect = OSError(5, "Input/output error")
            broken.__exit__.return_value = False
            return broken

        def failing_read(path, *args, **kwargs):
            if path.name == "AGENTS.md":
                raise OSError(5, "Input/output error")
            return real_read(path, *args, **kwargs)

        with patch("builtins.open", failing_open), patch.object(Path, "read_text", failing_read):
            self.assertUnaffected(self.main / "app.py")

    def test_git_failing_gets_no_decision(self):
        real = intents._run_git

        def broken(module):
            load = module.load

            def loaded(name, path):
                found = load(name, path)
                if name == "harness_intents":
                    found._run_git = lambda cwd, *args: ((128, "") if args[0] == "check-ignore"
                                                         else real(cwd, *args))
                return found
            module.load = loaded

        self.assertEqual(self.run_main(self.payload(), broken), "")


class CodexGapTests(unittest.TestCase):
    def test_codex_declares_the_gap(self):
        data = json.loads((REPO / "adapters" / "codex" / "capabilities.json").read_text())
        self.assertIn("worktree-guard", " ".join(data["limitations"]))


if __name__ == "__main__":
    unittest.main()
