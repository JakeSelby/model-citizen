# SPDX-License-Identifier: MIT
"""Environment isolation shared by the tests that run `bin/harness`.

`claude_dir()` prefers `CLAUDE_CONFIG_DIR` over the home a test controls, which is the right
runtime precedence: it is how a profile other than `~/.claude` is synced. It also means a value
inherited from the caller's shell silently overrides a temporary `HOME`, so a sync test writes
the harness into a real profile instead of its own fixture. The suite therefore drops the
variable everywhere it builds an environment, and importing this module drops it from the test
process once, before any test runs.

The same applies to the home. Every hook and harness module resolves its user state (the
decision log, the usage ledger, approvals, intent claims, the session registry) from
`HARNESS_HOME`, else `HOME`, so a test that runs a hook without pointing `HOME` somewhere
temporary appends its rows to the user's real `~/.local/state/agent-harness`. Importing this
module therefore moves the whole test process onto a disposable home, `SUITE_HOME`, with
`HARNESS_*` dropped. A test that sets its own home still does; one that forgets lands here.
`REAL_HOME` is the account's home from the password database, kept so the guard test can prove
nothing reaches it.
"""
import atexit
import contextlib
import fcntl
import os
import pwd
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest

CONFIG_DIR = "CLAUDE_CONFIG_DIR"


def drop_inherited_config_dir():
    """Remove an inherited config dir from this process. Returns the value that was dropped."""
    return os.environ.pop(CONFIG_DIR, None)


def without_config_dir(env=None):
    """A mutable copy of `env` (default `os.environ`) with an inherited config dir removed."""
    clean = dict(os.environ if env is None else env)
    clean.pop(CONFIG_DIR, None)
    return clean


def isolate_home(home, quiet=True):
    """Point `os.environ` at a temporary home: `HOME` set, `HARNESS_*` and the config dir gone.

    Callers save and restore `os.environ` themselves; this only applies the isolation.
    """
    os.environ["HOME"] = str(home)
    for key in list(os.environ):
        if key.startswith("HARNESS_"):
            del os.environ[key]
    drop_inherited_config_dir()
    if quiet:
        os.environ["HARNESS_QUIET"] = "1"


def without_harness_vars(env=None):
    """`without_config_dir`, with the `HARNESS_*` variables dropped as well.

    The base for a subprocess a test drives, so neither the config dir nor a stance set in the
    developer's shell reaches it. The caller adds the home and whatever else it means to set.
    """
    clean = without_config_dir(env)
    for key in [name for name in clean if name.startswith("HARNESS_")]:
        del clean[key]
    return clean


# Git's automatic maintenance can detach a background process that is still writing into `.git`
# when a test removes its temporary repository, so the cleanup fails with "Directory not empty".
# Every git child that inherits this process's environment runs with both settings off.
QUIET_GIT_CONFIG = (("maintenance.auto", "false"), ("gc.auto", "0"))


def quiet_git_maintenance(env=None):
    """Add `QUIET_GIT_CONFIG` to `env` (default `os.environ`) as `GIT_CONFIG_KEY_n` entries.

    Entries already in the environment are kept and these are appended after them. Git uses the
    last value for a key, so a setting is skipped only when it is already that key's last value.
    Returns the environment it changed.
    """
    env = os.environ if env is None else env
    try:
        count = int(env.get("GIT_CONFIG_COUNT", "0"))
    except ValueError:
        count = 0
    last = {}
    for i in range(count):
        last[env.get("GIT_CONFIG_KEY_%d" % i)] = env.get("GIT_CONFIG_VALUE_%d" % i)
    for key, value in QUIET_GIT_CONFIG:
        if last.get(key) != value:
            env["GIT_CONFIG_KEY_%d" % count] = key
            env["GIT_CONFIG_VALUE_%d" % count] = value
            count += 1
    env["GIT_CONFIG_COUNT"] = str(count)
    return env


def real_home():
    """The account's home from the password database: where an unisolated hook would write."""
    return pwd.getpwuid(os.getuid()).pw_dir


