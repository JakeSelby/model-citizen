"""Discard a test's draft and fail the test if its branch or worktree survives.

Draft branches live in the shared repository, whose refs every worktree sees, so a draft a
test leaves behind makes a later ``draft create`` with the same name fail.

The same sharing means a suite running in another worktree sees this suite's in-flight drafts.
Each test process therefore carries a run token, every test names its drafts through
:func:`draft_name`, which embeds the token, and a leak check counts only the drafts of its own run
(:func:`leaked_drafts`); the scan in ``test_draft_cleanup`` holds every test to it. A child test
process inherits the token through ``RUN_TOKEN_ENV``, and when ``NAME_LOG_ENV`` names a file it
records each name it makes there, so the parent can prove its filter sees the child's drafts.

A test makes a draft with the real CLI through :func:`create_draft`, which has the cleanup in
place before the create starts; the scan holds the tests to that too.
"""
from __future__ import annotations

import contextlib
import os
import re
import secrets
import signal
import subprocess
import sys
import time
import unittest
from pathlib import Path
from typing import Callable, Dict, Iterable, List, Optional, Set

ROOT = Path(__file__).resolve().parents[1]
CLI = ROOT / "bin" / "harness"
# Not HARNESS_ variables: the tests strip those from every environment they build.
RUN_TOKEN_ENV = "DRAFT_SUPPORT_RUN_TOKEN"
NAME_LOG_ENV = "DRAFT_SUPPORT_NAME_LOG"
# Hang guards, not speed checks: on a loaded machine a correct stop or discard can take seconds.
STUDIO_STOP_HANG_GUARD_SECONDS = 60
# As long as the product lets a create or a discard queue behind the others for the repository's
# create lock (`drafts.CREATE_LOCK_TIMEOUT`). Every test process shares that lock, so the wait is the
# suite's traffic and comes on top of the time the command's own work may take.
CREATE_LOCK_WAIT_SECONDS = 60
DRAFT_DISCARD_HANG_GUARD_SECONDS = 60 + CREATE_LOCK_WAIT_SECONDS
REMOVE_ATTEMPTS = 20
# Runs "$@" as the leader of its process group, and kills that group once the writer of the pipe on
# standard input is gone. The runner stops a test file with SIGKILL, which no cleanup survives and
# which does not reach a group of its own; the pipe closes however the test process ends.
_WHILE_WATCHED = """exec 3<&0 </dev/null
{ read -r _ <&3; kill -9 0; } >/dev/null 2>&1 &
exec "$@" 3<&-
"""
# p<pid of the process that minted it>r<random>: unique per process, so no fixed value is usable.
_TOKEN = re.compile(r"^p([0-9]+)r[0-9a-f]{8}$")


def new_run_token() -> str:
    """A token unique to this process and call."""
    return "p%dr%s" % (os.getpid(), secrets.token_hex(4))


def check_token(token: str) -> str:
    """``token`` if it has the minted shape; a ``ValueError`` otherwise."""
    # fullmatch: ``$`` alone also matches before a trailing newline, which no ref name may carry.
    if not isinstance(token, str) or not _TOKEN.fullmatch(token):
        raise ValueError("not a draft run token: %r (mint one with new_run_token)" % (token,))
    return token


def _inherited_token() -> str:
    """This process's token: a fresh one, or the one its parent test process handed down.

    An inherited token must have been minted by this process or its direct parent; anything else,
    such as a value exported once for every run, would let two runs count each other's drafts.
    """
    token = os.environ.get(RUN_TOKEN_ENV)
    if token is None:
        return new_run_token()
    minted_by = int(check_token(token)[1:token.index("r")])
    if minted_by not in (os.getpid(), os.getppid()):
        raise RuntimeError("%s=%s was minted by process %d, not this one or its parent; "
                           "unset it" % (RUN_TOKEN_ENV, token, minted_by))
    return token


RUN_TOKEN = _inherited_token()

# A draft checkpoint is a commit, made as whoever Git says is committing. A hosted runner has no
# Git identity, and `scripts/run_tests.py` hands a test process none either, so a fixture whose
# drafts are checkpointed brings its own.
FIXTURE_IDENTITY = {
    "GIT_AUTHOR_NAME": "Studio Fixture",
    "GIT_AUTHOR_EMAIL": "studio-fixture" + "@" + "example.invalid",
    "GIT_COMMITTER_NAME": "Studio Fixture",
    "GIT_COMMITTER_EMAIL": "studio-fixture" + "@" + "example.invalid",
}


def lend_identity(test: unittest.TestCase,
                  add_cleanup: Optional[Callable[..., object]] = None) -> None:
    """Give this process `FIXTURE_IDENTITY` until `test` ends, for commits made in-process and by
    every child started with a copy of this environment. Call it before the fixture builds one.
    Pass `add_cleanup` (`addClassCleanup`, `unittest.addModuleCleanup`) for a wider fixture."""
    from unittest import mock
    lent = mock.patch.dict(os.environ, FIXTURE_IDENTITY)
    lent.start()
    (add_cleanup or test.addCleanup)(lent.stop)


