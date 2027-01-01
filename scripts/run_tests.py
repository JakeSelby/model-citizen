#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Run the unit suite one test file per process, in parallel, with a serial lane.

Every ``tests/test*.py`` runs as ``python -m unittest discover -s tests -p <file>`` does, in a
process of its own. Files run across a pool of workers; a file that measures time, by a CPU share
or a wall-clock limit, runs in the serial lane instead, after the pool has drained and alone
unless `--serial-jobs` widens the lane. A file joins that lane by saying so in a line of its own,
with the reason:

    # test-lane: serial (wall-clock limit)

so a new timing test declares itself and no list lives here.

Each lane runs its longest job first, so none is left running alone at the end. The seconds come
from `durations.tsv` in the tests folder, which only `--record-durations` writes. Only their order
matters, so figures from a loaded machine serve; a file it does not list counts as the median.

A pool file recorded as longer than HEAVY_OVER seconds is heavy: it earns the time by starting
processes of its own, a browser, a server or many git commands, and enough of those at once
starve each other into their own time limits. Only `--heavy-jobs` of them run at a time, and the
quick files fill the rest of the pool.

A pool file recorded as longer than SHARD_OVER seconds runs as several jobs, each a part of its
tests in a process of its own, so that no one file sets the length of the run. A class with a
fixture of its own is never divided, nor is a file whose module has one: its tests may share what
the fixture made. `--whole-files` turns this off.

`--clone` runs a clone of the checkout's HEAD commit in place of the checkout itself: in a new
temporary folder, removed again when the run ends, fails or is stopped. The suite's cost then does
not depend on what else the machine holds, since a product lookup pays for every working tree
registered in the repository it runs in and a clone has one, and what is tested is the commit,
exactly what a push sends. It refuses to start when tracked files differ from HEAD, because the
result would not describe the files on disk; an untracked or ignored test file is not in the
commit and is named as not run, before the run and again in its summary. Results and the rerun
command name the caller's paths.

Nothing may be lost on the way: a file that reports no tests, exits without a result or outlives
its time limit fails the run, a part that runs any number of tests but its own fails it too, and
the final line carries the sum of every job's test count to compare with a serial run of the same
commit. One line is printed per job as it finishes, the whole output only for one that failed,
and the failing files again at the end as one command.

    python3 scripts/run_tests.py                 # the whole suite
    python3 scripts/run_tests.py --clone         # the same, on a clone of the HEAD commit
    python3 scripts/run_tests.py --jobs 4        # a smaller pool
    python3 scripts/run_tests.py tests/test_a.py tests/test_b.py
    python3 scripts/run_tests.py --list          # the lanes, running nothing
    python3 scripts/run_tests.py --timings t.tsv # each job's seconds, slowest first
    python3 scripts/run_tests.py --record-durations  # update the order's figures from this run
    python3 scripts/run_tests.py --slice 2/5     # one fifth of the files, for one of five machines

`--slice I/N` runs one of N shares of the files, so that N machines each given a different I run
the suite between them. Every file is in exactly one share, the same one wherever the same commit
is sliced, and the shares' recorded seconds are about level, the pool's files and the serial
lane's each dealt out separately. It is refused with `--record-durations`, which would change the
seconds the other shares are dealt from.

Exit status: 0 when every job passed, 1 when any failed or no test file ran, 2 for a bad marker,
durations file or argument, or a checkout `--clone` will not run.
"""
from __future__ import annotations

import argparse
import concurrent.futures
import fnmatch
import os
import re
import shlex
import shutil
import signal
import statistics
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path
from typing import Callable, Dict, Iterable, List, NamedTuple, Optional, Sequence, Tuple

ROOT = Path(__file__).resolve().parent.parent
PATTERN = "test*.py"  # unittest's own discovery pattern, so no file it would run is left out
MARKER = re.compile(r"^# test-lane:(.*)$", re.MULTILINE)
SERIAL = re.compile(r"^ serial \((?P<reason>[^()]*\S[^()]*)\)$")
REPORT = re.compile(r"(\d+) (\d+) ([01])\n")  # tests run, tests skipped, and whether all was well
FILE_TIMEOUT = 1800.0  # a hang guard for one job, not a budget: the slowest takes minutes
HEAVY_OVER = 20.0  # a pool file recorded as longer than this counts against --heavy-jobs
SHARD_OVER = 90.0  # a pool file recorded as longer than this runs in parts
SHARD_TARGET = 60.0  # the seconds one part aims at
DURATIONS = "durations.tsv"  # beside the tests, under a name discovery does not match
PART = "::"  # in the durations file, between a file run in parts and one of its classes
DURATIONS_HEADER = """\
# Seconds each test file took, read by scripts/run_tests.py to start the longest first.
# A file that runs in parts has a line per test class, as file::module.Class.
# Only the order means anything: the figures come from runs at different loads.
# Written by: python3 scripts/run_tests.py --record-durations
"""
# A serial `discover` imports every test module before the first test runs, so each file ran
# with the suite's home isolation loaded whether or not it imported it. A process per file keeps
# that by loading the module first, where the tests folder has one.
PRELOAD = "isolation"
START = """\
import os, sys, unittest
sys.path.insert(0, sys.argv[1])
%s
"""
# The result goes to a file of its own: the log also holds what the tests print, which may read
# like a result. The names it needs at the end are bound before a test can replace them, and only
# the process that began the run reports, not a fork of it that a test let run on.
RUN = """\
def run(loader, report=sys.argv[3], open=open, getpid=os.getpid, began=os.getpid()):
    result = unittest.main(module=None, exit=False, testLoader=loader, argv=[
        'python -m unittest', 'discover', '-s', sys.argv[1], '-p', sys.argv[2]]).result
    passed = result.wasSuccessful()
    if getpid() == began:
        with open(report, 'w') as out:
            out.write('%%d %%d %%d\\n' %% (result.testsRun, len(result.skipped), passed))
    sys.exit(not passed)
