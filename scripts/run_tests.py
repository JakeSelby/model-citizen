#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Run the unit suite one test file per process, in parallel, with a serial lane.

Every ``tests/test*.py`` runs as ``python -m unittest discover -s tests -p <file>`` does, in a
process of its own. Files run across a pool of workers; a file that must not share the machine
runs in the serial lane instead, alone, after the pool has drained. A file joins that lane by
saying so in a line of its own, with the reason:

    # test-lane: serial (asserts a wall-clock limit)

so a new timing test declares itself and no list lives here.

Nothing may be lost on the way: a file that reports no tests, exits without a result or outlives
its time limit fails the run, and the final line carries the sum of every file's test count to
compare with a serial run of the same commit. One line is printed per file as it finishes, the
whole output only for a file that failed, and the failing files again at the end as one command.

    python3 scripts/run_tests.py                 # the whole suite
    python3 scripts/run_tests.py --jobs 4        # a smaller pool
    python3 scripts/run_tests.py tests/test_a.py tests/test_b.py
    python3 scripts/run_tests.py --list          # the lanes, running nothing
    python3 scripts/run_tests.py --timings t.tsv # each file's seconds, slowest first

Exit status: 0 when every file passed, 1 when any failed, 2 for a bad marker or argument.
"""
from __future__ import annotations

import argparse
import concurrent.futures
import fnmatch
import os
import re
import signal
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path
from typing import Dict, Iterable, List, NamedTuple, Optional, Sequence, Tuple

ROOT = Path(__file__).resolve().parent.parent
PATTERN = "test*.py"  # unittest's own discovery pattern, so no file it would run is left out
MARKER = re.compile(r"^# test-lane:(.*)$", re.MULTILINE)
SERIAL = re.compile(r"^ serial \((?P<reason>[^()]*\S[^()]*)\)$")
RAN = re.compile(r"^Ran (\d+) tests? in ", re.MULTILINE)
SKIPPED = re.compile(r"^(?:OK|FAILED) \(.*?skipped=(\d+)", re.MULTILINE)
FILE_TIMEOUT = 1800.0  # a hang guard for one file, not a budget: the slowest takes minutes
# A serial `discover` imports every test module before the first test runs, so each file ran
# with the suite's home isolation loaded whether or not it imported it. A process per file keeps
# that by loading the module first, where the tests folder has one.
PRELOAD = "isolation"
BOOT = ("import sys, unittest; sys.path.insert(0, sys.argv[1]); %s"
        "unittest.main(module=None, argv=['python -m unittest', 'discover', '-s', sys.argv[1], "
        "'-p', sys.argv[2]])")


class MarkerError(ValueError):
    """A lane marker that names no known lane or gives no reason."""


class Outcome(NamedTuple):
    name: str
    lane: str
    passed: bool
    tests: int
    skipped: int
    seconds: float
    why: str  # empty when it passed
    output: str


def default_jobs() -> int:
    """Three quarters of the cores: the tests start processes of their own."""
    return max(1, (os.cpu_count() or 2) * 3 // 4)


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


def plan(tests_dir: Path, names: Iterable[str]) -> Tuple[List[str], Dict[str, str]]:
    """The files for the pool, and the serial files with their reasons."""
    pooled, serial = [], {}  # type: Tuple[List[str], Dict[str, str]]
    for name in names:
        reason = serial_reason((tests_dir / name).read_text(encoding="utf-8"), name)
        if reason is None:
            pooled.append(name)
        else:
            serial[name] = reason
    return pooled, serial


def _stop(process: "subprocess.Popen[bytes]") -> None:
    """End the file's whole process group: a test may have left a server or a browser."""
    try:
        os.killpg(process.pid, signal.SIGKILL)
    except (OSError, AttributeError):
        process.kill()
    process.wait()


def judge(name: str, lane: str, code: Optional[int], output: str, seconds: float) -> Outcome:
    """What one file's exit status and output amount to. `code` is None for a timeout."""
    counts = RAN.findall(output)
    tests = int(counts[-1]) if counts else 0
    skips = SKIPPED.findall(output)
    skipped = int(skips[-1]) if skips else 0
    if code is None:
        why = "timed out"
    elif not counts:
        why = "exited %d without a result" % code
    elif tests == 0 and skipped == 0:  # a file that skips itself whole still says so
        why = "ran no tests"
    elif code != 0:
        why = "exit %d" % code
    else:
        why = ""
    return Outcome(name, lane, not why, tests, skipped, seconds, why, output)


def run_file(tests_dir: Path, name: str, lane: str, timeout: float,
             running: Optional[set] = None) -> Outcome:
    preload = "import %s; " % PRELOAD if (tests_dir / (PRELOAD + ".py")).is_file() else ""
    command = [sys.executable, "-c", BOOT % preload, str(tests_dir), name]
    # Tests copy source folders and scan the checkout; many processes renaming bytecode files
    # into place underneath them is the one thing a serial run never did.
    env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1")
    started = time.monotonic()
    # A file, not a pipe: a chatty test must not block on a reader, and nothing is held in memory.
    with tempfile.TemporaryFile() as log:
        process = subprocess.Popen(command, cwd=str(tests_dir.parent), env=env,
                                   stdin=subprocess.DEVNULL,
                                   stdout=log, stderr=subprocess.STDOUT, start_new_session=True)
        if running is not None:
            running.add(process)
        try:
            code = process.wait(timeout=timeout)  # type: Optional[int]
        except subprocess.TimeoutExpired:
            _stop(process)
            code = None
        finally:
            if running is not None:
                running.discard(process)
        log.seek(0)
        output = log.read().decode("utf-8", "replace")
    return judge(name, lane, code, output, time.monotonic() - started)