def isolate_suite():
    """Point this process at a disposable home for the rest of the run. Returns that home.

    Called once, when this module is first imported; the directory is removed at exit.
    """
    home = tempfile.mkdtemp(prefix="harness-suite-home-")
    atexit.register(shutil.rmtree, home, True)
    for key in [name for name in os.environ if name.startswith("HARNESS_")]:
        del os.environ[key]
    drop_inherited_config_dir()
    os.environ["HOME"] = home
    return home


REAL_HOME = real_home()
SUITE_HOME = isolate_suite()


def stub_presence():
    """No test raises the real Touch ID or password dialog (`harness_core.presence`).

    `MODEL_CITIZEN_PRESENCE_OFF` makes every child process refuse the check, and in this process
    `presence.confirm` answers as a person who said yes, so a test of a spend or apply runs as it
    did; a test of a refusal patches `confirm` to False. A child that must pass runs through
    `presence_support.present_cli`."""
    os.environ["MODEL_CITIZEN_PRESENCE_OFF"] = "1"
    sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "lib"))
    from harness_core import presence
    from unittest import mock

    patch = mock.patch.object(presence, "confirm", return_value=True)
    # Entered, not `start()`ed: a started patch is one `mock.patch.stopall` stops, and a test
    # that cleans up with it would switch the stub off for every test after it.
    patch.__enter__()
    return patch


# `PRESENCE.temp_original` is the real `confirm`, for the tests of the check itself.
PRESENCE = stub_presence()
quiet_git_maintenance()

# Studio tests read only their own fixtures (#1211). Once this module is imported (every
# `unittest discover` run, and any test importing `test_harness` or this module), the guard
# below records every path a Studio test (a `test_studio*.py` file) opens, lists or stats under
# the account's real home, outside this checkout, its Git directory and the interpreter, and
# fails that test when it finishes, whatever order the tests run in. It sees Python-level opens,
# listings (audit events) and stat probes (`os.stat`, `os.lstat`, `os.path.exists`, `isdir`,
# `isfile`, wrapped here); a read made by a subprocess, such as `git -C <path> archive`, is NOT
# covered. A stat probe, which reads no content, is also allowed on the environment the suite
# runs in: an ancestor folder of an allowed root, a `PATH` folder, an executable in one and its
# resolved target, and a working tree this repository's Git directory registers or its ancestors.
# A stat given `dir_fd` and a relative path is resolved against that descriptor's folder. A thread a Studio test starts, and the threads those start, carry its attribution.
# Each row names the test that owns it: the one running on the recording thread, or the one that
# started the thread. A test reports its own rows; a row whose owner has already finished fails
# the next test to finish, Studio or not, or the end of the run, and names that owner. The end of
# the run first joins the non-daemon threads Studio tests left running, within a bound, and fails
# for any still running then: nothing after it could report what such a thread reads.
# A Studio test that found evaluator packs beside the checkout read `~/repos` this way.
# Judging one read resolves its path, a dozen stats of the guard's own, so a test that measures
# the CPU or wall time of code that reads files measures the guard with it. Such a test wraps
# what it measures in `measured`: see there.
CHECKOUT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
STUDIO_TEST_PREFIX = "test_studio"
STUDIO_HOME_TOUCHES = []  # (test file, event, resolved path, owning test id or None)
_HOME = os.path.realpath(REAL_HOME)


def _git_common_dir(root):
    try:
        done = subprocess.run(["git", "-C", root, "rev-parse", "--path-format=absolute",
                               "--git-common-dir"], stdout=subprocess.PIPE,
                              stderr=subprocess.DEVNULL, universal_newlines=True, timeout=10)
    except (OSError, subprocess.SubprocessError):
        return None
    return done.stdout.strip() if done.returncode == 0 and done.stdout.strip() else None


def _within(path, root):
    return path == root or path.startswith(root.rstrip(os.sep) + os.sep)