"""
BOOT = START + RUN + "run(unittest.defaultTestLoader)\n"
FLAT = """\
def flat(suite):
    for item in suite:
        if isinstance(item, unittest.TestSuite):
            yield from flat(item)
        else:
            yield item
"""
# A part is the same discovery of the same file, less the tests that are not its own.
PART_BOOT = START + RUN + FLAT + """\
class Part(unittest.TestLoader):
    def discover(self, *args, **kwargs):
        mine = set(sys.argv[4:])
        return unittest.TestSuite(test for test in flat(super().discover(*args, **kwargs))
                                  if test.id() in mine)
run(Part())
"""
LISTED = "\x01test\t"  # leads each line of a listing, apart from anything an import prints
LIST_BOOT = START + FLAT + """\
def fixed(case):
    return (case.setUpClass.__func__ is not unittest.TestCase.setUpClass.__func__
            or case.tearDownClass.__func__ is not unittest.TestCase.tearDownClass.__func__)
tests = list(flat(unittest.defaultTestLoader.discover(sys.argv[1], pattern=sys.argv[2])))
for module in {sys.modules.get(type(test).__module__) for test in tests}:
    if hasattr(module, 'setUpModule') or hasattr(module, 'tearDownModule'):
        sys.exit()  # nothing listed: every test of the module may share what its fixture made
for test in tests:
    case = type(test)
    print('%%s%%s\\t%%s.%%s\\t%%d' %% (sys.argv[3], test.id(), case.__module__, case.__qualname__,
                                  fixed(case)))
"""


class MarkerError(ValueError):
    """A lane marker that names no known lane or gives no reason."""


class DurationsError(ValueError):
    """A line of the durations file that is not a file name and its seconds."""


class CloneError(ValueError):
    """A checkout `--clone` will not run: not one, or its tracked files differ from HEAD."""


class SliceError(ValueError):
    """A `--slice` that is not `I/N` with I from 1 to N."""


class Stopped(Exception):
    """The run was stopped before this job's process could start."""


class Listed(NamedTuple):
    test: str  # its id, as unittest prints it
    group: str  # its class, as module.Class
    fixed: bool  # the class has a fixture: its tests stay in one process


class Job(NamedTuple):
    name: str  # as printed: the file, or the file and which part of it
    file: str
    lane: str
    heavy: bool
    seconds: float  # the estimate it is ordered by
    only: Tuple[Listed, ...] = ()  # the tests of a part; empty for a whole file


class Outcome(NamedTuple):
    name: str
    lane: str
    passed: bool
    tests: int
    skipped: int
    seconds: float
    why: str  # empty when it passed
    output: str
    file: str = ""  # the test file, where `name` is a part of one
    groups: Tuple[Tuple[str, int], ...] = ()  # a part's classes and how many tests of each


def default_jobs() -> int:
    """All the cores but one: past that the files only take longer each."""
    return max(1, (os.cpu_count() or 2) - 1)


