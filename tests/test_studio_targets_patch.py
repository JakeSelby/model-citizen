"""A dirty worktree's patch is carried as bytes into its target snapshot."""
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "lib"))

from harness_core.studio import targets  # noqa: E402


def git(repo, *args):
    done = subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True,
                          check=False)
    if done.returncode:
        raise AssertionError(done.stderr or done.stdout)
    return done.stdout.strip()


class WorktreePatchBytesTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name).resolve()
        self.repo = self.root / "repo"
        self.repo.mkdir()
        git(self.repo, "init", "--quiet", "-b", "main")
        git(self.repo, "config", "user.name", "Target Test")
        git(self.repo, "config", "user.email", "target.invalid")
        git(self.repo, "config", "core.autocrlf", "false")
        (self.repo / "crlf.txt").write_bytes(b"one\r\ntwo\r\n")
        (self.repo / "latin.txt").write_bytes(b"caf\xe9\n")
        git(self.repo, "add", ".")
        git(self.repo, "commit", "--quiet", "-m", "initial")

    def test_crlf_and_non_utf8_edits_survive_the_snapshot(self):
        (self.repo / "crlf.txt").write_bytes(b"one\r\nchanged\r\n")
        (self.repo / "latin.txt").write_bytes(b"na\xefve\n")
        source = self.root / "source"
        revision, dirty = targets._snapshot_worktree(self.repo, source)
        self.assertTrue(dirty)
        self.assertEqual((source / "crlf.txt").read_bytes(), b"one\r\nchanged\r\n")
        self.assertEqual((source / "latin.txt").read_bytes(), b"na\xefve\n")
        self.assertEqual(git(source, "rev-parse", "HEAD"), revision)


if __name__ == "__main__":
    unittest.main()