def _allowed_roots():
    """The checkout, its Git directory and the interpreter's own folders. A `sys.path` entry
    counts only when it is a package folder, and no root may hold the home itself, so running
    from `~` or a `PYTHONPATH` into `~/repos` cannot switch the guard off."""
    prefixes = [sys.prefix, sys.base_prefix, sys.exec_prefix,
                os.path.dirname(os.path.abspath(sys.executable))]
    roots = [CHECKOUT, _git_common_dir(CHECKOUT)] + prefixes
    roots += [entry for entry in sys.path if entry and os.path.isabs(entry)
              and os.path.basename(entry.rstrip(os.sep)) in ("site-packages", "dist-packages")]
    resolved = {os.path.realpath(root) for root in roots if root}
    return tuple(sorted(root for root in resolved if not _within(_HOME, root)))


ALLOWED_ROOTS = _allowed_roots()
_local = threading.local()


def outside_fixtures(path):
    """True when `path` resolves under the real home but outside the allowed roots: somewhere a
    Studio test has no business reading. The path is resolved before either test, so a link
    inside a fixture that leads into the home is judged by where it leads."""
    full = os.path.realpath(os.path.abspath(path))
    return _within(full, _HOME) and not any(_within(full, root) for root in ALLOWED_ROOTS)


_STAT_EVENTS = frozenset(("os.stat", "os.lstat", "os.path.exists", "os.path.isdir",
                          "os.path.isfile"))
_environment = {}
_WORKTREE_REFRESH = 30.0


def _path_targets():
    """`PATH` folders and the resolved targets of the executables in them, once."""
    if "path" not in _environment:
        folders, targets = set(), set()
        for folder in os.environ.get("PATH", "").split(os.pathsep):
            if not folder or not os.path.isabs(folder):
                continue
            folders.add(os.path.realpath(folder))
            try:
                names = os.listdir(folder)
            except OSError:
                continue
            for name in names:
                entry = os.path.join(folder, name)
                if os.path.islink(entry):
                    targets.add(os.path.realpath(entry))
        _environment["path"] = (tuple(folders), frozenset(targets))
    return _environment["path"]


def _worktrees_fresh():
    at = _environment.get("worktrees_at")
    return at is not None and time.monotonic() - at < _WORKTREE_REFRESH


def _read_worktrees():
    """Store the working trees this repository's Git directory registers, main checkout
    included, with the time they were listed. A listing that fails leaves the last good snapshot
    and its age alone: an empty one would turn every later probe into a touch. The failure is
    remembered against that snapshot, so it is not retried on every probe for the interval."""
    failed = (_environment.get("worktrees_at"), time.monotonic())
    try:
        done = subprocess.run(["git", "-C", CHECKOUT, "worktree", "list", "--porcelain"],
                              stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                              universal_newlines=True, timeout=10)
    except (OSError, subprocess.SubprocessError):
        _environment["worktrees_failed"] = failed
        return
    if done.returncode != 0:
        _environment["worktrees_failed"] = failed
        return
    listed = [line[len("worktree "):] for line in done.stdout.splitlines()
              if line.startswith("worktree ")]
    _environment["worktrees"] = frozenset(os.path.realpath(item) for item in listed)
    _environment["worktrees_at"] = time.monotonic()


def _worktree_probe(path):
    """True when `path` is a registered working tree or one of its ancestors.

    Only a snapshot younger than `_WORKTREE_REFRESH` grants, so a tree removed since is not still
    exempt. A path the snapshot misses gets a fresh listing however young the snapshot is, since
    another process may have just added the tree; the miss is remembered for the interval, so a
    path probed in a loop runs Git once."""
    now = time.monotonic()
    failed = _environment.get("worktrees_failed")
    retry = failed is None or failed[0] != _environment.get("worktrees_at") \
        or now - failed[1] >= _WORKTREE_REFRESH
    stale = not _worktrees_fresh()
    if stale and retry:
        _read_worktrees()
    if _worktrees_fresh() and any(_within(tree, path) for tree in _environment["worktrees"]):
        return True
    misses = _environment.setdefault("worktree_misses", {})
    if stale:  # already listed just now, or a listing failed inside the interval
        misses[path] = now
        return False
    if now - misses.get(path, now - _WORKTREE_REFRESH) < _WORKTREE_REFRESH:
        return False
    misses[path] = now
    _read_worktrees()
    return _worktrees_fresh() and any(_within(tree, path) for tree in _environment["worktrees"])