def default_heavy_jobs(jobs: int) -> int:
    """Four sevenths of the pool, to the nearest: a heavy file is several processes at once. Two
    of a hosted runner's three, since one at a time leaves the rest of that pool idle."""
    return max(1, (jobs * 4 + 3) // 7)


def discover(tests_dir: Path) -> List[str]:
    return sorted(entry.name for entry in tests_dir.iterdir()
                  if entry.is_file() and fnmatch.fnmatchcase(entry.name, PATTERN))


def serial_reason(text: str, name: str = "") -> Optional[str]:
    """The reason a file gives for the serial lane, or None when it claims no lane."""
    markers = MARKER.findall(text)
    if not markers:
        return None
    if len(markers) > 1:
        raise MarkerError("%s: more than one test-lane marker" % name)
    match = SERIAL.match(markers[0])
    if match is None:
        raise MarkerError("%s: write the marker as '# test-lane: serial (the reason)', got "
                          "'# test-lane:%s'" % (name, markers[0]))
    return match.group("reason").strip()


def read_durations(tests_dir: Path) -> Dict[str, float]:
    """The recorded seconds of each file or class, empty where the folder records none."""
    path = tests_dir / DURATIONS
    if not path.is_file():
        return {}
    known = {}  # type: Dict[str, float]
    for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        if not line or line.startswith("#"):
            continue
        match = re.match(r"^(\S+)\t(\d+(?:\.\d+)?)$", line)
        if match is None or match.group(1) in known:
            raise DurationsError("%s line %d: expected one 'file<TAB>seconds' line per file, got %r"
                                 % (path.name, number, line))
        known[match.group(1)] = float(match.group(2))
    return known


def file_seconds(known: Dict[str, float]) -> Dict[str, float]:
    """Each file's seconds: its own line, or the sum of its classes' lines."""
    totals = {}  # type: Dict[str, float]
    for key, seconds in known.items():
        name = key.split(PART, 1)[0]
        totals[name] = totals.get(name, 0.0) + seconds
    return totals


def record_durations(tests_dir: Path, outcomes: Iterable[Outcome]) -> None:
    """Update the seconds of the files that passed; keep the rest, less any file since removed."""
    known = read_durations(tests_dir)
    by_file = {}  # type: Dict[str, List[Outcome]]
    for outcome in outcomes:
        by_file.setdefault(outcome.file or outcome.name, []).append(outcome)
    for name, jobs in by_file.items():
        if not all(job.passed for job in jobs):
            continue
        for key in [key for key in known if key.split(PART, 1)[0] == name]:
            del known[key]
        for job in jobs:
            if not job.groups:
                known[name] = known.get(name, 0.0) + job.seconds
                continue
            # A part's seconds go to its classes by their share of its tests.
            tests = sum(count for _group, count in job.groups)
            for group, count in job.groups:
                key = name + PART + group
                known[key] = known.get(key, 0.0) + job.seconds * count / tests
    present = set(discover(tests_dir))
    (tests_dir / DURATIONS).write_text(DURATIONS_HEADER + "".join(
        "%s\t%.1f\n" % (key, known[key]) for key in sorted(known)
        if key.split(PART, 1)[0] in present), encoding="utf-8")


def longest_first(names: Iterable[str], known: Dict[str, float]) -> List[str]:
    """Longest first, ties by name. A file with no record counts as the median one: guessed long
    it would displace a file known to be, guessed short it could be left running at the end."""
    totals = file_seconds(known)
    default = statistics.median(totals.values()) if totals else 0.0
    return sorted(names, key=lambda name: (-totals.get(name, default), name))


def plan(tests_dir: Path, names: Iterable[str]) -> Tuple[List[str], Dict[str, str]]:
    """The files for the pool, and the serial files with their reasons, each in running order."""
    pooled, serial = [], {}  # type: Tuple[List[str], Dict[str, str]]
    for name in longest_first(names, read_durations(tests_dir)):
        reason = serial_reason((tests_dir / name).read_text(encoding="utf-8"), name)
        if reason is None:
            pooled.append(name)
        else:
            serial[name] = reason
    return pooled, serial


def parse_slice(text: str) -> Tuple[int, int]:
    """`I/N` as the share wanted and how many there are."""
    match = re.match(r"^(\d+)/(\d+)$", text)
    index, count = (int(match.group(1)), int(match.group(2))) if match else (0, 0)
    if not 1 <= index <= count:
        raise SliceError("--slice takes I/N with I from 1 to N, such as 2/5; got %r" % text)
    return index, count


def sliced(names: Iterable[str], known: Dict[str, float], index: int, count: int) -> List[str]:
    """Share `index` of `count` of the files. Dealt longest first, each to the share holding the
    fewest recorded seconds so far, and of those the fewest files, so the shares come out level
    and files with no seconds recorded still spread; nothing but the names and the recorded
    seconds decides it, so every machine slicing the same commit agrees."""
    totals = file_seconds(known)
    default = statistics.median(totals.values()) if totals else 0.0
    shares = [[] for _ in range(count)]  # type: List[List[str]]
    held = [0.0] * count
    for name in longest_first(names, known):
        lightest = min(range(count), key=lambda share: (held[share], len(shares[share]), share))
        shares[lightest].append(name)
        held[lightest] += totals.get(name, default)
    return shares[index - 1]


def _child(tests_dir: Path, boot: str, arguments: Sequence[str]) -> List[str]:
    """The command for one child process: `boot`, with the preload where the folder has one."""
    preload = "import %s; " % PRELOAD if (tests_dir / (PRELOAD + ".py")).is_file() else ""
    return [sys.executable, "-c", boot % preload, str(tests_dir)] + list(arguments)


HOST_IDENTITY = ("GIT_AUTHOR_NAME", "GIT_AUTHOR_EMAIL", "GIT_COMMITTER_NAME",
                 "GIT_COMMITTER_EMAIL", "EMAIL")
# What Git sets for a hook, and what points any git command at one repository whatever folder it
# is run in: left in place, a fixture's commit would land in the repository the hook belongs to.
GIT_PLACE = ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE", "GIT_OBJECT_DIRECTORY",
             "GIT_ALTERNATE_OBJECT_DIRECTORIES", "GIT_COMMON_DIR", "GIT_PREFIX", "GIT_NAMESPACE")


def _without(names: Sequence[str]) -> Dict[str, str]:
    return {key: value for key, value in os.environ.items() if key not in names}


# The folders whose modules a test run imports: the library, the hooks and the scripts. Only
# these and the test files themselves are compiled, since folders that are shipped as they stand,
# the primitives among them, are checked for files that do not belong.
COMPILED = ("lib", "policy/hooks", "scripts")


def compile_once(tests_dir: Path) -> None:
    """Compile what a test run imports, before any test starts.

    A test starts the command line and the hooks thousands of times, and each start compiles
    what it imports unless bytecode is there to read: about half of a start's time. Test
    processes may not write any (see `_environment`), and a clone or a fresh checkout has none,
    so it is written here, once, before the pool, where Python looks for it: beside the source.
    A folder elsewhere, named by PYTHONPYCACHEPREFIX, would take the standard library's own
    bytecode out of reach too, and cost more than it saved. A file that does not compile is left
    for the test that imports it to report.
    """
    env = _without(("PYTHONDONTWRITEBYTECODE", "PYTHONPYCACHEPREFIX"))
    folders = [str(tests_dir.parent / name) for name in COMPILED
               if (tests_dir.parent / name).is_dir()]
    # The test files and their helpers, not the fixtures in the folders below them.
    for arguments in (["-l", str(tests_dir)], ["-j", "0"] + folders if folders else None):
        if arguments:
            subprocess.run([sys.executable, "-m", "compileall", "-q"] + arguments, env=env,
                           stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                           stderr=subprocess.DEVNULL)