def _line(outcome: Outcome) -> str:
    if outcome.passed:
        detail = "%d tests" % outcome.tests
        if outcome.skipped:
            detail += ", %d skipped" % outcome.skipped
        return "ok    %-58s %s  %.1fs" % (outcome.name, detail, outcome.seconds)
    return "FAIL  %-58s %s  %.1fs" % (outcome.name, outcome.why, outcome.seconds)


def run(tests_dir: Path, names: Sequence[str], jobs: int, timeout: float,
        out=None) -> List[Outcome]:
    """Run the pool, then the serial lane, printing each file as it finishes."""
    out = sys.stdout if out is None else out
    pooled, serial = plan(tests_dir, names)
    printing = threading.Lock()
    halted = threading.Event()
    running = set()  # type: set
    outcomes = []  # type: List[Optional[Outcome]]

    def one(name: str, lane: str) -> Optional[Outcome]:
        if halted.is_set():
            return None
        outcome = run_file(tests_dir, name, lane, timeout, running)
        with printing:
            print(_line(outcome), file=out)
            if not outcome.passed:
                print(outcome.output.rstrip("\n"), file=out)
                print("----- end of %s -----" % outcome.name, file=out)
            out.flush()
        return outcome

    pool = concurrent.futures.ThreadPoolExecutor(max_workers=max(1, jobs))
    try:
        futures = [pool.submit(one, name, "pool") for name in pooled]
        outcomes.extend(future.result() for future in futures)
        for name in serial:  # only now: the pool has drained, so each of these has the machine
            outcomes.append(one(name, "serial"))
    except BaseException:  # an interrupt: leave no test process, server or browser behind
        halted.set()
        for process in list(running):
            _stop(process)
        raise
    finally:
        pool.shutdown(wait=True)
    return [outcome for outcome in outcomes if outcome is not None]


def summary(outcomes: Sequence[Outcome], jobs: int, seconds: float, tests_dir: Path) -> str:
    failed = [outcome for outcome in outcomes if not outcome.passed]
    serial = sum(1 for outcome in outcomes if outcome.lane == "serial")
    lines = ["", "Ran %d tests (%d skipped) in %d files in %dm%02ds: %d in a pool of %d, %d serial"
             % (sum(outcome.tests for outcome in outcomes),
                sum(outcome.skipped for outcome in outcomes), len(outcomes),
                seconds // 60, seconds % 60, len(outcomes) - serial, jobs, serial)]
    if failed:
        try:
            shown = tests_dir.relative_to(Path.cwd())
        except ValueError:
            shown = tests_dir
        lines.append("FAILED: %d file%s" % (len(failed), "" if len(failed) == 1 else "s"))
        lines.extend("  %s (%s)" % (outcome.name, outcome.why) for outcome in failed)
        lines.append("Rerun them: python3 scripts/run_tests.py %s" % " ".join(
            str(shown / outcome.name) for outcome in failed))
    else:
        lines.append("OK")
    return "\n".join(lines)


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("files", nargs="*", help="test files to run; default: every one")
    parser.add_argument("--jobs", "-j", type=int, default=default_jobs(),
                        help="pool size (default: three quarters of the cores, %(default)s here)")
    parser.add_argument("--tests-dir", default=str(ROOT / "tests"))
    parser.add_argument("--timeout", type=float, default=FILE_TIMEOUT,
                        help="seconds one file may run before it is stopped and failed")
    parser.add_argument("--list", action="store_true", help="print each file's lane and stop")
    parser.add_argument("--timings", metavar="FILE",
                        help="write each file's lane, seconds, tests and result, slowest first")
    args = parser.parse_args(argv)
    tests_dir = Path(args.tests_dir).resolve()
    known = discover(tests_dir)
    names = known
    if args.files:
        names = [Path(item).name for item in args.files]
        strangers = [name for name in names if name not in known]
        if strangers or len(set(names)) != len(names):
            print("not a test file in %s, or named twice: %s"
                  % (tests_dir, ", ".join(strangers or names)), file=sys.stderr)
            return 2
    if args.jobs < 1:
        print("--jobs must be at least 1", file=sys.stderr)
        return 2
    try:
        pooled, serial = plan(tests_dir, names)
    except MarkerError as error:
        print(str(error), file=sys.stderr)
        return 2
    if args.list:
        for name in pooled:
            print("pool    %s" % name)
        for name, reason in serial.items():
            print("serial  %s  (%s)" % (name, reason))
        return 0
    started = time.monotonic()
    try:
        outcomes = run(tests_dir, names, args.jobs, args.timeout)
    except KeyboardInterrupt:
        print("\ninterrupted", file=sys.stderr)
        return 1
    print(summary(outcomes, args.jobs, time.monotonic() - started, tests_dir))
    if args.timings:
        Path(args.timings).write_text("file\tlane\tseconds\ttests\tskipped\tresult\n" + "".join(
            "%s\t%s\t%.1f\t%d\t%d\t%s\n" % (outcome.name, outcome.lane, outcome.seconds,
                                             outcome.tests, outcome.skipped, outcome.why or "ok")
            for outcome in sorted(outcomes, key=lambda item: -item.seconds)), encoding="utf-8")
    return 0 if all(outcome.passed for outcome in outcomes) else 1


if __name__ == "__main__":
    sys.exit(main())