def draft_name(prefix: str, token: Optional[str] = None) -> str:
    """A unique draft name ``<prefix><token>-<random>`` stamped with this run's token."""
    name = "%s%s-%s" % (prefix, RUN_TOKEN if token is None else check_token(token),
                        secrets.token_hex(4))
    log = os.environ.get(NAME_LOG_ENV)
    if log:
        with open(log, "a", encoding="utf-8") as handle:
            handle.write(name + "\n")
    return name


def owned_by(name: str, prefixes: Iterable[str], token: Optional[str] = None) -> bool:
    """Whether ``name`` is a draft one of ``prefixes`` names for ``token``'s run."""
    token = RUN_TOKEN if token is None else check_token(token)
    return name.startswith(tuple(prefix + token + "-" for prefix in prefixes))


def leaked_drafts(prefixes: Iterable[str], token: Optional[str] = None,
                  repo: Path = ROOT) -> List[str]:
    """The ``draft/*`` branches in ``repo`` that one of ``prefixes`` names for ``token``'s run.

    A sibling suite's drafts carry another token and are not counted.
    """
    prefixes, token = tuple(prefixes), RUN_TOKEN if token is None else check_token(token)
    return sorted(name for name in draft_branches(repo) if owned_by(name, prefixes, token))


def draft_branch_exists(name: str, repo: Path = ROOT) -> bool:
    shown = subprocess.run(
        ["git", "-C", str(repo), "show-ref", "--verify", "--quiet", "refs/heads/draft/" + name],
        capture_output=True, text=True,
    )
    return shown.returncode == 0


def draft_branches(repo: Path = ROOT) -> Set[str]:
    """Every ``draft/*`` branch name in ``repo``'s shared refs."""
    listed = subprocess.run(
        ["git", "-C", str(repo), "for-each-ref", "--format=%(refname:strip=3)", "refs/heads/draft/"],
        capture_output=True, text=True, check=True,
    )
    return set(listed.stdout.split())


def draft_worktree_registered(name: str, repo: Path = ROOT) -> bool:
    # git's listing exits 128 when another process removes the repository's last linked worktree
    # as it reads `.git/worktrees`; the next listing is sound, so only a repeated failure is one.
    for attempt in range(5):
        listed = subprocess.run(
            ["git", "-C", str(repo), "worktree", "list", "--porcelain"],
            capture_output=True, text=True, check=attempt == 4,
        )
        if not listed.returncode:
            break
        time.sleep(0.05)
    return ("branch refs/heads/draft/" + name) in listed.stdout.splitlines()


def discard_draft(
    test: unittest.TestCase,
    name: str,
    env: Dict[str, str],
    stop: Optional[Callable[[], None]] = None,
    attempts: int = 200,
    repo: Path = ROOT,
    missing_ok: bool = False,
    cli: Path = CLI,
) -> None:
    """Stop any writer, discard ``name`` and assert nothing of it is left.

    ``stop`` runs first: a Studio server still finishing a save holds the draft's writer lock,
    and discard correctly refuses a draft that is mid-write. ``missing_ok`` is for a test that
    may already have discarded the draft itself. ``cli`` is the checkout's own entry point, for a
    draft created in a linked worktree.
    """
    if missing_ok and not draft_branch_exists(name, repo) and not draft_worktree_registered(name, repo):
        if stop is not None:
            stop()
        return
    # A quiet CLI prints nothing, which would hide a `busy` refusal from the retry below and
    # the reason for any other refusal from the assertion.
    env = {key: value for key, value in env.items() if key != "HARNESS_QUIET"}
    discarded = None
    # A stop that raises (a Studio that will not exit) must not leave the branch behind, and a
    # discard that then fails must still be reported, alongside the stop's own failure.
    stop_error: Optional[BaseException] = None
    if stop is not None:
        try:
            stop()
        except BaseException as error:
            stop_error = error
    try:
        for _ in range(attempts):
            discarded = subprocess.run(
                [sys.executable, str(cli), "draft", "discard", name, "--json"],
                cwd=repo, env=env, capture_output=True, text=True,
                timeout=DRAFT_DISCARD_HANG_GUARD_SECONDS,
            )
            if discarded.returncode == 0 or '"code": "busy"' not in discarded.stdout:
                break
            time.sleep(0.05)
    except BaseException as error:
        if stop_error is not None and error.__context__ is None:
            error.__context__ = stop_error
        raise
    assert discarded is not None
    try:
        test.assertEqual(discarded.returncode, 0, discarded.stderr or discarded.stdout)
        test.assertFalse(draft_branch_exists(name, repo), f"draft/{name} survived discard")
        test.assertFalse(draft_worktree_registered(name, repo),
                         f"draft-{name} worktree survived discard")
    except AssertionError as failed:
        if stop_error is None:
            raise
        raise AssertionError("%s\n(and stopping the writer first failed: %r)"
                             % (failed, stop_error)) from stop_error
    if stop_error is not None:
        raise stop_error