def _environment() -> Dict[str, str]:
    """What a test process inherits: this process's environment, without a Git identity or the
    variables that place Git in one repository.

    A hosted runner has none, and a developer's machine has two: the variables above, and the one
    Git makes up from the login and host name. A test that commits with either passes here and
    fails there, so neither is handed on: the variables are dropped and `user.useConfigOnly`
    forbids the made-up one. A fixture that commits supplies an identity of its own.
    """
    env = _without(HOST_IDENTITY + GIT_PLACE)
    try:
        count = max(0, int(env.get("GIT_CONFIG_COUNT", "0")))
    except ValueError:
        count = 0
    env.update({"GIT_CONFIG_KEY_%d" % count: "user.useConfigOnly",
                "GIT_CONFIG_VALUE_%d" % count: "true", "GIT_CONFIG_COUNT": str(count + 1),
                # Tests copy source folders and scan the checkout; many processes renaming
                # bytecode files into place underneath them is the one thing a serial run never did.
                "PYTHONDONTWRITEBYTECODE": "1"})
    return env


def list_tests(tests_dir: Path, name: str, timeout: float = 300.0) -> Optional[List[Listed]]:
    """A file's tests in the order they run, or None where it cannot safely run in parts: it
    does not load, a module of its tests has a fixture, or a test appears twice, so an id would
    not name one test."""
    try:
        done = subprocess.run(_child(tests_dir, LIST_BOOT, [name, LISTED]),
                              cwd=str(tests_dir.parent), env=_environment(),
                              stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                              stderr=subprocess.DEVNULL, timeout=timeout)
    except subprocess.TimeoutExpired:
        return None
    listed = []
    for line in done.stdout.decode("utf-8", "replace").split("\n"):
        if line.startswith(LISTED):
            test, group, fixed = line[len(LISTED):].split("\t")
            listed.append(Listed(test, group, fixed == "1"))
    ids = [item.test for item in listed]
    if (done.returncode != 0 or not listed or len(set(ids)) != len(ids)
            or any(item.group.startswith("unittest.") for item in listed)):
        return None
    return listed


def parts(listed: Sequence[Listed], seconds: Callable[[str], float],
          target: float = SHARD_TARGET) -> List[List[Listed]]:
    """Divide a file's tests, in order, into runs of about `target` seconds. `seconds` gives a
    class's whole time; each of its tests counts as an equal share. A class with a fixture is one
    part by itself however long, since its tests may share what the fixture made."""
    sizes = {}  # type: Dict[str, int]
    for item in listed:
        sizes[item.group] = sizes.get(item.group, 0) + 1
    divided, current, filled = [], [], 0.0  # type: Tuple[List[List[Listed]], List[Listed], float]
    for item in listed:
        share = seconds(item.group) / sizes[item.group]
        if current:
            last = current[-1]
            same_fixture = item.fixed and last.fixed and last.group == item.group
            if not same_fixture and (item.fixed or last.fixed or filled + share > target):
                divided.append(current)
                current, filled = [], 0.0
        current.append(item)
        filled += share
    if current:
        divided.append(current)
    return divided


def schedule(tests_dir: Path, names: Iterable[str], shard: bool = True,
             width: int = 4) -> Tuple[List[Job], List[Job]]:
    """The pool's jobs and the serial lane's, each longest first."""
    names = list(names)
    pooled, serial = plan(tests_dir, names)
    known = read_durations(tests_dir)
    totals = file_seconds(known)
    heavy = {name for name in pooled if totals.get(name, 0.0) > HEAVY_OVER}
    default = statistics.median(totals.values()) if totals else 0.0
    long_files = [name for name in pooled if shard and totals.get(name, 0.0) > SHARD_OVER]
    with concurrent.futures.ThreadPoolExecutor(max_workers=max(1, width)) as lister:
        listings = dict(zip(long_files, lister.map(lambda name: list_tests(tests_dir, name),
                                                   long_files)))
    jobs = []  # type: List[Job]
    for name in pooled:
        listed = listings.get(name)
        whole = Job(name, name, "pool", name in heavy, totals.get(name, default))
        if not listed:
            jobs.append(whole)
            continue
        sizes = {}  # type: Dict[str, int]
        for item in listed:
            sizes[item.group] = sizes.get(item.group, 0) + 1

        def seconds(group: str, name: str = name, sizes: Dict[str, int] = sizes,
                    count: int = len(listed)) -> float:
            share = totals[name] * sizes[group] / count
            return known.get(name + PART + group, share)

        divided = parts(listed, seconds)
        if len(divided) < 2:
            jobs.append(whole)
            continue
        for number, part in enumerate(divided, 1):
            estimate = sum(seconds(item.group) / sizes[item.group] for item in part)
            jobs.append(Job("%s[%d/%d]" % (name, number, len(divided)), name, "pool",
                            name in heavy, estimate, tuple(part)))
    jobs.sort(key=lambda job: (-job.seconds, job.name))
    return jobs, [Job(name, name, "serial", False, totals.get(name, default)) for name in serial]


def _git(folder: Path, *arguments: str) -> "subprocess.CompletedProcess[str]":
    return subprocess.run(["git", "-C", str(folder)] + list(arguments), env=_without(GIT_PLACE),
                          stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                          stderr=subprocess.PIPE, universal_newlines=True)