def _environment_probe(path):
    """True when a stat of `path` only probes the environment the suite runs in."""
    if any(_within(root, path) for root in ALLOWED_ROOTS):
        return True  # an ancestor of the checkout, its Git directory or the interpreter
    folders, targets = _path_targets()
    if path in targets or any(_within(path, folder) for folder in folders) \
            or any(_within(target, path) for target in targets):
        return True
    return _worktree_probe(path)


def _studio_test_on_stack(depth=2):
    frame = sys._getframe(depth)
    while frame is not None:
        filename = frame.f_code.co_filename
        if STUDIO_TEST_PREFIX in filename:  # a cheap test first: this runs on every stat
            name = os.path.basename(filename)
            if name.startswith(STUDIO_TEST_PREFIX) and name.endswith(".py"):
                return name
        frame = frame.f_back
    return None


def _attributed():
    return _studio_test_on_stack(3) or getattr(threading.current_thread(), "_studio_test", None)


_running = []  # ids of the tests running now, outermost first
_finished = set()  # ids of the tests that have finished
# Rows already reported, or passed over by their own test, by identity: two touches can be equal
# tuples, and the row is held so its id is not reused.
_settled = {}


def _owner():
    """The id of the test that owns work on this thread: the innermost test running on it, else
    the one that started the thread, else the test running now, as the guard charged it before."""
    running = getattr(_local, "tests", None)
    if running:
        return running[-1]
    started = getattr(threading.current_thread(), "_studio_owner", None)
    if started is not None:
        return started
    return _running[-1] if _running else None


def _fd_directory(fd):
    """The folder an open directory descriptor names, or None where it cannot be read."""
    if hasattr(fcntl, "F_GETPATH"):  # macOS
        return os.fsdecode(fcntl.fcntl(fd, fcntl.F_GETPATH, bytes(1024)).split(b"\0", 1)[0])
    link = "/proc/self/fd/%d" % fd  # Linux
    return os.readlink(link) if os.path.islink(link) else None


# The reads held while a measured block is open, else None: (event, absolute path, thread) to
# (test file, owning test id). One entry per read a thread repeats, since each is judged alike.
_held = None
_held_depth = 0
_held_opener = None  # the id of the test that opened the block
_held_lock = threading.Lock()


def _judge(test, event, path, owner):
    """Record the read when its path resolves under the real home, outside the allowed roots."""
    if not outside_fixtures(path):
        return
    resolved = os.path.realpath(os.path.abspath(path))
    if event in _STAT_EVENTS and _environment_probe(resolved):
        return
    STUDIO_HOME_TOUCHES.append((test, event, resolved, owner))


def _record(event, path, dir_fd=None):
    if getattr(_local, "busy", False):
        return  # the guard's own path resolution
    _local.busy = True
    try:
        if not isinstance(path, (str, bytes)) and hasattr(path, "__fspath__"):
            path = os.fspath(path)
        if isinstance(path, bytes):
            path = os.fsdecode(path)
        if not isinstance(path, str):
            return
        held = _held
        if held is not None and dir_fd is None:
            if not os.path.isabs(path):
                path = os.path.abspath(path)  # against the folder the read was made from
            if (event, path, threading.get_ident()) in held:
                return  # this thread's same read is already held for judging
        test = _attributed()  # first: a test outside the Studio pays for no path resolution
        if test is None:
            return
        if dir_fd is not None and not os.path.isabs(path):
            base = _fd_directory(dir_fd)
            if base is None:
                return
            path = os.path.join(base, path)
        if held is not None:
            with _held_lock:
                if _held is not None:  # still open: a block that closed meanwhile judges now
                    _held[(event, path, threading.get_ident())] = (test, _owner())
                    return
        _judge(test, event, path, _owner())
    except Exception:  # the guard must never break the operation it watches
        return
    finally:
        _local.busy = False


