# SPDX-License-Identifier: MIT
"""Draft lookup survives an unrelated worktree vanishing while the list is being read."""
import contextlib
import json
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import test_harness  # noqa: F401  loads the repository library path
from harness_core.studio import drafts

REGISTERED_WORKTREES = drafts._registered_worktrees


def git(cwd, *args):
    subprocess.run(["git", "-C", str(cwd), *args], check=True, capture_output=True, text=True)


class VanishingWorktreeTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        self.repo = self.root / "repo"
        self.repo.mkdir()
        git(self.repo, "init", "-q", "-b", "main")
        git(self.repo, "config", "user.name", "Test")
        git(self.repo, "config", "user.email", "test" + "@" + "example.invalid")
        (self.repo / "README.md").write_text("base\n", encoding="utf-8")
        git(self.repo, "add", ".")
        git(self.repo, "commit", "-qm", "initial")
        self.draft = self.root / "draft"
        git(self.repo, "worktree", "add", "-q", "-b", "draft", str(self.draft))
        state_dir = Path(subprocess.run(
            ["git", "-C", str(self.draft), "rev-parse", "--absolute-git-dir"],
            check=True, capture_output=True, text=True).stdout.strip()) / drafts.STATE_DIR
        state_dir.mkdir()
        head = subprocess.run(["git", "-C", str(self.draft), "rev-parse", "HEAD"],
                              check=True, capture_output=True, text=True).stdout.strip()
        (state_dir / "state.json").write_text(json.dumps({
            "schema_version": drafts.SCHEMA_VERSION, "name": "kept", "draft_id": "kept-id",
            "branch": "draft", "base_ref": "main", "base_revision": head, "revision": head,
            "created_at": "2026-09-29T00:00:00+00:00",
        }), encoding="utf-8")
        self.other = self.root / "other"
        git(self.repo, "worktree", "add", "-q", "-b", "other", str(self.other))

    def listing_then_removing_other(self):
        """List every worktree, then delete the unrelated one before it is probed."""
        listed = list(REGISTERED_WORKTREES(self.repo))
        self.assertIn(self.other, listed)
        shutil.rmtree(str(self.other))
        return iter([self.other] + [path for path in listed if path != self.other])

    def test_find_skips_a_worktree_removed_after_listing(self):
        with mock.patch.object(drafts, "_registered_worktrees",
                               lambda repo: self.listing_then_removing_other()):
            worktree, state = drafts.find(self.repo, "kept")
        self.assertEqual(worktree, self.draft)
        self.assertEqual(state["draft_id"], "kept-id")

    def test_list_skips_a_worktree_removed_after_listing(self):
        described = []

        def describe(repo, worktree, **_known):
            described.append(worktree)
            return {"name": "kept", "draft_id": "kept-id"}

        with mock.patch.object(drafts, "_registered_worktrees",
                               lambda repo: self.listing_then_removing_other()), \
                mock.patch.object(drafts, "describe", describe):
            listed = drafts.list_drafts(self.repo)
        self.assertEqual([item["draft_id"] for item in listed], ["kept-id"])
        # Only the surviving draft is described; the vanished worktree never reaches describe.
        self.assertEqual(described, [self.draft])

    def give_other_a_state_then_remove_it_after_the_probe(self):
        """Other is a draft too; its checkout vanishes after the listing names it."""
        admin = Path(subprocess.run(
            ["git", "-C", str(self.other), "rev-parse", "--absolute-git-dir"],
            check=True, capture_output=True, text=True).stdout.strip()) / drafts.STATE_DIR
        admin.mkdir()
        (admin / "state.json").write_text(json.dumps({
            "schema_version": drafts.SCHEMA_VERSION, "name": "gone", "draft_id": "gone-id",
        }), encoding="utf-8")
        def listing_then_removing(repo):
            shutil.rmtree(str(self.other))
            return iter([self.other, self.draft])

        return (mock.patch.object(drafts, "_registered_worktrees", listing_then_removing),
                contextlib.nullcontext())

    def test_find_skips_a_draft_whose_checkout_vanishes_before_its_state_is_read(self):
        listing, probe = self.give_other_a_state_then_remove_it_after_the_probe()
        with listing, probe:
            worktree, state = drafts.find(self.repo, "kept")
        self.assertEqual((worktree, state["draft_id"]), (self.draft, "kept-id"))

    def test_list_skips_a_draft_whose_checkout_vanishes_before_it_is_described(self):
        listing, probe = self.give_other_a_state_then_remove_it_after_the_probe()
        with listing, probe:
            listed = drafts.list_drafts(self.repo)
        self.assertEqual([(item["draft_id"], item["path"]) for item in listed],
                         [("kept-id", str(self.draft))])

    def scanning_then_removing_the_state_of_other(self):
        """Other is a draft when the scan lists it; its state file is gone before it is read,
        as when another session is partway through discarding it. Its checkout is still there."""
        state = Path(subprocess.run(
            ["git", "-C", str(self.other), "rev-parse", "--absolute-git-dir"],
            check=True, capture_output=True, text=True).stdout.strip()) / drafts.STATE_DIR / "state.json"
        state.parent.mkdir()
        real = drafts._draft_checkouts

        def scan(repo):
            # There for every scan, gone before every read.
            state.write_text(json.dumps({
                "schema_version": drafts.SCHEMA_VERSION, "name": "gone", "draft_id": "gone-id",
            }), encoding="utf-8")
            listed = list(real(repo))
            self.assertIn(self.other, [worktree for worktree, _admin in listed])
            state.unlink()
            # The one being removed is read first, so a failure on it would hide the rest.
            return iter(sorted(listed, key=lambda item: item[0] != self.other))

        return mock.patch.object(drafts, "_draft_checkouts", scan)

    def test_a_draft_whose_state_goes_after_the_scan_does_not_fail_the_others(self):
        # A third worktree that never held a draft is registered throughout.
        git(self.repo, "worktree", "add", "-q", "-b", "plain", str(self.root / "plain"))
        with self.scanning_then_removing_the_state_of_other():
            listed = drafts.list_drafts(self.repo)
            self.assertEqual([(item["draft_id"], item["path"]) for item in listed],
                             [("kept-id", str(self.draft))])
            worktree, state = drafts.find(self.repo, "kept")
            self.assertEqual((worktree, state["draft_id"]), (self.draft, "kept-id"))
            self.assertEqual(drafts.read_config(self.repo, "kept")["draft"]["draft_id"], "kept-id")
            # The one whose state went is not a draft any more: not found, not an error.
            with self.assertRaises(drafts.DraftError) as caught:
                drafts.find(self.repo, "gone")
            self.assertEqual(caught.exception.code, "not-found")
            removed = []
            discarded = drafts.discard(
                self.repo, "kept",
                lambda repo, worktree, branch, revision: removed.append((worktree, branch)))
        self.assertEqual(discarded["discarded"], "kept")
        self.assertEqual(removed, [(self.draft, "draft")])
        self.assertTrue(self.other.is_dir())

    def test_a_listed_draft_whose_state_cannot_be_read_still_fails(self):
        """Only a state file that is gone is skipped; one that is there and unreadable is not."""
        state = drafts._paths(self.draft)["state"]
        state.write_text("{not json", encoding="utf-8")
        for lookup in (lambda: drafts.find(self.repo, "kept"), lambda: drafts.list_drafts(self.repo)):
            with self.assertRaises(drafts.DraftError) as caught:
                lookup()
            self.assertEqual(caught.exception.code, "not-a-draft")

    def test_the_named_draft_is_still_refused_once_found_if_its_state_then_goes(self):
        """After the lookup names a draft, losing its state is that draft's own failure."""
        real = drafts.find

        def found_then_emptied(repo, name):
            worktree, state = real(repo, name)
            drafts._paths(worktree)["state"].unlink()
            return worktree, state

        with mock.patch.object(drafts, "find", found_then_emptied):
            with self.assertRaises(drafts.DraftError) as caught:
                drafts.read_config(self.repo, "kept")
        self.assertEqual(caught.exception.code, "not-a-draft")

    def _listing_failing(self, times):
        """`_git` whose worktree listing exits 128 `times` times, as it does mid-removal."""
        real, left = drafts._git, [times]

        def git_tripped(repo, *args, **kwargs):
            if args[:2] == ("worktree", "list") and left[0]:
                left[0] -= 1
                failed = subprocess.CompletedProcess(
                    ["git"], 128, "", "fatal: Invalid path '.git/worktrees': No such file")
                if kwargs.get("check", True):
                    raise drafts.DraftError("git-failed", failed.stderr)
                return failed
            return real(repo, *args, **kwargs)

        return mock.patch.object(drafts, "_git", side_effect=git_tripped)

    def test_a_listing_tripped_by_another_removal_is_asked_again(self):
        with self._listing_failing(2), mock.patch.object(drafts.time, "sleep"):
            listed = [Path(path).resolve() for path in drafts._registered_worktrees(self.repo)]
        self.assertIn(self.draft, listed)

    def test_a_listing_that_keeps_failing_is_still_refused(self):
        with self._listing_failing(drafts.LISTING_ATTEMPTS), \
                mock.patch.object(drafts.time, "sleep"), \
                self.assertRaises(drafts.DraftError) as raised:
            list(drafts._registered_worktrees(self.repo))
        self.assertEqual(raised.exception.code, "git-failed")

    def test_a_present_checkout_that_git_refuses_fails_only_when_it_holds_a_draft(self):
        (self.other / ".git").write_text("gitdir: " + str(self.root / "missing") + "\n",
                                         encoding="utf-8")
        with mock.patch.object(drafts, "_registered_worktrees",
                               lambda repo: iter([self.other, self.draft])):
            self.assertEqual(drafts.find(self.repo, "kept")[0], self.draft)
        (self.draft / ".git").write_text("gitdir: " + str(self.root / "missing") + "\n",
                                         encoding="utf-8")
        with self.assertRaises(drafts.DraftError) as caught:
            drafts.list_drafts(self.repo)
        self.assertEqual(caught.exception.code, "git-failed")


if __name__ == "__main__":
    unittest.main()