def checkout_of(tests_dir: Path) -> Path:
    """The checkout that holds `tests_dir`, when its tracked files are exactly its HEAD commit."""
    top = _git(tests_dir, "rev-parse", "--show-toplevel")
    if top.returncode != 0:
        raise CloneError("--clone needs a git checkout, and %s is not in one" % tests_dir)
    root = Path(top.stdout.rstrip("\n")).resolve()
    changed = _git(root, "status", "--porcelain", "--untracked-files=no")
    if changed.returncode != 0 or changed.stdout.strip():
        raise CloneError(
            "tracked files differ from HEAD, so a clone of HEAD is not what is on disk:\n%s\n"
            "commit them, or leave out --clone to run the files on disk"
            % (changed.stdout.rstrip("\n") or changed.stderr.strip()))
    return root


def untracked_tests(root: Path, tests_dir: Path) -> List[str]:
    """Test files on disk that the HEAD commit does not hold, so a clone of it cannot run them:
    the ignored ones too, which a listing with the standard excludes would leave out."""
    listed = _git(root, "ls-files", "-z", "--others", "--", str(tests_dir))
    if listed.returncode != 0:
        raise CloneError("could not list the untracked files of %s: %s"
                         % (root, listed.stderr.strip()))
    return sorted(Path(line).name for line in listed.stdout.split("\0")
                  if fnmatch.fnmatchcase(Path(line).name, PATTERN)
                  and (root / line).parent == tests_dir)


def clone_head(root: Path) -> Path:
    """Clone `root`'s HEAD commit into a new temporary folder and return the clone. The caller
    removes the clone's parent, `remove_clone` below."""
    head = _git(root, "rev-parse", "HEAD")
    if head.returncode != 0:
        raise CloneError("%s has no commit to clone" % root)
    folder = Path(tempfile.mkdtemp(prefix="run-tests-")).resolve()
    clone = folder / root.name  # the checkout's own name: paths the tests build keep their shape
    try:
        if _git(folder, "rev-parse", "--show-toplevel").returncode == 0:
            raise CloneError("the temporary folder %s is inside a git repository" % folder)
        for step in (_git(folder, "clone", "--quiet", "--local", "--no-checkout", str(root),
                          str(clone)),
                     _git(clone, "checkout", "--quiet", "--detach", head.stdout.strip())):
            if step.returncode != 0:
                raise CloneError("could not clone %s: %s" % (root, step.stderr.strip()))
    except BaseException:
        remove_clone(clone)
        raise
    return clone


def remove_clone(clone: Path) -> None:
    """Remove a clone and the temporary folder made for it. A failure is only a warning: raised
    from the end of a run, it would replace the run's own result."""
    folder = str(clone.parent)
    try:
        try:
            shutil.rmtree(folder)
        except OSError:
            # A test may have left a folder read-only, which keeps what it holds from being removed.
            os.chmod(folder, 0o700)
            for parent, names, _files in os.walk(folder):
                for path in (os.path.join(parent, name) for name in names):
                    if not os.path.islink(path):
                        os.chmod(path, 0o700)  # before the walk goes down into it
            shutil.rmtree(folder)
    except OSError as error:
        print("warning: could not remove the temporary clone %s: %s" % (folder, error),
              file=sys.stderr)


def _stop(process: "subprocess.Popen[bytes]") -> None:
    """End the job's whole process group, whether or not the job itself has ended: a test may
    have left a server or a browser."""
    try:
        os.killpg(process.pid, signal.SIGKILL)
    except (OSError, AttributeError):
        process.kill()
    process.wait()