def _close_measured(force=False):
    """Leave one measured block, or all with `force`; the last one out judges every held read."""
    global _held, _held_depth, _held_opener
    with _held_lock:
        if not _held_depth:
            return
        _held_depth = 0 if force else _held_depth - 1
        if _held_depth:
            return
        held, _held, _held_opener = _held, None, None
    busy, _local.busy = getattr(_local, "busy", False), True
    try:
        for (event, path, _thread), (test, owner) in held.items():
            try:
                _judge(test, event, path, owner)
            except Exception:  # one unreadable path does not excuse the rest
                continue
    finally:
        _local.busy = busy


@contextlib.contextmanager
def measured():
    """Keep the guard's own work out of a block whose CPU or wall time a test measures.

    Inside the block the guard sees every open, listing and stat as before, with the test and
    the owner it belongs to, and holds it: the path is resolved, and the read judged, when the
    block ends, on the way out even of a block that raises. No read is passed over, so a test
    that reads the real home inside the block fails as it does outside it. Two things differ: a
    path is judged by where it leads when the block ends, not at the moment of the read, and a
    read one thread repeats is judged once. Blocks nest; the outermost judges. A test that
    finishes with its block still open has it closed and judged, and fails.
    """
    global _held, _held_depth, _held_opener
    with _held_lock:
        if not _held_depth:
            _held, _held_opener = {}, _owner()
        _held_depth += 1
    try:
        yield
    finally:
        _close_measured()


def _audit(event, args):
    if event in ("open", "os.listdir", "os.scandir") and args:
        _record(event, args[0])


def _watch(module, name, event):
    original = getattr(module, name)

    def watched(path, *args, **kwargs):
        _record(event, path, kwargs.get("dir_fd"))
        return original(path, *args, **kwargs)
    watched.__wrapped__ = original
    setattr(module, name, watched)


for _module, _name in ((os, "stat"), (os, "lstat"), (os.path, "exists"), (os.path, "isdir"),
                       (os.path, "isfile")):
    _watch(_module, _name, "%s.%s" % ("os" if _module is os else "os.path", _name))

_thread_start = threading.Thread.start


def _start_attributed(self, *args, **kwargs):
    """A thread carries the Studio test that started it, or its starter's attribution."""
    self._studio_test = (_studio_test_on_stack(2)
                         or getattr(threading.current_thread(), "_studio_test", None))
    self._studio_owner = _owner()
    return _thread_start(self, *args, **kwargs)


threading.Thread.start = _start_attributed
_test_run = unittest.TestCase.run


def _settle(test_id=None, settle=True):
    """The unsettled rows `test_id` owns, and those whose owner has finished, settled unless
    `settle` is false. A row owned by a running test, or by no test, waits."""
    own, orphans = [], []
    for row in list(STUDIO_HOME_TOUCHES):
        owner = row[3]
        if id(row) in _settled or owner is None:
            continue
        if owner == test_id:
            own.append(row)
        elif owner in _finished and owner not in _running:
            orphans.append(row)
    if settle:
        _settled.update((id(row), row) for row in own + orphans)
    return own, orphans


def _reown(rows, owner):
    """Hand `rows` to `owner`, in place, so every slice of the list stays where it was."""
    moved = {id(row) for row in rows}
    for index, row in enumerate(list(STUDIO_HOME_TOUCHES)):
        if id(row) in moved:
            STUDIO_HOME_TOUCHES[index] = row[:3] + (owner,)


def _fail(result, test, message):
    try:
        raise AssertionError(message)
    except AssertionError:
        result.addFailure(test, sys.exc_info())


