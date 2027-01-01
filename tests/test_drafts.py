# SPDX-License-Identifier: MIT
"""Tests for managed, revisioned Studio drafts."""
import fcntl
import importlib.machinery
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
loader = importlib.machinery.SourceFileLoader("harness_drafts_test", str(ROOT / "bin" / "harness"))
spec = importlib.util.spec_from_loader("harness_drafts_test", loader)
harness = importlib.util.module_from_spec(spec)
loader.exec_module(harness)
from harness_core.studio import drafts


class DraftTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name)
        self.repo = self.root / "repos" / "project"
        self.repo.mkdir(parents=True)
        self.git("init", "-q", "-b", "main")
        self.git("config", "user.name", "Test")
        self.git("config", "user.email", "test" + "@" + "example.invalid")
        (self.repo / "README.md").write_text("base\n", encoding="utf-8")
        (self.repo / "projection.txt").write_text("projected\n", encoding="utf-8")
        self.git("add", ".")
        self.git("commit", "-qm", "initial")
        self.home = self.root / "home"
        self.config = self.home / ".config" / "agent-harness" / "config.json"
        self.config.parent.mkdir(parents=True)
        self.config.write_text('{"identity":{"name":"A Name"}}\n', encoding="utf-8")
        self.old_home = os.environ.get("HARNESS_HOME")
        self.old_worktrees = os.environ.get("HARNESS_WORKTREE_ROOT")
        self.old_quiet = os.environ.pop("HARNESS_QUIET", None)
        os.environ["HARNESS_HOME"] = str(self.home)
        os.environ["HARNESS_WORKTREE_ROOT"] = str(self.root / "worktrees")

    def tearDown(self):
        if self.old_home is None:
            os.environ.pop("HARNESS_HOME", None)
        else:
            os.environ["HARNESS_HOME"] = self.old_home
        if self.old_worktrees is None:
            os.environ.pop("HARNESS_WORKTREE_ROOT", None)
        else:
            os.environ["HARNESS_WORKTREE_ROOT"] = self.old_worktrees
        if self.old_quiet is not None:
            os.environ["HARNESS_QUIET"] = self.old_quiet
        self.temporary.cleanup()

    def git(self, *args, cwd=None, check=True):
        return subprocess.run(
            ["git", "-C", str(cwd or self.repo), *args], check=check,
            capture_output=True, text=True,
        )

    def create_worktree(self, repo, name, branch, base):
        dest, run = harness.create_managed_worktree(repo, name, branch, base, fetch=False)
        if run.returncode:
            raise SystemExit(run.stderr)
        return dest

    def remove_worktree(self, repo, dest, branch, revision):
        status, detail = harness.remove_managed_worktree_exact(repo, dest, branch, revision)
        if status:
            raise SystemExit(detail)

    def create(self, name="tone-down"):
        return drafts.create(
            self.repo, name, "installed", self.config,
            self.create_worktree, self.remove_worktree,
        )

    def checkpoint(self, name, revision, key, files=None, config=None):
        return drafts.checkpoint(
            self.repo, name, revision, key, files=files, config=config,
            check_command=[sys.executable, "-c", "raise SystemExit(0)"],
        )

    def test_create_is_managed_and_copies_config_without_touching_live_state(self):
        live_config = self.config.read_bytes()
        live_checkout = (self.repo / "README.md").read_bytes()
        live_projection = (self.repo / "projection.txt").read_bytes()

        created = self.create()

        path = Path(created["path"])
        self.assertTrue(path.is_dir())
        self.assertEqual(path.parent, (self.root / "worktrees" / "project").resolve())
        self.assertEqual(created["branch"], "draft/tone-down")
        self.assertEqual(self.config.read_bytes(), live_config)
        self.assertEqual((self.repo / "README.md").read_bytes(), live_checkout)
        self.assertEqual((self.repo / "projection.txt").read_bytes(), live_projection)
        self.assertFalse((path / ".agent-harness" / "draft-config.json").exists())
        private = drafts._paths(path)
        self.assertEqual(private["config"].read_bytes(), live_config)
        self.assertEqual(private["config"].stat().st_mode & 0o777, 0o600)
        self.assertEqual([item["name"] for item in drafts.list_drafts(self.repo)], ["tone-down"])

    def test_create_accepts_only_an_exact_release_tag_as_an_alternate_base(self):
        self.git("tag", "v0.1.0")
        created = drafts.create(
            self.repo, "release", "v0.1.0", self.config,
            self.create_worktree, self.remove_worktree,
        )
        self.assertEqual(created["base"], "v0.1.0")
        self.assertEqual(created["base_revision"], drafts._revision(self.repo, "refs/tags/v0.1.0"))
        # A second commit, so HEAD~1 resolves (to the tagged commit) and is refused as an expression.
        self.git("commit", "-q", "--allow-empty", "-m", "second")
        self.assertEqual(drafts._revision(self.repo, "HEAD~1"), created["base_revision"])
        with self.assertRaises(drafts.DraftError) as invalid:
            drafts.create(
                self.repo, "escape", "HEAD~1", self.config,
                self.create_worktree, self.remove_worktree,
            )
        self.assertEqual(invalid.exception.code, "invalid-base")

    def test_checkpoint_is_versioned_exactly_once_and_live_files_remain_unchanged(self):
        created = self.create()
        live_config = self.config.read_bytes()
        live_readme = (self.repo / "README.md").read_bytes()
        live_projection = (self.repo / "projection.txt").read_bytes()
        changed_config = b'{"identity":{"name":"A Different Name"}}\n'

        saved = self.checkpoint(
            "tone-down", created["revision"], "save-1",
            files={"README.md": b"draft\n"}, config=changed_config,
        )

        self.assertNotEqual(saved["revision"], created["revision"])
        self.assertFalse(saved["replayed"])
        self.assertEqual(self.config.read_bytes(), live_config)
        self.assertEqual((self.repo / "README.md").read_bytes(), live_readme)
        self.assertEqual((self.repo / "projection.txt").read_bytes(), live_projection)
        replay = self.checkpoint(
            "tone-down", created["revision"], "save-1",
            files={"README.md": b"draft\n"}, config=changed_config,
        )
        self.assertTrue(replay["replayed"])
        self.assertEqual(replay["revision"], saved["revision"])
        with self.assertRaisesRegex(drafts.DraftError, "different save") as conflict:
            self.checkpoint(
                "tone-down", saved["revision"], "save-1", files={"README.md": b"other\n"},
            )
        self.assertEqual(conflict.exception.code, "idempotency-conflict")
        with self.assertRaisesRegex(drafts.DraftError, "reload") as stale:
            self.checkpoint("tone-down", created["revision"], "save-2", files={"README.md": b"other\n"})
        self.assertEqual(stale.exception.code, "stale-revision")
        record = drafts.diff(self.repo, "tone-down")
        self.assertIn("+draft", record["source_patch"])
        self.assertIn("A Different Name", record["config_patch"])
        self.assertTrue(record["nothing_applied"])

    def test_checkpoint_refuses_a_source_digest_change_inside_the_writer_lock(self):
        created = self.create()
        path = Path(created["path"])
        original = (path / "README.md").read_bytes()
        expected = __import__("hashlib").sha256(original).hexdigest()
        (path / "README.md").write_text("external buffer\n", encoding="utf-8")
        self.git("add", "README.md", cwd=path)
        self.git("commit", "-qm", "external module change", cwd=path)
        state = drafts._read_state(path)
        state["revision"] = drafts._revision(path)
        drafts._atomic_json(drafts._paths(path)["state"], state)
        with self.assertRaises(drafts.DraftError) as refused:
            drafts.checkpoint(
                self.repo, "tone-down", state["revision"], "digest-conflict",
                files={"README.md": b"editor buffer\n"},
                expected_digests={"README.md": expected},
                check_command=[sys.executable, "-c", "raise SystemExit(0)"],
            )
        self.assertEqual(refused.exception.code, "stale-source")
        self.assertEqual((path / "README.md").read_text(encoding="utf-8"), "external buffer\n")

    def test_descriptor_anchored_write_cannot_follow_a_swapped_parent_symlink(self):
        created = self.create()
        path = Path(created["path"])
        parent = path / "nested"
        parent.mkdir()
        source = parent / "module.md"
        source.write_text("inside\n", encoding="utf-8")
        outside = Path(self.temporary.name) / "outside"
        outside.mkdir()
        (outside / "module.md").write_text("outside\n", encoding="utf-8")
        with drafts._anchored_target(path, "nested/module.md") as (descriptor, leaf):
            before = drafts._capture_target_at(descriptor, leaf, "nested/module.md")
            held = path / "held-parent"
            parent.rename(held)
            parent.symlink_to(outside, target_is_directory=True)
            drafts._write_target_at(
                descriptor, leaf, "nested/module.md", b"anchored\n", before,
            )
        self.assertEqual((outside / "module.md").read_text(encoding="utf-8"), "outside\n")
        self.assertEqual((held / "module.md").read_text(encoding="utf-8"), "anchored\n")

    def test_checkpoint_keeps_its_parent_anchor_when_the_path_is_swapped(self):
        created = self.create()
        seeded = self.checkpoint(
            "tone-down", created["revision"], "seed-nested",
            files={"nested/module.md": b"inside\n"},
        )
        path = Path(created["path"])
        parent = path / "nested"
        held = path / "held-parent"
        outside = self.root / "outside"
        outside.mkdir()
        (outside / "module.md").write_text("outside\n", encoding="utf-8")
        original_atomic_json = drafts._atomic_json
        swapped = False

        def swap_after_journal(target, value):
            nonlocal swapped
            original_atomic_json(target, value)
            if target == drafts._paths(path)["journal"] and not swapped:
                swapped = True
                parent.rename(held)
                parent.symlink_to(outside, target_is_directory=True)

        with mock.patch.object(drafts, "_atomic_json", side_effect=swap_after_journal):
            with self.assertRaises(drafts.DraftError):
                drafts.checkpoint(
                    self.repo, "tone-down", seeded["revision"], "swapped-parent",
                    files={"nested/module.md": b"candidate\n"},
                    check_command=[sys.executable, "-c", "raise SystemExit(0)"],
                )
        self.assertEqual((outside / "module.md").read_text(encoding="utf-8"), "outside\n")
        self.assertEqual((held / "module.md").read_text(encoding="utf-8"), "inside\n")

    def test_checkpoint_validation_timeout_rolls_back_with_stable_code(self):
        created = self.create()
        path = Path(created["path"])
        original_run = subprocess.run

        def timeout_check(command, *args, **kwargs):
            if command[:2] == [sys.executable, "-c"]:
                raise subprocess.TimeoutExpired(command, kwargs.get("timeout", 600))
            return original_run(command, *args, **kwargs)

        with mock.patch.object(drafts.subprocess, "run", side_effect=timeout_check):
            with self.assertRaises(drafts.DraftError) as refused:
                drafts.checkpoint(
                    self.repo, "tone-down", created["revision"], "timed-out-check",
                    files={"README.md": b"candidate\n"},
                    check_command=[sys.executable, "-c", "raise SystemExit(0)"],
                )
        self.assertEqual(refused.exception.code, "check-timeout")
        self.assertEqual((path / "README.md").read_text(encoding="utf-8"), "base\n")
        self.assertFalse(drafts._paths(path)["journal"].exists())

    def test_checkpoint_revalidates_leaf_content_immediately_before_replace(self):
        created = self.create()
        path = Path(created["path"])
        original_atomic_json = drafts._atomic_json
        changed = False

        def change_after_journal(target, value):
            nonlocal changed
            original_atomic_json(target, value)
            if target == drafts._paths(path)["journal"] and not changed:
                changed = True
                (path / "README.md").write_text("external edit\n", encoding="utf-8")

        with mock.patch.object(drafts, "_atomic_json", side_effect=change_after_journal):
            with self.assertRaises(drafts.DraftError) as refused:
                drafts.checkpoint(
                    self.repo, "tone-down", created["revision"], "leaf-race",
                    files={"README.md": b"candidate\n"},
                    check_command=[sys.executable, "-c", "raise SystemExit(0)"],
                )
        self.assertEqual(refused.exception.code, "stale-source")
        self.assertEqual((path / "README.md").read_text(encoding="utf-8"), "external edit\n")

    def test_checkpoint_revalidates_again_after_preparing_the_atomic_file(self):
        created = self.create()
        path = Path(created["path"])
        original_capture = drafts._capture_target_at
        captures = 0

        def change_before_replace(parent, leaf, display, allow_symlink=False):
            nonlocal captures
            if display == "README.md":
                captures += 1
                if captures == 3:
                    (path / "README.md").write_text("last-moment external edit\n", encoding="utf-8")
            return original_capture(parent, leaf, display, allow_symlink)

        with mock.patch.object(drafts, "_capture_target_at", side_effect=change_before_replace):
            with self.assertRaises(drafts.DraftError) as refused:
                drafts.checkpoint(
                    self.repo, "tone-down", created["revision"], "atomic-leaf-race",
                    files={"README.md": b"candidate\n"},
                    check_command=[sys.executable, "-c", "raise SystemExit(0)"],
                )
        self.assertEqual(refused.exception.code, "stale-source")
        self.assertEqual((path / "README.md").read_text(encoding="utf-8"),
                         "last-moment external edit\n")

    def test_post_validation_mutation_is_preserved_and_unrelated_index_state_survives(self):
        created = self.create()
        path = Path(created["path"])
        unrelated = path / "projection.txt"
        original_run = subprocess.run

        def mutate_during_check(command, *args, **kwargs):
            if command[:2] == [sys.executable, "-c"]:
                (path / "README.md").write_text("external during validation\n", encoding="utf-8")
                unrelated.write_text("staged elsewhere\n", encoding="utf-8")
                self.git("add", "projection.txt", cwd=path)
                return subprocess.CompletedProcess(command, 0, "", "")
            return original_run(command, *args, **kwargs)

        with mock.patch.object(drafts.subprocess, "run", side_effect=mutate_during_check):
            with self.assertRaises(drafts.DraftError) as refused:
                drafts.checkpoint(
                    self.repo, "tone-down", created["revision"], "post-check-race",
                    files={"README.md": b"candidate\n"},
                    check_command=[sys.executable, "-c", "raise SystemExit(0)"],
                )
        self.assertEqual(refused.exception.code, "stale-source")
        self.assertEqual((path / "README.md").read_text(encoding="utf-8"),
                         "external during validation\n")
        staged = self.git("diff", "--cached", "--name-only", cwd=path).stdout.splitlines()
        self.assertEqual(staged, ["projection.txt"])
        self.assertFalse(drafts._paths(path)["journal"].exists())

    def test_checkpoint_preserves_executable_mode_under_restrictive_umask(self):
        created = self.create()
        path = Path(created["path"])
        executable = path / "tool.sh"
        executable.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
        executable.chmod(0o755)
        self.git("add", "tool.sh", cwd=path)
        self.git("commit", "-qm", "add tool", cwd=path)
        state = drafts._read_state(path)
        state["revision"] = drafts._revision(path)
        drafts._atomic_json(drafts._paths(path)["state"], state)
        prior_umask = os.umask(0o077)
        try:
            self.checkpoint(
                "tone-down", state["revision"], "mode-save",
                files={"tool.sh": b"#!/bin/sh\necho saved\n"},
            )
        finally:
            os.umask(prior_umask)
        self.assertEqual(executable.stat().st_mode & 0o777, 0o755)

    def test_commit_timeout_after_commit_recovers_instead_of_rolling_back(self):
        created = self.create()
        path = Path(created["path"])
        original_git = drafts._git
        fired = []

        # The checkpoint takes effect when `update-ref` moves the branch; time out just after it.
        def commit_then_timeout(repo, *args, **kwargs):
            if args and args[0] == "update-ref":
                moved = original_git(repo, *args, **kwargs)
                fired.append(moved.returncode)
                raise subprocess.TimeoutExpired(["git", args[0]], 120)
            return original_git(repo, *args, **kwargs)

        with mock.patch.object(drafts, "_git", side_effect=commit_then_timeout):
            saved = drafts.checkpoint(
                self.repo, "tone-down", created["revision"], "uncertain-commit",
                files={"README.md": b"committed\n"},
                check_command=[sys.executable, "-c", "raise SystemExit(0)"],
            )
        self.assertEqual(fired, [0], "the timeout was never injected after the ref moved")
        self.assertNotEqual(saved["revision"], created["revision"])
        self.assertEqual(drafts._revision(path), saved["revision"])
        self.assertEqual((path / "README.md").read_text(encoding="utf-8"), "committed\n")
        self.assertEqual(drafts._read_state(path)["revision"], saved["revision"])
        self.assertFalse(drafts._paths(path)["journal"].exists())

    def test_a_failed_check_restores_the_draft_and_writes_no_checkpoint(self):
        created = self.create()
        path = Path(created["path"])
        with self.assertRaises(drafts.DraftError) as failure:
            drafts.checkpoint(
                self.repo, "tone-down", created["revision"], "bad-save",
                files={"new.txt": b"not kept\n"}, config=b'{"bad":true}\n',
                check_command=[sys.executable, "-c", "raise SystemExit(7)"],
            )
        self.assertEqual(failure.exception.code, "check-failed")
        self.assertFalse((path / "new.txt").exists())
        self.assertEqual(drafts._revision(path), created["revision"])
        self.assertFalse(drafts._paths(path)["journal"].exists())
        self.assertEqual(drafts._paths(path)["config"].read_bytes(), self.config.read_bytes())

    def test_a_config_write_that_fails_after_its_replace_restores_the_before_image(self):
        created = self.create()
        path = Path(created["path"])
        config_path = drafts._paths(path)["config"]
        real = drafts._atomic_bytes

        def replace_then_fail(target, content, mode=0o600):
            real(target, content, mode)
            if target == config_path and content == b'{"rejected":true}\n':
                raise OSError("directory sync failed")

        with mock.patch.object(drafts, "_atomic_bytes", side_effect=replace_then_fail):
            with self.assertRaises(OSError):
                self.checkpoint("tone-down", created["revision"], "sync-fails",
                                config=b'{"rejected":true}\n')
        self.assertEqual(config_path.read_bytes(), self.config.read_bytes())
        self.assertFalse(drafts._paths(path)["journal"].exists())
        self.assertEqual(drafts._revision(path), created["revision"])

    def test_a_save_of_a_non_ascii_path_commits_under_default_quoting(self):
        created = self.create()
        saved = self.checkpoint("tone-down", created["revision"], "accented",
                                files={"caf\u00e9.md": b"accent\n"})
        path = Path(created["path"])
        self.assertEqual(drafts._revision(path), saved["revision"])
        self.assertEqual(drafts._tree_entry(path, saved["revision"], "caf\u00e9.md")[0], "100644")

    def test_diff_pairs_the_source_and_configuration_of_one_checkpoint(self):
        created = self.create()
        real = drafts._text_diff
        raced = []

        def save_between_reads(before, after, *names):
            if not raced:
                raced.append(self.checkpoint(
                    "tone-down", created["revision"], "race", files={"race.txt": b"race\n"},
                    config=b'{"identity":{"name":"Raced"}}\n'))
            return real(before, after, *names)

        with mock.patch.object(drafts, "_text_diff", side_effect=save_between_reads):
            shown = drafts.diff(self.repo, "tone-down")
        self.assertEqual(shown["draft"]["revision"], raced[0]["revision"])
        self.assertIn("race.txt", shown["source_patch"])
        self.assertIn("Raced", shown["config_patch"])

    def test_invalid_configuration_is_refused_before_the_draft_changes(self):
        created = self.create()
        path = Path(created["path"])
        with self.assertRaises(drafts.DraftError) as failure:
            self.checkpoint("tone-down", created["revision"], "bad-config", config=b"[1, 2]")
        self.assertEqual(failure.exception.code, "invalid-config")
        self.assertEqual(drafts._revision(path), created["revision"])
        self.assertEqual(drafts._paths(path)["config"].read_bytes(), self.config.read_bytes())

    def test_recovery_completes_a_commit_before_returning_an_exact_retry(self):
        created = self.create()
        path = Path(created["path"])
        content = b"recovered\n"
        digest = drafts._request_digest({"README.md": content}, None)
        journal = {
            "schema_version": 1,
            "key": "recover-1",
            "digest": digest,
            "base_revision": created["revision"],
            "files": [{
                "path": "README.md",
                "before": {"kind": "file", "mode": 0o644, "content": drafts._encoded(b"base\n")},
            }],
            "config_before": drafts._encoded(self.config.read_bytes()),
            "config_after": drafts._encoded(self.config.read_bytes()),
            "request_identity": "module-request-identity",
            "canonical_response": {
                "valid": True, "saved": True, "result": None,
                "content_digest": "canonical-content",
            },
        }
        drafts._atomic_json(drafts._paths(path)["journal"], journal)
        (path / "README.md").write_bytes(content)
        self.git("add", "README.md", cwd=path)
        message = (
            "chore(draft): checkpoint tone-down\n\n"
            "Draft-Idempotency-Key: recover-1\n"
            "Draft-Request-Digest: " + digest + "\n"
        )
        self.git("commit", "-qm", message, cwd=path)

        recovered = self.checkpoint(
            "tone-down", created["revision"], "recover-1", files={"README.md": content},
        )

        self.assertTrue(recovered["replayed"])
        self.assertEqual(recovered["revision"], drafts._revision(path))
        self.assertFalse(drafts._paths(path)["journal"].exists())
        response = drafts.replay_request_response(
            self.repo, "tone-down", "recover-1", "module-request-identity",
        )
        self.assertTrue(response["saved"])
        self.assertEqual(response["content_digest"], "canonical-content")
        self.assertTrue(response["result"]["replayed"])
        self.assertEqual(response["result"]["revision"], recovered["revision"])

    def test_public_recovery_preserves_a_divergent_edit_from_an_unfinished_journal(self):
        created = self.create()
        path = Path(created["path"])
        before = {"kind": "file", "mode": (path / "README.md").stat().st_mode & 0o777,
                  "content": drafts._encoded(b"base\n")}
        candidate = {"kind": "file", "mode": before["mode"],
                     "content": drafts._encoded(b"candidate\n")}
        journal = {
            "schema_version": 1,
            "key": "interrupted-save",
            "digest": drafts._request_digest({"README.md": b"candidate\n"}, None),
            "base_revision": created["revision"],
            "files": [{"path": "README.md", "before": before, "after": candidate}],
            "config_before": drafts._encoded(self.config.read_bytes()),
            "config_after": drafts._encoded(self.config.read_bytes()),
        }
        drafts._atomic_json(drafts._paths(path)["journal"], journal)
        (path / "README.md").write_text("third-party edit\n", encoding="utf-8")

        drafts.read_config(self.repo, "tone-down")
        recovered, state = drafts.find(self.repo, "tone-down")

        self.assertEqual(recovered, path)
        self.assertEqual(state["revision"], created["revision"])
        self.assertEqual((path / "README.md").read_text(encoding="utf-8"),
                         "third-party edit\n")
        self.assertFalse(drafts._paths(path)["journal"].exists())

    def test_installed_drift_rebases_cleanly_and_updates_the_base(self):
        created = self.create()
        saved = self.checkpoint(
            "tone-down", created["revision"], "save-1", files={"draft.txt": b"draft\n"},
        )
        (self.repo / "installed.txt").write_text("new installed state\n", encoding="utf-8")
        self.git("add", "installed.txt")
        self.git("commit", "-qm", "installed update")

        before = drafts.list_drafts(self.repo)[0]
        self.assertTrue(before["behind_installed"])
        self.assertTrue(before["can_rebase"])
        rebased = drafts.rebase(self.repo, "tone-down")

        self.assertFalse(rebased["behind_installed"])
        self.assertEqual(rebased["base_revision"], drafts._revision(self.repo))
        self.assertNotEqual(rebased["revision"], saved["revision"])
        self.assertTrue((Path(rebased["path"]) / "installed.txt").is_file())

    def test_git_components_are_rejected_case_insensitively_before_filesystem_access(self):
        for relative in (".git/config", ".GIT/config", "nested/.GiT/config"):
            with self.subTest(relative=relative), mock.patch.object(
                Path, "is_symlink", side_effect=AssertionError("filesystem accessed"),
            ):
                with self.assertRaises(drafts.DraftError) as failure:
                    drafts._safe_target(self.repo, relative)
            self.assertEqual(failure.exception.code, "invalid-path")

    def test_checkpoint_preserves_executable_mode_on_success_and_failed_check(self):
        executable = self.repo / "bin" / "harness"
        executable.parent.mkdir()
        executable.write_bytes(b"#!/bin/sh\nexit 0\n")
        executable.chmod(0o755)
        self.git("add", "bin/harness")
        self.git("commit", "-qm", "add executable")
        created = self.create()
        path = Path(created["path"])

        saved = self.checkpoint(
            "tone-down", created["revision"], "executable-success",
            files={"bin/harness": b"#!/bin/sh\nexit 1\n"},
        )
        self.assertEqual((path / "bin" / "harness").stat().st_mode & 0o777, 0o755)
        before = (path / "bin" / "harness").read_bytes()
        with self.assertRaises(drafts.DraftError) as failure:
            drafts.checkpoint(
                self.repo, "tone-down", saved["revision"], "executable-failure",
                files={"bin/harness": None},
                check_command=[sys.executable, "-c", "raise SystemExit(7)"],
            )
        self.assertEqual(failure.exception.code, "check-failed")
        self.assertEqual((path / "bin" / "harness").read_bytes(), before)
        self.assertEqual((path / "bin" / "harness").stat().st_mode & 0o777, 0o755)

    def test_safe_symlink_delete_is_opt_in_and_failed_check_restores_it(self):
        os.symlink("README.md", self.repo / "readme-link")
        self.git("add", "readme-link")
        self.git("commit", "-qm", "add safe symlink")
        created = self.create()
        path = Path(created["path"])
        with self.assertRaises(drafts.DraftError) as refused:
            self.checkpoint(
                "tone-down", created["revision"], "symlink-refused",
                files={"readme-link": None},
            )
        self.assertEqual(refused.exception.code, "symlink-path")
        with self.assertRaises(drafts.DraftError) as failure:
            drafts.checkpoint(
                self.repo, "tone-down", created["revision"], "symlink-rollback",
                files={"readme-link": None}, safe_symlinks=["readme-link"],
                check_command=[sys.executable, "-c", "raise SystemExit(7)"],
            )
        self.assertEqual(failure.exception.code, "check-failed")
        self.assertTrue((path / "readme-link").is_symlink())
        self.assertEqual(os.readlink(path / "readme-link"), "README.md")
        saved = drafts.checkpoint(
            self.repo, "tone-down", created["revision"], "symlink-delete",
            files={"readme-link": None}, safe_symlinks=["readme-link"],
            check_command=[sys.executable, "-c", "raise SystemExit(0)"],
        )
        self.assertFalse((path / "readme-link").is_symlink())
        self.assertFalse((path / "readme-link").exists())
        self.assertEqual((path / "README.md").read_text(encoding="utf-8"), "base\n")
        self.assertNotEqual(saved["revision"], created["revision"])

    def test_create_failure_removes_worktree_branch_and_private_config(self):
        private_config = b'{"token":"not-a-real-secret-marker"}\n'
        self.config.write_bytes(private_config)
        original = drafts._atomic_json

        def fail_state(path, value):
            if path.name == "state.json":
                raise OSError("injected state failure")
            return original(path, value)

        with mock.patch.object(drafts, "_atomic_json", side_effect=fail_state):
            with self.assertRaises(drafts.DraftError) as failure:
                self.create("failed")
        self.assertEqual(failure.exception.code, "create-failed")
        self.assertFalse((self.root / "worktrees" / "project" / "draft-failed").exists())
        self.assertNotIn("draft/failed", self.git("branch", "--format=%(refname:short)").stdout.split())
        admin = self.repo / ".git" / "worktrees"
        if admin.exists():
            for candidate in admin.rglob("*"):
                if candidate.is_file():
                    self.assertNotIn(private_config, candidate.read_bytes())

    def test_the_create_lock_is_released_after_a_failed_create(self):
        with mock.patch.object(drafts, "_atomic_json", side_effect=OSError("injected state failure")):
            with self.assertRaises(drafts.DraftError):
                self.create("failed")
        with drafts.create_lock(self.repo, 0):
            pass
        self.assertEqual(self.create("failed")["name"], "failed")

    def test_a_create_that_waits_out_the_lock_is_refused_busy(self):
        with drafts.create_lock(self.repo, 0):
            with self.assertRaises(drafts.DraftError) as refused:
                drafts.create(self.repo, "waited", "installed", self.config,
                              self.create_worktree, self.remove_worktree, lock_timeout=0.2)
        self.assertEqual(refused.exception.code, "busy")
        self.assertIn("another draft is being created", str(refused.exception))
        self.assertNotIn("draft/waited", self.git("branch", "--format=%(refname:short)").stdout.split())

    def test_two_creates_of_one_name_yield_one_draft_and_one_refusal(self):
        entered, release = threading.Event(), threading.Event()
        results = {}

        def slow_worktree(repo, name, branch, base):
            entered.set()
            release.wait(30)
            return self.create_worktree(repo, name, branch, base)

        def run(label, make_worktree):
            try:
                results[label] = drafts.create(self.repo, "twin", "installed", self.config,
                                               make_worktree, self.remove_worktree, lock_timeout=30)
            except drafts.DraftError as exc:
                results[label] = exc

        first = threading.Thread(target=run, args=("first", slow_worktree))
        first.start()
        self.assertTrue(entered.wait(30), "the first create never started")
        second = threading.Thread(target=run, args=("second", self.create_worktree))
        second.start()
        second.join(0.5)
        # The second waits on the lock instead of racing the first's checkout.
        self.assertTrue(second.is_alive())
        release.set()
        first.join(30)
        second.join(30)
        self.assertEqual(results["first"]["name"], "twin")
        self.assertIsInstance(results["second"], drafts.DraftError)
        self.assertEqual(results["second"].code, "create-failed")
        self.assertEqual([item["name"] for item in drafts.list_drafts(self.repo)], ["twin"])
        self.assertEqual(drafts.find(self.repo, "twin")[1]["draft_id"], results["first"]["draft_id"])

    def test_discard_waits_out_the_create_lock_and_refuses_busy(self):
        created = self.create("held")
        with mock.patch.object(drafts, "CREATE_LOCK_TIMEOUT", 0.2), drafts.create_lock(self.repo, 0):
            with self.assertRaises(drafts.DraftError) as refused:
                drafts.discard(self.repo, "held", self.remove_worktree)
        self.assertEqual(refused.exception.code, "busy")
        self.assertIn("created or removed", str(refused.exception))
        self.assertTrue(Path(created["path"]).is_dir())
        drafts.discard(self.repo, "held", self.remove_worktree)
        self.assertFalse(Path(created["path"]).exists())

    def test_discard_takes_the_create_lock_before_the_draft_lock(self):
        self.create("ordered")
        lock_path = drafts._common_dir(self.repo) / drafts.CREATE_LOCK
        real_locked, seen = drafts._locked, []

        def checked(worktree):
            with open(lock_path, "a", encoding="utf-8") as probe:
                try:
                    fcntl.flock(probe, fcntl.LOCK_EX | fcntl.LOCK_NB)
                except BlockingIOError:
                    seen.append("create lock held")
                else:
                    fcntl.flock(probe, fcntl.LOCK_UN)
                    seen.append("create lock free")
            return real_locked(worktree)

        with mock.patch.object(drafts, "_locked", side_effect=checked):
            drafts.discard(self.repo, "ordered", self.remove_worktree)
        self.assertEqual(seen, ["create lock held"])

    def test_a_create_lock_that_cannot_be_opened_is_a_draft_error(self):
        (drafts._common_dir(self.repo) / drafts.CREATE_LOCK).mkdir()
        with self.assertRaises(drafts.DraftError) as failed:
            self.create("unopened")
        self.assertEqual(failed.exception.code, "git-failed")
        self.assertIn("could not open the draft create lock", str(failed.exception))
        self.assertNotIn("draft/unopened", self.git("branch", "--format=%(refname:short)").stdout.split())

    def test_prunable_registered_worktree_does_not_break_valid_draft_lookup(self):
        created = self.create()
        stale, result = harness.create_managed_worktree(
            self.repo, "stale", "stale-branch", created["revision"], fetch=False,
        )
        self.assertEqual(result.returncode, 0)
        shutil.rmtree(stale)

        self.assertEqual([item["name"] for item in drafts.list_drafts(self.repo)], ["tone-down"])
        self.assertEqual(drafts.find(self.repo, "tone-down")[1]["draft_id"], created["draft_id"])

    def test_worktree_removed_after_listing_does_not_break_draft_lookup(self):
        created = self.create()
        vanished = self.root / "worktrees" / "removed-by-another-session"
        real = drafts._registered_worktrees

        def listing(repo):
            yield vanished
            yield from real(repo)

        with mock.patch.object(drafts, "_registered_worktrees", side_effect=listing):
            self.assertEqual(drafts.find(self.repo, "tone-down")[1]["draft_id"], created["draft_id"])
            self.assertEqual([item["name"] for item in drafts.list_drafts(self.repo)], ["tone-down"])

    def test_git_failure_in_a_present_draft_checkout_still_raises_during_listing(self):
        created = self.create()
        (Path(created["path"]) / ".git").write_text("gitdir: /nonexistent\n", encoding="utf-8")

        with self.assertRaises(drafts.DraftError) as raised:
            drafts.list_drafts(self.repo)
        self.assertEqual(raised.exception.code, "git-failed")

    def test_discard_refuses_external_commit_and_branch_move_race(self):
        created = self.create()
        path = Path(created["path"])
        (path / "external.txt").write_text("external\n", encoding="utf-8")
        self.git("add", "external.txt", cwd=path)
        self.git("commit", "-qm", "external commit", cwd=path)
        with self.assertRaises(drafts.DraftError) as stale:
            drafts.discard(self.repo, "tone-down", self.remove_worktree)
        self.assertEqual(stale.exception.code, "stale-revision")

        self.git("reset", "--hard", created["revision"], cwd=path)
        tree = self.git("rev-parse", "HEAD^{tree}", cwd=path).stdout.strip()
        moved = self.git("commit-tree", tree, "-m", "moved branch").stdout.strip()
        original_git = harness._git

        def race(repo, *args, **kwargs):
            if args[:2] == ("update-ref", "-d"):
                original_git(repo, "update-ref", "refs/heads/draft/tone-down", moved, capture=True)
            return original_git(repo, *args, **kwargs)

        with mock.patch.object(harness, "_git", side_effect=race):
            with self.assertRaises(drafts.DraftError) as raced:
                drafts.discard(self.repo, "tone-down", self.remove_worktree)
        self.assertEqual(raced.exception.code, "discard-failed")
        self.assertEqual(self.git("rev-parse", "draft/tone-down").stdout.strip(), moved)
        self.assertTrue(path.exists())

    def test_discard_refuses_a_locked_worktree_before_touching_its_branch(self):
        created = self.create()
        path = Path(created["path"])
        self.git("worktree", "lock", str(path))
        with self.assertRaises(drafts.DraftError) as locked:
            drafts.discard(self.repo, "tone-down", self.remove_worktree)
        self.assertEqual(locked.exception.code, "discard-failed")
        self.assertIn("locked", str(locked.exception))
        self.assertEqual(self.git("rev-parse", "draft/tone-down").stdout.strip(), created["revision"])
        self.assertEqual(self.git("symbolic-ref", "--short", "HEAD", cwd=path).stdout.strip(),
                         "draft/tone-down")
        self.git("worktree", "unlock", str(path))
        drafts.discard(self.repo, "tone-down", self.remove_worktree)
        self.assertFalse(path.exists())
        self.assertNotEqual(self.git("rev-parse", "--verify", "--quiet", "draft/tone-down",
                                     check=False).returncode, 0)

    def test_a_failed_worktree_removal_restores_the_branch_so_discard_can_retry(self):
        created = self.create()
        path = Path(created["path"])
        original_git = harness._git

        def refuse_removal(repo, *args, **kwargs):
            if args[:1] == ("read-tree",):
                return subprocess.CompletedProcess(args, 128, "", "fatal: simulated refusal")
            return original_git(repo, *args, **kwargs)

        with mock.patch.object(harness, "_git", side_effect=refuse_removal):
            with self.assertRaises(drafts.DraftError) as failed:
                drafts.discard(self.repo, "tone-down", self.remove_worktree)
        self.assertEqual(failed.exception.code, "discard-failed")
        self.assertEqual(str(failed.exception), "fatal: simulated refusal")
        self.assertEqual(self.git("rev-parse", "draft/tone-down").stdout.strip(), created["revision"])
        self.assertEqual(self.git("symbolic-ref", "--short", "HEAD", cwd=path).stdout.strip(),
                         "draft/tone-down")
        drafts.discard(self.repo, "tone-down", self.remove_worktree)
        self.assertFalse(path.exists())

    def registered(self):
        out = self.git("worktree", "list", "--porcelain").stdout
        return [Path(line[len("worktree "):]).resolve() for line in out.splitlines()
                if line.startswith("worktree ")]

    def cached_draft(self):
        """A draft whose checkout holds one cache file the removal check will see."""
        (self.repo / ".gitignore").write_text("__pycache__/\n*.log\n", encoding="utf-8")
        self.git("add", ".gitignore")
        self.git("commit", "-qm", "ignore caches")
        created = self.create()
        path = Path(created["path"])
        (path / "__pycache__").mkdir()
        (path / "__pycache__" / "seen.pyc").write_text("bytecode\n", encoding="utf-8")
        return created, path

    def test_discard_keeps_and_names_files_that_appear_after_the_check(self):
        _, path = self.cached_draft()

        def plant(dest):
            (dest / "notes.log").write_text("ignored, unseen\n", encoding="utf-8")
            (dest / "scratch.txt").write_text("untracked, unseen\n", encoding="utf-8")
            (dest / "__pycache__" / "late.pyc").write_text("inside a seen cache\n", encoding="utf-8")

        with mock.patch.object(harness, "after_removal_check", side_effect=plant):
            result = drafts.discard(self.repo, "tone-down", harness._draft_remove_worktree)
        self.assertEqual(result["discarded"], "tone-down")
        self.assertEqual(result["kept"], [str(path / "notes.log"), str(path / "scratch.txt")])
        self.assertEqual(sorted(p.name for p in path.iterdir()), ["notes.log", "scratch.txt"])
        self.assertNotIn(path.resolve(), self.registered())
        self.assertNotEqual(self.git("rev-parse", "--verify", "--quiet", "draft/tone-down",
                                     check=False).returncode, 0)

    def test_discard_refuses_a_tracked_file_edited_after_the_check_and_deletes_nothing(self):
        created, path = self.cached_draft()

        def edit(dest):
            (dest / "README.md").write_text("edited after the check\n", encoding="utf-8")

        with mock.patch.object(harness, "after_removal_check", side_effect=edit):
            with self.assertRaises(drafts.DraftError) as refused:
                drafts.discard(self.repo, "tone-down", harness._draft_remove_worktree)
        self.assertEqual(refused.exception.code, "discard-failed")
        self.assertIn("README.md", str(refused.exception))
        self.assertEqual((path / "README.md").read_text(encoding="utf-8"), "edited after the check\n")
        self.assertTrue((path / "projection.txt").exists())
        self.assertTrue((path / "__pycache__" / "seen.pyc").exists())
        self.assertIn(path.resolve(), self.registered())
        self.assertEqual(self.git("rev-parse", "draft/tone-down").stdout.strip(), created["revision"])
        self.assertEqual(self.git("symbolic-ref", "--short", "HEAD", cwd=path).stdout.strip(),
                         "draft/tone-down")

    def test_a_clean_discard_leaves_no_folder_branch_or_registration(self):
        _, path = self.cached_draft()
        result = drafts.discard(self.repo, "tone-down", harness._draft_remove_worktree)
        self.assertEqual(result["kept"], [])
        self.assertFalse(path.exists())
        self.assertNotIn(path.resolve(), self.registered())
        self.assertNotIn("draft/tone-down", self.git("branch", "--format=%(refname:short)").stdout.split())

    def test_a_discard_failing_after_deletion_says_what_was_removed_and_restores_the_branch(self):
        created, path = self.cached_draft()
        revision = drafts._revision(path)
        real = harness._git

        def unregister_fails(cwd, *args, **kwargs):
            if args[:2] == ("worktree", "remove"):
                return subprocess.CompletedProcess(args, 1, "", "fatal: simulated failure")
            return real(cwd, *args, **kwargs)

        with mock.patch.object(harness, "_git", side_effect=unregister_fails):
            with self.assertRaises(drafts.DraftError) as failed:
                drafts.discard(self.repo, "tone-down", harness._draft_remove_worktree)
        message = str(failed.exception)
        self.assertEqual(failed.exception.code, "discard-failed")
        self.assertNotIn("refusing", message)
        self.assertNotIn("could not be restored", message)
        self.assertIn("deleted the tracked files", message)
        self.assertIn("still registered", message)
        self.assertIn("branch draft/tone-down was restored at " + revision, message)
        self.assertFalse(path.exists())
        self.assertEqual(self.git("rev-parse", "draft/tone-down").stdout.strip(), revision)

    def test_human_discard_output_names_the_kept_files(self):
        _, path = self.cached_draft()
        old_repo = harness.REPO
        harness.REPO = self.repo
        self.addCleanup(setattr, harness, "REPO", old_repo)

        def plant(dest):
            (dest / "scratch.txt").write_text("untracked, unseen\n", encoding="utf-8")

        output = StringIO()
        with mock.patch.object(harness, "after_removal_check", side_effect=plant), redirect_stdout(output):
            self.assertEqual(harness.main(["draft", "discard", "tone-down"]), 0)
        self.assertIn(str(path / "scratch.txt"), output.getvalue())

    def test_discard_is_serialized_by_the_draft_writer_lock(self):
        created = self.create()
        lock = drafts._paths(Path(created["path"]))["lock"]
        lock.parent.mkdir(parents=True, exist_ok=True)
        with open(lock, "a", encoding="utf-8") as stream:
            fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
            with self.assertRaises(drafts.DraftError) as busy:
                drafts.discard(self.repo, "tone-down", self.remove_worktree)
        self.assertEqual(busy.exception.code, "busy")
        self.assertTrue(Path(created["path"]).exists())

    def test_rebase_stops_on_conflict_and_discard_refuses_it(self):
        created = self.create()
        self.checkpoint(
            "tone-down", created["revision"], "save-1", files={"README.md": b"draft line\n"},
        )
        (self.repo / "README.md").write_text("installed line\n", encoding="utf-8")
        self.git("add", "README.md")
        self.git("commit", "-qm", "conflicting installed update")

        with self.assertRaises(drafts.DraftError) as conflict:
            drafts.rebase(self.repo, "tone-down")
        self.assertEqual(conflict.exception.code, "rebase-conflict")
        self.assertTrue(drafts.list_drafts(self.repo)[0]["rebase_conflicted"])
        with self.assertRaises(drafts.DraftError):
            drafts.discard(self.repo, "tone-down", self.remove_worktree)

    def conflicted_draft(self):
        """A draft whose rebase onto the installed revision stopped on a README conflict."""
        created = self.create()
        saved = self.checkpoint(
            "tone-down", created["revision"], "save-1", files={"README.md": b"draft line\n"},
        )
        (self.repo / "README.md").write_text("installed line\n", encoding="utf-8")
        self.git("add", "README.md")
        self.git("commit", "-qm", "conflicting installed update")
        with self.assertRaises(drafts.DraftError) as conflict:
            drafts.rebase(self.repo, "tone-down")
        self.assertEqual(conflict.exception.code, "rebase-conflict")
        self.assertIn("citizen draft rebase tone-down --continue", str(conflict.exception))
        self.assertIn("--abort", str(conflict.exception))
        return Path(created["path"]), saved["revision"]

    def resolve(self, path):
        (path / "README.md").write_text("resolved line\n", encoding="utf-8")
        self.git("add", "README.md", cwd=path)

    def finish_by_hand(self, path):
        self.resolve(path)
        self.git("-c", "core.editor=true", "rebase", "--continue", cwd=path)
        self.assertFalse(drafts._rebase_in_progress(path))

    def state(self, path):
        return json.loads(drafts._paths(path)["state"].read_text(encoding="utf-8"))

    def assert_refused(self, code, call, *args, **kwargs):
        with self.assertRaises(drafts.DraftError) as refused:
            call(*args, **kwargs)
        self.assertEqual(refused.exception.code, code)

    def test_rebase_continue_finishes_once_the_resolution_is_staged(self):
        path, saved = self.conflicted_draft()
        installed = drafts._revision(self.repo)
        self.assertEqual(self.state(path)["pending_rebase"], {"onto": installed, "from": saved})
        self.assert_refused("rebase-conflict", drafts.rebase, self.repo, "tone-down", "continue")
        self.resolve(path)

        rebased = drafts.rebase(self.repo, "tone-down", "continue")

        self.assertEqual(rebased["base_revision"], installed)
        self.assertEqual(rebased["base"], "installed")
        self.assertTrue(rebased["state_matches_checkout"])
        self.assertFalse(rebased["rebase_conflicted"])
        self.assertNotIn("pending_rebase", self.state(path))
        self.assertEqual((path / "README.md").read_text(encoding="utf-8"), "resolved line\n")
        self.assertTrue((drafts._paths(path)["snapshots"] / (rebased["revision"] + ".json")).is_file())

        saved_again = self.checkpoint(
            "tone-down", rebased["revision"], "save-2", files={"draft.txt": b"after\n"},
        )
        (self.repo / "installed.txt").write_text("later installed state\n", encoding="utf-8")
        self.git("add", "installed.txt")
        self.git("commit", "-qm", "later installed update")
        again = drafts.rebase(self.repo, "tone-down")
        self.assertNotEqual(again["revision"], saved_again["revision"])
        self.assertEqual(again["base_revision"], drafts._revision(self.repo))
        drafts.discard(self.repo, "tone-down", self.remove_worktree)
        self.assertFalse(path.exists())

    def test_rebase_continue_adopts_a_rebase_finished_by_hand(self):
        path, _ = self.conflicted_draft()
        installed = drafts._revision(self.repo)
        self.finish_by_hand(path)

        described = drafts.list_drafts(self.repo)[0]
        self.assertTrue(described["rebase_conflicted"])
        self.assertFalse(described["can_rebase"])
        self.assert_refused("rebase-conflict", self.checkpoint, "tone-down", described["revision"],
                            "save-2", files={"draft.txt": b"blocked\n"})
        self.assert_refused("rebase-conflict", drafts.rebase, self.repo, "tone-down")
        self.assert_refused("rebase-conflict", drafts.discard, self.repo, "tone-down", self.remove_worktree)

        adopted = drafts.rebase(self.repo, "tone-down", "continue")

        self.assertEqual(adopted["base_revision"], installed)
        self.assertEqual(adopted["revision"], drafts._revision(path))
        self.assertFalse(adopted["rebase_conflicted"])
        self.assertNotIn("pending_rebase", self.state(path))

    def test_rebase_continue_refuses_a_checkout_it_cannot_recognise(self):
        path, saved = self.conflicted_draft()
        self.finish_by_hand(path)
        before = self.state(path)

        self.git("checkout", "-q", "-b", "elsewhere", cwd=path)
        self.assert_refused("stale-revision", drafts.rebase, self.repo, "tone-down", "continue")
        self.git("checkout", "-q", "draft/tone-down", cwd=path)
        (path / "loose.txt").write_text("loose\n", encoding="utf-8")
        self.assert_refused("stale-revision", drafts.rebase, self.repo, "tone-down", "continue")
        (path / "loose.txt").unlink()
        self.git("reset", "-q", "--keep", saved, cwd=path)
        self.assert_refused("stale-revision", drafts.rebase, self.repo, "tone-down", "continue")

        self.assertEqual(self.state(path), before)

    def test_rebase_continue_refuses_commits_the_draft_never_held(self):
        path, _ = self.conflicted_draft()
        self.finish_by_hand(path)
        self.git("commit", "-q", "--allow-empty", "-m", "extra commit", cwd=path)
        self.assert_refused("stale-revision", drafts.rebase, self.repo, "tone-down", "continue")

    def test_rebase_abort_returns_to_the_saved_revision(self):
        for finished in (False, True):
            with self.subTest(finished_by_hand=finished):
                path, saved = self.conflicted_draft()
                if finished:
                    self.finish_by_hand(path)

                aborted = drafts.rebase(self.repo, "tone-down", "abort")

                self.assertEqual(drafts._revision(path), saved)
                self.assertFalse(drafts._rebase_in_progress(path))
                self.assertTrue(aborted["state_matches_checkout"])
                self.assertFalse(aborted["rebase_conflicted"])
                self.assertTrue(aborted["can_rebase"])
                self.assertNotIn("pending_rebase", self.state(path))
                self.assertEqual((path / "README.md").read_text(encoding="utf-8"), "draft line\n")
                drafts.discard(self.repo, "tone-down", self.remove_worktree)
                self.git("reset", "-q", "--keep", "HEAD~1")

    def test_rebase_abort_returns_a_draft_moved_without_a_record(self):
        created = self.create()
        path = Path(created["path"])
        (path / "README.md").write_text("hand edit\n", encoding="utf-8")
        self.git("commit", "-qam", "hand edit", cwd=path)
        self.assert_refused("stale-revision", drafts.rebase, self.repo, "tone-down")
        (path / "loose.txt").write_text("loose\n", encoding="utf-8")
        self.assert_refused("dirty-draft", drafts.rebase, self.repo, "tone-down", "abort")
        (path / "loose.txt").unlink()

        aborted = drafts.rebase(self.repo, "tone-down", "abort")

        self.assertEqual(drafts._revision(path), created["revision"])
        self.assertTrue(aborted["state_matches_checkout"])
        self.assertNotIn("pending_rebase", self.state(path))

    def test_state_without_a_pending_rebase_behaves_as_before(self):
        created = self.create()
        path = Path(created["path"])
        self.checkpoint("tone-down", created["revision"], "save-1", files={"README.md": b"draft line\n"})
        self.assertNotIn("pending_rebase", self.state(path))
        self.assertFalse(drafts.list_drafts(self.repo)[0]["rebase_conflicted"])
        (self.repo / "README.md").write_text("installed line\n", encoding="utf-8")
        self.git("add", "README.md")
        self.git("commit", "-qm", "conflicting installed update")
        # A rebase started by hand leaves no record, as every rebase did before the record existed.
        self.git("rebase", "main", cwd=path, check=False)
        self.assertTrue(drafts._rebase_in_progress(path))
        self.assertTrue(drafts.list_drafts(self.repo)[0]["rebase_conflicted"])
        self.assert_refused("rebase-conflict", drafts.discard, self.repo, "tone-down", self.remove_worktree)
        self.resolve(path)
        with self.assertRaises(drafts.DraftError) as refused:
            drafts.rebase(self.repo, "tone-down", "continue")
        self.assertEqual(refused.exception.code, "stale-revision")
        self.assertIn("citizen draft rebase tone-down --abort", str(refused.exception))
        # Refused before git ran: the hand-started rebase is untouched, the resolution still staged.
        self.assertTrue(drafts._rebase_in_progress(path))
        self.assertEqual(self.git("diff", "--cached", "--name-only", cwd=path).stdout.strip(), "README.md")
        aborted = drafts.rebase(self.repo, "tone-down", "abort")
        self.assertFalse(drafts._rebase_in_progress(path))
        self.assertEqual(drafts._revision(path), self.state(path)["revision"])
        self.assertTrue(aborted["state_matches_checkout"])
        self.assertEqual((path / "README.md").read_text(encoding="utf-8"), "draft line\n")

    def test_rebase_refused_before_it_starts_leaves_no_rebase_to_finish(self):
        created = self.create()
        path = Path(created["path"])
        self.checkpoint("tone-down", created["revision"], "save-1", files={"draft.txt": b"draft\n"})
        (self.repo / "installed.txt").write_text("installed\n", encoding="utf-8")
        self.git("add", "installed.txt")
        self.git("commit", "-qm", "installed update")
        hook = self.repo / ".git" / "hooks" / "pre-rebase"
        hook.parent.mkdir(parents=True, exist_ok=True)
        hook.write_text("#!/bin/sh\necho 'pre-rebase hook refused' >&2\nexit 1\n", encoding="utf-8")
        hook.chmod(0o755)
        saved = self.state(path)["revision"]

        with self.assertRaises(drafts.DraftError) as refused:
            drafts.rebase(self.repo, "tone-down")

        self.assertEqual(refused.exception.code, "git-failed")
        self.assertIn("pre-rebase hook refused", str(refused.exception))
        self.assertNotIn("pending_rebase", self.state(path))
        self.assertEqual(drafts._revision(path), saved)
        self.assertFalse(drafts.list_drafts(self.repo)[0]["rebase_conflicted"])
        hook.unlink()
        rebased = drafts.rebase(self.repo, "tone-down")
        self.assertEqual(rebased["base_revision"], drafts._revision(self.repo))

    def test_rebase_continue_opens_no_editor_when_git_editor_is_set(self):
        path, _ = self.conflicted_draft()
        self.resolve(path)
        with mock.patch.dict(os.environ, {"GIT_EDITOR": "false"}):
            rebased = drafts.rebase(self.repo, "tone-down", "continue")
        self.assertFalse(drafts._rebase_in_progress(path))
        self.assertTrue(rebased["state_matches_checkout"])
        self.assertNotIn("pending_rebase", self.state(path))

    def test_rebase_cli_passes_continue_and_abort_through(self):
        old_repo = harness.REPO
        harness.REPO = self.repo
        self.addCleanup(setattr, harness, "REPO", old_repo)
        for flags, action in (([], None), (["--continue"], "continue"), (["--abort"], "abort")):
            with self.subTest(flags=flags), mock.patch.object(
                drafts, "rebase", return_value={"name": "cli", "path": "draft-path"},
            ) as rebase, redirect_stdout(StringIO()):
                self.assertEqual(harness.main(["draft", "rebase", "cli", *flags, "--json"]), 0)
            rebase.assert_called_once_with(mock.ANY, "cli", action)
        with redirect_stdout(StringIO()), mock.patch("sys.stderr", StringIO()):
            with self.assertRaises(SystemExit) as both:
                harness.main(["draft", "rebase", "cli", "--continue", "--abort"])
        self.assertEqual(both.exception.code, 2)

    def test_json_cli_uses_the_domain_and_discard_removes_worktree_and_branch(self):
        old_repo = harness.REPO
        harness.REPO = self.repo
        self.addCleanup(setattr, harness, "REPO", old_repo)
        output = StringIO()
        with redirect_stdout(output):
            self.assertEqual(harness.main(["draft", "create", "cli", "--json"]), 0)
        created = json.loads(output.getvalue())
        path = Path(created["path"])
        self.checkpoint("cli", created["revision"], "save-1", files={"cli.txt": b"cli\n"})

        output = StringIO()
        with redirect_stdout(output):
            self.assertEqual(harness.main(["draft", "list", "--json"]), 0)
        self.assertEqual(json.loads(output.getvalue())["drafts"][0]["name"], "cli")
        output = StringIO()
        with redirect_stdout(output):
            self.assertEqual(harness.main(["draft", "diff", "cli", "--json"]), 0)
        self.assertIn("cli.txt", json.loads(output.getvalue())["source_patch"])
        output = StringIO()
        with redirect_stdout(output):
            self.assertEqual(harness.main(["draft", "discard", "cli", "--json"]), 0)
        self.assertEqual(json.loads(output.getvalue())["discarded"], "cli")
        self.assertFalse(path.exists())
        self.assertNotIn("draft/cli", self.git("branch", "--format=%(refname:short)").stdout.split())

    def assert_settled(self, path):
        self.assertEqual(self.git("status", "--porcelain", "--untracked-files=all", cwd=path).stdout, "")
        self.assertFalse(drafts._paths(path)["journal"].exists())
        self.assertEqual([entry.name for entry in path.iterdir() if entry.name.startswith(".draft-")], [])

    def fail_index_reset(self, error):
        original_git = drafts._git
        failed = []

        def reset_fails_once(repo, *args, **kwargs):
            if args[:1] == ("reset",) and "HEAD" not in args and not failed:
                failed.append(args)
                raise error
            return original_git(repo, *args, **kwargs)

        return mock.patch.object(drafts, "_git", side_effect=reset_fails_once), failed

    def test_failed_index_reset_after_ref_advance_is_recovered_with_config_presence(self):
        self.config.unlink()
        created = self.create()
        path = Path(created["path"])
        self.assertFalse(drafts._read_state(path)["config_present"])
        patched, failed = self.fail_index_reset(drafts.DraftError("git-failed", "index locked"))
        with patched:
            saved = self.checkpoint("tone-down", created["revision"], "reset-fails",
                                    files={"README.md": b"committed\n"}, config=b"{}\n")
        self.assertTrue(failed)
        self.assertFalse(saved["replayed"])
        self.assert_settled(path)
        state = drafts._read_state(path)
        self.assertEqual(state["revision"], saved["revision"])
        self.assertTrue(state["config_present"])
        following = self.checkpoint("tone-down", saved["revision"], "after-reset",
                                    files={"README.md": b"second\n"})
        self.assertEqual(drafts._revision(path), following["revision"])

    def test_crash_before_index_reset_is_completed_by_the_next_save(self):
        class Crash(BaseException):
            pass

        created = self.create()
        path = Path(created["path"])
        patched, failed = self.fail_index_reset(Crash())
        with patched, self.assertRaises(Crash):
            self.checkpoint("tone-down", created["revision"], "crashed",
                            files={"README.md": b"committed\n"})
        self.assertTrue(failed)
        self.assertTrue(drafts._paths(path)["journal"].exists())
        advanced = drafts._revision(path)
        self.assertNotEqual(advanced, created["revision"])

        following = self.checkpoint("tone-down", advanced, "after-crash",
                                    files={"README.md": b"second\n"})

        self.assertEqual(following["revision"], drafts._revision(path))
        self.assert_settled(path)
        replayed = self.checkpoint("tone-down", created["revision"], "crashed",
                                   files={"README.md": b"committed\n"})
        self.assertEqual((replayed["revision"], replayed["replayed"]), (advanced, True))

    def test_crash_between_backup_and_publish_restores_the_module_from_its_backup(self):
        class Crash(BaseException):
            pass

        created = self.create()
        path = Path(created["path"])
        with mock.patch.object(drafts, "_publish_prepared_at", side_effect=Crash()), \
                self.assertRaises(Crash):
            self.checkpoint("tone-down", created["revision"], "crash-publish",
                            files={"README.md": b"candidate\n"})
        self.assertFalse((path / "README.md").exists())
        backups = [entry for entry in path.iterdir() if entry.name.startswith(".draft-backup-")]
        self.assertEqual([entry.read_bytes() for entry in backups], [b"base\n"])

        drafts.read_config(self.repo, "tone-down")

        self.assertEqual((path / "README.md").read_bytes(), b"base\n")
        self.assert_settled(path)
        saved = self.checkpoint("tone-down", created["revision"], "after-publish-crash",
                                files={"README.md": b"candidate\n"})
        self.assertEqual((path / "README.md").read_bytes(), b"candidate\n")
        self.assertEqual(drafts._revision(path), saved["revision"])

    def test_recovery_keeps_a_sibling_backup_with_identical_bytes(self):
        class Crash(BaseException):
            pass

        created = self.create()
        path = Path(created["path"])
        with mock.patch.object(drafts, "_publish_prepared_at", side_effect=Crash()), \
                self.assertRaises(Crash):
            self.checkpoint("tone-down", created["revision"], "crash-sibling",
                            files={"README.md": b"candidate\n"})
        own = [entry for entry in path.iterdir() if entry.name.startswith(".draft-backup-")]
        self.assertEqual(len(own), 1)
        sibling = path / (drafts._temporary_prefix("backup", "OTHER.md") + "kept")
        sibling.write_bytes(b"base\n")
        os.chmod(sibling, own[0].stat().st_mode & 0o7777)

        drafts.read_config(self.repo, "tone-down")

        self.assertEqual((path / "README.md").read_bytes(), b"base\n")
        self.assertEqual(sibling.read_bytes(), b"base\n")
        self.assertEqual([entry.name for entry in path.iterdir() if entry.name.startswith(".draft-")],
                         [sibling.name])

    def test_unexpected_publish_error_keeps_the_backup_and_rolls_the_module_back(self):
        created = self.create()
        path = Path(created["path"])
        original = drafts._publish_prepared_at
        calls = []

        def fail_first(*args):
            calls.append(args)
            if len(calls) == 1:
                raise RuntimeError("boom")
            return original(*args)

        with mock.patch.object(drafts, "_publish_prepared_at", side_effect=fail_first), \
                self.assertRaises(RuntimeError):
            self.checkpoint("tone-down", created["revision"], "unexpected-publish",
                            files={"README.md": b"candidate\n"})
        self.assertEqual((path / "README.md").read_bytes(), b"base\n")
        self.assertEqual(drafts._revision(path), created["revision"])
        self.assert_settled(path)

    def test_check_failure_detail_is_path_aliased_and_bounded(self):
        created = self.create()
        path = Path(created["path"])
        script = ("import os, sys; sys.stderr.write(os.getcwd() + ' ' + os.path.realpath('.') + ' '"
                  " + os.environ['HARNESS_HOME'] + ' ' + 'x' * 50000); raise SystemExit(3)")
        with tempfile.TemporaryDirectory() as home:
            environment = dict(os.environ, HARNESS_HOME=home)
            with self.assertRaises(drafts.DraftError) as failure:
                drafts.checkpoint(
                    self.repo, "tone-down", created["revision"], "noisy-check",
                    files={"README.md": b"candidate\n"},
                    check_command=[sys.executable, "-c", script], check_environment=environment,
                )
        detail = str(failure.exception)
        self.assertEqual(failure.exception.code, "check-failed")
        self.assertLessEqual(len(detail), drafts.bounded_text.__globals__["MAX_MESSAGE_CHARS"])
        self.assertTrue(detail.endswith("[truncated]"))
        self.assertTrue(detail.startswith("<draft> <draft> <check-home> xxx"))
        for internal in (str(path), os.path.realpath(str(path)), home, os.path.realpath(home),
                         tempfile.gettempdir()):
            self.assertNotIn(internal, detail)


if __name__ == "__main__":
    unittest.main()