class Running:
    """The test processes alive now. One lock covers starting one and stopping them all, so an
    interrupt cannot miss a process that was just being started."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._alive = set()  # type: set
        self.stopped = False

    def start(self, command: Sequence[str], **options) -> "subprocess.Popen[bytes]":
        with self._lock:
            if self.stopped:
                raise Stopped()
            process = subprocess.Popen(command, **options)
            self._alive.add(process)
            return process

    def end(self, process: "subprocess.Popen[bytes]") -> None:
        _stop(process)
        with self._lock:
            self._alive.discard(process)

    def stop(self) -> None:
        with self._lock:
            self.stopped = True
            for process in self._alive:
                _stop(process)


def judge(name: str, lane: str, code: Optional[int], output: str, seconds: float,
          report: str = "", expected: Optional[int] = None, fixture: bool = False) -> Outcome:
    """What one job's exit status and its own report, a REPORT line, amount to. `code` is None for
    a timeout, and a job that ended before it reported left `report` empty. `expected` is the
    number of tests a part of a file was given, and `fixture` says the part is a class whose
    fixture may skip it whole, which unittest reports as no test run."""
    reported = REPORT.fullmatch(report)
    tests, skipped, passed = map(int, reported.groups()) if reported else (0, 0, 0)
    if code is None:
        why = "timed out"
    elif not reported:
        why = "exited %d without a result" % code
    elif tests == 0 and skipped == 0:  # a file that skips itself whole still says so
        why = "ran no tests"
    elif code != 0:
        why = "exit %d" % code
    elif not passed:  # an exit handler may have ended the process with a status of its own
        why = "reported a failure but exited 0"
    elif expected is not None and tests != expected and not (fixture and tests == 0):
        why = "ran %d of its %d tests" % (tests, expected)
    else:
        why = ""
    return Outcome(name, lane, not why, tests, skipped, seconds, why, output)


def run_file(tests_dir: Path, name: str, lane: str, timeout: float,
             running: Optional[Running] = None, job: Optional[Job] = None) -> Outcome:
    running = Running() if running is None else running
    started = time.monotonic()
    # A file, not a pipe: a chatty test must not block on a reader, and nothing is held in memory.
    with tempfile.TemporaryFile() as log, \
            tempfile.NamedTemporaryFile(prefix="run-tests-report-") as reported:
        if job is not None and job.only:
            command = _child(tests_dir, PART_BOOT, [job.file, reported.name]
                             + [item.test for item in job.only])
        else:
            command = _child(tests_dir, BOOT, [name, reported.name])
        process = running.start(command, cwd=str(tests_dir.parent), env=_environment(),
                                stdin=subprocess.DEVNULL,
                                stdout=log, stderr=subprocess.STDOUT, start_new_session=True)
        try:
            code = process.wait(timeout=timeout)  # type: Optional[int]
        except subprocess.TimeoutExpired:
            code = None
        finally:  # a file that passed too: what it left running would share the serial lane
            running.end(process)
        log.seek(0)
        output = log.read().decode("utf-8", "replace")
        report = reported.read().decode("utf-8", "replace")
    if job is None or not job.only:
        return judge(name, lane, code, output, time.monotonic() - started, report)
    groups = {}  # type: Dict[str, int]
    for item in job.only:
        groups[item.group] = groups.get(item.group, 0) + 1
    outcome = judge(job.name, lane, code, output, time.monotonic() - started, report,
                    expected=len(job.only), fixture=job.only[0].fixed)
    return outcome._replace(file=job.file, groups=tuple(groups.items()))


def _line(outcome: Outcome) -> str:
    if outcome.passed:
        detail = "%d tests" % outcome.tests
        if outcome.skipped:
            detail += ", %d skipped" % outcome.skipped
        return "ok    %-58s %s  %.1fs" % (outcome.name, detail, outcome.seconds)
    return "FAIL  %-58s %s  %.1fs" % (outcome.name, outcome.why, outcome.seconds)


def run(tests_dir: Path, names: Sequence[str], jobs: int, timeout: float,
        out=None, serial_jobs: int = 1, heavy_jobs: Optional[int] = None,
        shard: bool = True, shown: Optional[Tuple[str, str]] = None) -> List[Outcome]:
    """Run the pool, then the serial lane, printing each job as it finishes. `shown` is a path
    the tests ran under and the one to print in its place: a clone, and the checkout it is of."""
    out = sys.stdout if out is None else out
    heavy_jobs = default_heavy_jobs(jobs) if heavy_jobs is None else heavy_jobs
    pooled, serial = schedule(tests_dir, names, shard, width=jobs)
    printing = threading.Lock()
    running = Running()
    outcomes = []  # type: List[Outcome]

    def drain(lane_jobs: List[Job], width: int, heavy_width: int) -> List[Outcome]:
        waiting = list(lane_jobs)
        turn = threading.Condition()
        heavy_now = [0]
        done = {}  # type: Dict[str, Outcome]

        def take() -> Optional[Job]:
            """The longest job that may start now; a heavy one waits for a heavy place."""
            with turn:
                while waiting and not running.stopped:
                    for index, job in enumerate(waiting):
                        if not job.heavy or heavy_now[0] < heavy_width:
                            heavy_now[0] += job.heavy
                            turn.notify_all()
                            return waiting.pop(index)
                    turn.wait()
                turn.notify_all()
                return None

        def work() -> None:
            for job in iter(take, None):
                try:
                    outcome = run_file(tests_dir, job.name, job.lane, timeout, running, job)
                    if shown is not None:
                        outcome = outcome._replace(output=outcome.output.replace(*shown))
                    with printing:
                        print(_line(outcome), file=out)
                        if not outcome.passed:
                            print(outcome.output.rstrip("\n"), file=out)
                            print("----- end of %s -----" % outcome.name, file=out)
                        out.flush()
                    done[job.name] = outcome
                except Stopped:
                    return
                finally:
                    with turn:
                        heavy_now[0] -= job.heavy
                        turn.notify_all()

        executor = concurrent.futures.ThreadPoolExecutor(max_workers=max(1, width))
        try:
            for future in [executor.submit(work) for _ in range(max(1, width))]:
                future.result()
        except BaseException:  # an interrupt: leave no test process, server or browser behind
            running.stop()
            with turn:
                turn.notify_all()
            raise
        finally:
            executor.shutdown(wait=True)
        lost = [job.name for job in lane_jobs if job.name not in done]
        if lost:
            raise RuntimeError("no result for: %s" % ", ".join(lost))
        return [done[job.name] for job in lane_jobs]

    # One lane after the other: the pool has drained before the first serial file starts.
    outcomes.extend(drain(pooled, jobs, max(1, heavy_jobs)))
    outcomes.extend(drain(serial, serial_jobs, 1))
    return outcomes


def jobs_under_load(jobs: int, busy: Optional[int]) -> int:
    """The pool for a machine with about `busy` cores taken: one worker fewer for each, never
    under two. Work that is already running takes its cores whatever this does, and a full pool
    beside it starves the tests into their own time limits."""
    return jobs if busy is None else max(min(jobs, 2), jobs - busy)


def busy_cores() -> Optional[int]:
    """About how many cores other work holds: the processes running or waiting for one right now,
    the middle of three looks, at most every core there is, or None where `ps` cannot say. A
    process counts once however many threads it runs, so a build of many threads reads low. Not
    the load average: that still shows a run that ended a minute ago."""
    looks = []
    for _ in range(3):
        try:
            listed = subprocess.run(["ps", "-axo", "state="], capture_output=True, text=True,
                                    timeout=10)
        except (OSError, subprocess.SubprocessError):
            return None
        if listed.returncode != 0:
            return None
        # Less one: the `ps` that looks is itself running.
        looks.append(max(0, sum(1 for state in listed.stdout.split()
                                if state.startswith("R")) - 1))
        time.sleep(0.1)
    return min(sorted(looks)[1], os.cpu_count() or 1)


def summary(outcomes: Sequence[Outcome], jobs: int, seconds: float, tests_dir: Path,
            serial_jobs: int = 1, heavy_jobs: Optional[int] = None, clone: bool = False,
            busy: Optional[Tuple[int, int]] = None, uncommitted: Sequence[str] = ()) -> str:
    heavy_jobs = default_heavy_jobs(jobs) if heavy_jobs is None else heavy_jobs
    failed = [outcome for outcome in outcomes if not outcome.passed]
    files = {outcome.file or outcome.name for outcome in outcomes}
    serial = sum(1 for outcome in outcomes if outcome.lane == "serial")
    split = [outcome for outcome in outcomes if outcome.file]
    lines = ["", "Ran %d tests (%d skipped) in %d files in %dm%02ds: %d in a pool of %d with "
             "%d heavy at a time, %d serial, %d at a time"
             % (sum(outcome.tests for outcome in outcomes),
                sum(outcome.skipped for outcome in outcomes), len(files),
                seconds // 60, seconds % 60, len(files) - serial, jobs, heavy_jobs, serial,
                serial_jobs)]
    if busy is not None:
        # A run that shared the machine says so: its time and its failures are read against this.
        lines.append("Other work held %d of %d cores at the start and %d at the end"
                     % (busy[0], os.cpu_count() or 1, busy[1]))
    if split:
        lines.append("%d of the files ran in %d parts"
                     % (len({outcome.file for outcome in split}), len(split)))
    if uncommitted:
        lines.append("Not run, since the commit does not hold them: %d test file%s (%s)"
                     % (len(uncommitted), "" if len(uncommitted) == 1 else "s",
                        ", ".join(uncommitted)))
    if not outcomes:
        lines.append("FAILED: no test file ran in %s" % tests_dir)
    elif failed:
        try:
            shown = tests_dir.relative_to(Path.cwd())
        except ValueError:
            shown = tests_dir
        lines.append("FAILED: %d job%s" % (len(failed), "" if len(failed) == 1 else "s")
                     if split else
                     "FAILED: %d file%s" % (len(failed), "" if len(failed) == 1 else "s"))
        lines.extend("  %s (%s)" % (outcome.name, outcome.why) for outcome in failed)
        again = sorted({outcome.file or outcome.name for outcome in failed})
        elsewhere = tests_dir != (ROOT / "tests").resolve()
        lines.append("Rerun them: python3 scripts/run_tests.py %s%s%s" % (
            "--clone " if clone else "",
            "--tests-dir %s " % shlex.quote(str(shown)) if elsewhere else "",
            " ".join(shlex.quote(str(shown / name)) for name in again)))
    else:
        lines.append("OK")
    return "\n".join(lines)


def _main_thread() -> bool:
    return threading.current_thread() is threading.main_thread()


# A stop request, and the terminal closing: the tests have sessions of their own, so neither would
# reach them. Windows has no SIGHUP.
STOPS = tuple(getattr(signal, name) for name in ("SIGTERM", "SIGHUP") if hasattr(signal, name))


def _interrupt(_signal: int, _frame: object) -> None:
    # Once is enough: a closing terminal can send two, and the second would cut the cleanup short.
    for number in STOPS:
        signal.signal(number, signal.SIG_IGN)
    raise KeyboardInterrupt


def _catch_stops() -> Dict[int, object]:
    """Make each of STOPS an interrupt and return the handlers replaced. A SIGHUP already ignored
    stays so: that is how `nohup` asks a run to outlive its terminal."""
    replaced = {}  # type: Dict[int, object]
    for number in STOPS:
        if number != signal.SIGTERM and signal.getsignal(number) is signal.SIG_IGN:
            continue
        replaced[number] = signal.signal(number, _interrupt)
    return replaced


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("files", nargs="*", help="test files to run; default: every one")
    parser.add_argument("--jobs", "-j", type=int, default=None,
                        help="pool size (default: all the cores but one, %d here, less the "
                             "cores other work already holds)" % default_jobs())
    parser.add_argument("--heavy-jobs", type=int, default=None, metavar="N",
                        help="heavy files to run at a time within the pool (default: four "
                             "sevenths of the pool)")
    parser.add_argument("--serial-jobs", type=int, default=1, metavar="N",
                        help="serial files to run at a time once the pool has drained "
                             "(default: %(default)s)")
    parser.add_argument("--clone", action="store_true",
                        help="run a clone of the checkout's HEAD commit, made in a temporary "
                             "folder and removed afterwards; refuses when tracked files differ "
                             "from HEAD")
    parser.add_argument("--whole-files", action="store_true",
                        help="run every file as one job, the long ones included")
    parser.add_argument("--tests-dir", default=str(ROOT / "tests"))
    parser.add_argument("--timeout", type=float, default=FILE_TIMEOUT,
                        help="seconds one job may run before it is stopped and failed")
    parser.add_argument("--list", action="store_true", help="print each file's lane and stop")
    parser.add_argument("--timings", metavar="FILE",
                        help="write each job's lane, seconds, tests and result, slowest first")
    parser.add_argument("--record-durations", action="store_true",
                        help="update the tests folder's %s with the files that passed, for the "
                             "order of later runs" % DURATIONS)
    parser.add_argument("--slice", metavar="I/N",
                        help="run share I of N level shares of the files, so N machines run the "
                             "suite between them")
    args = parser.parse_args(argv)
    if args.slice and args.record_durations:
        print("--slice and --record-durations cannot be combined: every share must be dealt from "
              "the same recorded durations", file=sys.stderr)
        return 2
    tests_dir = Path(args.tests_dir).resolve()
    known = discover(tests_dir)
    names = known
    if args.files:
        elsewhere = [item for item in args.files if os.path.dirname(item)
                     and Path(os.path.dirname(item)).resolve() != tests_dir]
        if elsewhere:
            print("not in the tests folder in use, %s: %s\n--tests-dir runs another folder's files"
                  % (tests_dir, ", ".join(elsewhere)), file=sys.stderr)
            return 2
        names = [Path(item).name for item in args.files]
        strangers = [name for name in names if name not in known]
        if strangers or len(set(names)) != len(names):
            print("not a test file in %s, or named twice: %s"
                  % (tests_dir, ", ".join(strangers or names)), file=sys.stderr)
            return 2
    before = busy_cores()
    lowered = None  # type: Optional[int]
    if args.jobs is None:
        args.jobs = jobs_under_load(default_jobs(), before)
        lowered = default_jobs() if args.jobs < default_jobs() else None
    heavy_jobs = default_heavy_jobs(args.jobs) if args.heavy_jobs is None else args.heavy_jobs
    if args.jobs < 1 or args.serial_jobs < 1 or heavy_jobs < 1:
        print("--jobs, --heavy-jobs and --serial-jobs must be at least 1", file=sys.stderr)
        return 2
    root = tests_dir
    absent = []  # type: List[str]
    try:
        if args.clone:
            # Before the files are planned: one the commit does not hold would move the others
            # between slices, and other machines slicing the commit do not have it.
            root = checkout_of(tests_dir)
            absent = untracked_tests(root, tests_dir)
            missing = [name for name in names if name in absent]
            if args.files and missing:
                raise CloneError("not in the HEAD commit, so --clone cannot run: %s"
                                 % ", ".join(missing))
            names = [name for name in names if name not in absent]
            if absent:
                print("not run, untracked and so not in the commit: %s" % ", ".join(absent))
        pooled, serial = plan(tests_dir, names)
        if args.slice:
            index, count = parse_slice(args.slice)
            recorded = read_durations(tests_dir)
            whole = len(names)
            names = sliced(pooled, recorded, index, count) + sliced(serial, recorded, index, count)
            pooled, serial = plan(tests_dir, names)
            print("slice %d of %d: %d of %d files" % (index, count, len(names), whole), flush=True)
    except (CloneError, MarkerError, DurationsError, SliceError) as error:
        print(str(error), file=sys.stderr)
        return 2
    if args.list:
        for name in pooled:
            print("pool    %s" % name)
        for name, reason in serial.items():
            print("serial  %s  (%s)" % (name, reason))
        return 0
    clone = None  # type: Optional[Path]
    run_dir, shown = tests_dir, None  # type: Tuple[Path, Optional[Tuple[str, str]]]
    if lowered is not None:
        print("pool lowered from %d to %d: other work holds %d cores; --jobs sets it outright"
              % (lowered, args.jobs, before), flush=True)
    started = time.monotonic()
    # A stop request ends the run as an interrupt does: no test process and no clone left behind.
    previous = _catch_stops() if _main_thread() else {}
    try:
        if args.clone:
            clone = clone_head(root)
            run_dir = clone / tests_dir.relative_to(root)
            shown = (str(clone), str(root))
        compile_once(run_dir)
        outcomes = run(run_dir, names, args.jobs, args.timeout, serial_jobs=args.serial_jobs,
                       heavy_jobs=heavy_jobs, shard=not args.whole_files, shown=shown)
    except CloneError as error:
        print(str(error), file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        print("\ninterrupted", file=sys.stderr)
        return 1
    finally:
        if clone is not None:
            remove_clone(clone)
        for number, handler in previous.items():
            if handler is not None:
                signal.signal(number, handler)
    after = busy_cores()
    print(summary(outcomes, args.jobs, time.monotonic() - started, tests_dir,
                  args.serial_jobs, heavy_jobs, clone=args.clone,
                  busy=None if before is None or after is None else (before, after),
                  uncommitted=[] if args.files else absent))
    if args.record_durations and outcomes:
        record_durations(tests_dir, outcomes)
    if args.timings:
        Path(args.timings).write_text("file\tlane\tseconds\ttests\tskipped\tresult\n" + "".join(
            "%s\t%s\t%.1f\t%d\t%d\t%s\n" % (outcome.name, outcome.lane, outcome.seconds,
                                             outcome.tests, outcome.skipped, outcome.why or "ok")
            for outcome in sorted(outcomes, key=lambda item: -item.seconds)), encoding="utf-8")
    return 0 if outcomes and all(outcome.passed for outcome in outcomes) else 1


if __name__ == "__main__":
    sys.exit(main())