def _late_message(orphans):
    """One line per owner: what its threads read after it had finished."""
    owners = sorted({row[3] for row in orphans})
    return "a thread started by a finished test read the real home outside its fixtures " \
        "(build a fixture instead, and join the thread before the test returns): %s" % "; ".join(
            "%s: %s" % (owner, ", ".join("%s %s" % (event, path) for _f, event, path, who
                                        in sorted(set(orphans)) if who == owner))
            for owner in owners)


class _AfterTheRun(unittest.TestCase):
    """Stands for the run's end in a failure: no test followed the late read."""

    def runTest(self):
        pass

    def __str__(self):
        return "after the last test finished (isolation guard)"


def _run_guarded(self, result=None):
    """Run the test; a Studio test that read the real home fails, named with each path, and
    any test fails for a read owned by a test that had already finished, naming that test."""
    test_id = self.id()
    tests = _local.__dict__.setdefault("tests", [])
    tests.append(test_id)
    _running.append(test_id)
    try:
        result = _test_run(self, result)
    finally:
        tests.pop()
        _running.reverse()
        _running.remove(test_id)  # the innermost entry, should the same id be nested
        _running.reverse()
        _finished.add(test_id)
        left_open = _held_depth > 0 and _held_opener == test_id
        if left_open:
            _close_measured(force=True)  # before this test's reads are settled below
    module = sys.modules.get(type(self).__module__)
    source = os.path.basename(getattr(module, "__file__", "") or "")
    # A test run inside another reports to its own result, which the enclosing test may discard,
    # so it settles nothing: its rows pass to the enclosing test, and a late read stays for it.
    enclosing = tests[-1] if tests else None
    own, orphans = _settle(test_id, settle=enclosing is None)
    if enclosing is not None:
        _reown(own, enclosing)
    if result is None:
        return result
    found = sorted({row[:3] for row in own})
    if source.startswith(STUDIO_TEST_PREFIX) and found:
        _fail(result, self, "read the real home outside its fixtures (build a fixture "
                            "instead): %s" % "; ".join("%s %s" % (event, path)
                                                       for _test, event, path in found))
    if orphans:
        _fail(result, self, _late_message(orphans))
    if left_open:
        _fail(result, self, "finished with a measured block of the isolation guard still open "
                            "(use `with isolation.measured():`); the reads it held were judged")
    return result


_stop_test_run = unittest.TestResult.stopTestRun
# A hang guard, not a speed check: the interpreter waits for these threads at exit in any case.
WORKER_JOIN_SECONDS = 30


def _unfinished_workers():
    """Join the non-daemon threads Studio tests started; those still running at the bound."""
    deadline = time.monotonic() + WORKER_JOIN_SECONDS
    while True:  # listed again after each join, since a worker may start another
        workers = [thread for thread in threading.enumerate()
                   if not thread.daemon and thread is not threading.current_thread()
                   and getattr(thread, "_studio_test", None)
                   and getattr(thread, "_studio_owner", None)]
        left = deadline - time.monotonic()
        if not workers or left <= 0:
            return workers
        try:
            workers[0].join(left)
        except RuntimeError:  # listed while another thread was still starting it
            time.sleep(0.01)


def _stop_guarded(self):
    """End of the run: a late read no test followed fails here, naming its owner, and so does a
    worker that has not finished. A result stopped while a test is running belongs to a nested
    run, so it waits for nothing, and reports and settles nothing."""
    unfinished = [] if _running else _unfinished_workers()
    if unfinished:
        _fail(self, _AfterTheRun(), "a thread started by a finished test was still running %s s "
              "after the last test, so its reads could not be checked (join the thread before the "
              "test returns): %s" % (WORKER_JOIN_SECONDS, "; ".join(sorted(
                  "%s: %s" % (thread._studio_owner, thread.name) for thread in unfinished))))
    _own, orphans = _settle(settle=not _running)
    if orphans:
        _fail(self, _AfterTheRun(), _late_message(orphans))
    return _stop_test_run(self)


unittest.TestCase.run = _run_guarded
unittest.TestResult.stopTestRun = _stop_guarded
sys.addaudithook(_audit)