def register_draft_cleanup(
    test: unittest.TestCase,
    name: str,
    env: Dict[str, str],
    stop: Optional[Callable[[], None]] = None,
    missing_ok: bool = False,
) -> None:
    """Register :func:`discard_draft` as a cleanup for ``test``."""
    test.addCleanup(discard_draft, test, name, env, stop, missing_ok=missing_ok)


def _check_own(name: str) -> None:
    if RUN_TOKEN + "-" not in name:
        raise ValueError("not a draft of this run: %r (name it with draft_name)" % (name,))


def _common_dir(repo: Path) -> Path:
    """The git directory ``repo`` shares with its other working trees; it outlives a linked one."""
    shown = subprocess.run(["git", "-C", str(repo), "rev-parse", "--git-common-dir"],
                           capture_output=True, text=True, check=True)
    return (repo / shown.stdout.strip()).resolve()


def _draft_worktree(name: str, repo: Path) -> Optional[str]:
    """The path registered for draft ``name``, found by its branch or by its directory name: a
    create killed inside ``git worktree add`` can leave one that records no branch yet."""
    listed = subprocess.run(["git", "-C", str(repo), "worktree", "list", "--porcelain"],
                            capture_output=True, text=True, check=True)
    for block in listed.stdout.strip().split("\n\n"):
        lines = block.splitlines()
        path = lines[0][len("worktree "):]
        if Path(path).name == "draft-" + name or "branch refs/heads/draft/" + name in lines:
            return path
    return None


def remove_remains(name: str, repo: Path = ROOT) -> None:
    """Force out whatever is left of the one draft ``name``: its branch and working tree.

    For a create that never finished, which ``draft discard`` cannot find because the draft has no
    state. Only a name carrying this run's token is accepted, so no other run's draft is reachable.
    """
    _check_own(name)
    failed = ""
    # Repeated because a sibling suite can hold the shared repository's ref locks for a moment.
    # The pass after the last attempt only looks, so a removal that worked then is not reported.
    for attempt in range(REMOVE_ATTEMPTS + 1):
        if not repo.exists():
            return
        worktree, branch = _draft_worktree(name, repo), draft_branch_exists(name, repo)
        if worktree is None and not branch:
            return
        if attempt == REMOVE_ATTEMPTS:
            break
        if attempt:
            time.sleep(0.1)
        commands = []
        if worktree is not None:
            # Twice forced: a create killed mid-checkout leaves the working tree locked.
            commands.append(["worktree", "remove", "--force", "--force", worktree])
        if branch:
            commands.append(["branch", "-D", "draft/" + name])
        for command in commands:
            done = subprocess.run(["git", "-C", str(repo), *command], capture_output=True, text=True)
            failed = done.stderr if done.returncode else failed
    raise AssertionError("draft %s could not be removed: %s" % (name, failed))


def create_draft(
    test: unittest.TestCase,
    name: str,
    env: Dict[str, str],
    timeout: float,
    stop: Optional[Callable[[], None]] = None,
    missing_ok: bool = False,
    repo: Path = ROOT,
    cli: Path = CLI,
    add_cleanup: Optional[Callable[..., object]] = None,
) -> "subprocess.CompletedProcess[str]":
    """Run ``draft create <name> --json`` so that nothing of the draft outlives ``test``.

    The cleanup is registered before the create starts. A create that finished is discarded with
    every check in :func:`discard_draft`; one that failed or was killed has its remains removed.
    ``timeout`` bounds the create's own work; its wait for the create lock is allowed on top.
    Pass ``missing_ok`` when the test discards the draft itself, as it must where the draft's home
    is gone before cleanups run, and ``add_cleanup`` (``addClassCleanup``) for a class's draft.
    """
    _check_own(name)
    common = _common_dir(repo)
    finished = False

    def clean_up() -> None:
        try:
            left = draft_branch_exists(name, common) or _draft_worktree(name, common) is not None
            if finished and (left or not missing_ok):
                discard_draft(test, name, env, stop, repo=repo, cli=cli)
            elif stop is not None:
                stop()
        finally:
            remove_remains(name, common)

    (add_cleanup or test.addCleanup)(clean_up)
    argv = [sys.executable, str(cli), "draft", "create", name, "--json"]
    # Its own process group, so a timeout also kills the git it started, which would otherwise go
    # on making the draft while the cleanup removes it.
    watched, alive = os.pipe()
    try:
        try:
            process = subprocess.Popen(["/bin/sh", "-c", _WHILE_WATCHED, "sh", *argv], cwd=repo,
                                       env=env, stdin=watched, stdout=subprocess.PIPE,
                                       stderr=subprocess.PIPE, text=True, start_new_session=True)
        finally:
            os.close(watched)
        with process:
            try:
                stdout, stderr = process.communicate(timeout=timeout + CREATE_LOCK_WAIT_SECONDS)
            except BaseException:
                with contextlib.suppress(ProcessLookupError, PermissionError):
                    os.killpg(process.pid, signal.SIGKILL)
                raise
    finally:
        os.close(alive)
    finished = process.returncode == 0
    return subprocess.CompletedProcess(argv, process.returncode, stdout, stderr)
