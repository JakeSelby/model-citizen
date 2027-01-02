# SPDX-License-Identifier: MIT
"""Bounded, read-only Studio activity over the harness evidence ledgers.

The decision ledger is one live file and the rotated files the hook keeps beside it
(`decisions.jsonl.1` is the newest). A page reads back through them as one stream.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import os
import re
import shlex
import urllib.parse
from pathlib import Path
from typing import BinaryIO, Dict, Iterator, List, NamedTuple, Optional, Tuple

SCHEMA_VERSION = 1
DEFAULT_LIMIT = 25
MAX_LIMIT = 100
READ_CHUNK = 64 * 1024
HEAD_CHUNK = 8 * 1024
MAX_LINE_BYTES = 256 * 1024
MAX_SCAN_ROWS = 1_000
MAX_SCAN_BYTES = 4 * 1024 * 1024
# A page that names an outcome, a date or command text reads further, past the whole default retention (four
# files of 8 MiB): the reader named what to find, and other rows are dropped before they are built
# into entries.
MAX_REACH_ROWS = 100_000
MAX_REACH_BYTES = 40 * 1024 * 1024
# Two processes may append a little out of order, so a date's edges are read with this margin.
ORDER_SLACK = 300
MAX_OWNERSHIP_BYTES = 8 * 1024 * 1024
FILTERS = ("session", "repository", "hook", "outcome")
# `since` and `until` are whole UTC days, both included; `search` is text in the command.
REACH = ("since", "until", "search")
DAY = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}\Z")
POLICY_HOOKS = Path(__file__).resolve().parents[3] / "policy" / "hooks"
HOOK_MODULE = re.compile(r"hooks/[a-z0-9][a-z0-9-]*\Z")
APPLY_ID = re.compile(r"[0-9a-f]{32}\Z")


class ActivityError(ValueError):
    """An activity query could not be honored as written."""


class ActivityReadError(OSError):
    """A ledger cannot be read within the public Activity bounds."""


def default_state_root(home: Optional[Path] = None) -> Path:
    root = Path(home) if home is not None else Path(
        os.environ.get("HARNESS_HOME") or os.environ.get("HOME") or Path.home())
    return root / ".local" / "state" / "agent-harness"


class Ledger(NamedTuple):
    """One open decision ledger file. `key` names its first row, so it survives a rotation."""
    stream: BinaryIO
    size: int
    key: str


def _first_line(stream: BinaryIO) -> bytes:
    stream.seek(0)
    head = b""
    while b"\n" not in head and len(head) <= MAX_LINE_BYTES:
        chunk = stream.read(HEAD_CHUNK)
        if not chunk:
            break
        head += chunk
    return head.split(b"\n", 1)[0]


def _open_ledger(path: Path) -> Ledger:
    stream = path.open("rb")
    try:
        size = stream.seek(0, os.SEEK_END)
        return Ledger(stream, size, hashlib.sha256(_first_line(stream)).hexdigest()[:12])
    except OSError:
        stream.close()
        raise


def _rotated_paths(live: Path) -> List[Path]:
    """`live`'s rotated files, newest first."""
    prefix = live.name + "."
    numbers = []
    try:
        for name in os.listdir(str(live.parent)):
            suffix = name[len(prefix):]
            if name.startswith(prefix) and suffix.isascii() and suffix.isdigit():
                numbers.append(int(suffix))
    except OSError:
        return []
    return [live.with_name(prefix + str(number)) for number in sorted(numbers)]


def _open_rotated(live: Path, opened: List[Ledger]) -> List[str]:
    """Append each readable rotated file to `opened`; return the names of those that were not.

    The files are opened before any is read, so a rotation during the page moves no row under it.
    One between two opens shows a file again under its next number, which its key gives away.
    """
    failed = []
    seen = {ledger.key for ledger in opened}
    for path in _rotated_paths(live):
        try:
            ledger = _open_ledger(path)
        except FileNotFoundError:
            continue
        except OSError:
            failed.append(path.name)
            continue
        if not ledger.size or ledger.key in seen:
            ledger.stream.close()
            continue
        seen.add(ledger.key)
        opened.append(ledger)
    return failed


# Where a page reads back from: an index into the open ledgers, newest first, and a byte offset.
# None is past the oldest row.
Position = Optional[Tuple[int, int]]


def _position(ledgers: List[Ledger], index: int, offset: int) -> Position:
    """`offset` in `ledgers[index]`, or the end of the next older file when it is at the start."""
    while index < len(ledgers):
        if offset > 0:
            return index, offset
        index += 1
        offset = ledgers[index].size if index < len(ledgers) else 0
    return None


def _cursor(value: str, ledgers: List[Ledger], confirmations_size: int) -> Tuple[Position, int]:
    """(decision position, confirmation ledger end) a page reads back from.

    `v1:N` names the decision ledger alone and `v2:N:M` both ledgers (`CONFIRMATIONS`). They are
    issued only while there is no rotated file, so after a rotation they mean the oldest file.
    `v3:KEY:N:M` names the decision file by its key; `-` is past the oldest row.
    """
    if not value:
        return _position(ledgers, 0, ledgers[0].size if ledgers else 0), confirmations_size
    parts = value.split(":")
    index = len(ledgers) - 1
    try:
        if parts[0] == "v1" and len(parts) == 2:
            offset, confirmed = int(parts[1]), 0
        elif parts[0] == "v2" and len(parts) == 3:
            offset, confirmed = int(parts[1]), int(parts[2])
        elif parts[0] == "v3" and len(parts) == 4:
            offset, confirmed = int(parts[2]), int(parts[3])
            keys = [ledger.key for ledger in ledgers]
            if parts[1] in keys:
                index = keys.index(parts[1])
            elif parts[1] != "-" or offset:
                raise ActivityError("activity cursor names a decision file that is gone")
        else:
            raise ValueError(value)
    except ActivityError:
        raise
    except ValueError as exc:
        raise ActivityError("activity cursor is invalid") from exc
    size = ledgers[index].size if ledgers else 0
    if not 0 <= offset <= size or not 0 <= confirmed <= confirmations_size:
        raise ActivityError("activity cursor is outside the decision ledger")
    return (_position(ledgers, index, offset) if ledgers else None), confirmed


def _confirmed_end(value: str, confirmations_size: int) -> int:
    """The confirmation half of a cursor whose decision half cannot be checked."""
    parts = value.split(":")
    last = parts[-1] if parts[0] in ("v2", "v3") else ""
    return min(int(last), confirmations_size) if last.isdecimal() else (
        0 if value else confirmations_size)


def _cursor_text(ledgers: List[Ledger], position: Position, confirmed: int, both: bool) -> str:
    """The cursor that resumes at `position` and `confirmed`, or "" when nothing is older."""
    if position is None and confirmed <= 0:
        return ""
    if len(ledgers) > 1:
        key, offset = (ledgers[position[0]].key, position[1]) if position else ("-", 0)
        return "v3:%s:%d:%d" % (key, offset, confirmed)
    offset = position[1] if position else 0
    return "v2:%d:%d" % (offset, confirmed) if both else "v1:%d" % offset


# Confirmations a person gave with the decision log switched off (`presence.CONSENT_LEDGER`).
CONFIRMATIONS = "confirmations.jsonl"


def _confirmation_rows(path: Path, end: int, limit: int, filters: Dict[str, str],
                       reach: "Reach") -> Tuple[List[Tuple[int, Dict[str, object]]], int, bool]:
    """Up to `limit` matching confirmations before `end`, newest first, with their offsets; the
    offset the scan stopped at, and whether it reached the start of the file. The scan stops at
    `MAX_SCAN_ROWS` rows or `MAX_SCAN_BYTES` bytes, blank lines included."""
    found = []  # type: List[Tuple[int, Dict[str, object]]]
    stopped, scanned, scanned_bytes = end, 0, 0
    with path.open("rb") as stream:
        for offset, line in _reverse_lines(stream, end):
            stopped = offset
            scanned_bytes += len(line) + 1
            if line:
                scanned += 1
            if line and len(line) <= MAX_LINE_BYTES:
                row = _row(line)
                if row is not None and reach.past(row):
                    return found, stopped, True
                item = _event_entry(row) if row is not None and reach.holds(row) else None
                if item is not None and item["kind"] == "person-confirmed":
                    item["id"] = "%s@c%d" % (item["id"], offset)
                    if _matches(item, filters):
                        found.append((offset, item))
            if len(found) >= limit or scanned >= MAX_SCAN_ROWS or scanned_bytes >= MAX_SCAN_BYTES:
                return found, stopped, stopped == 0
    return found, stopped, True


def _reverse_lines(stream: BinaryIO, end: int) -> Iterator[Tuple[int, bytes]]:
    """Yield `(line_start, line)` newest first without loading the file whole. Blank lines are
    yielded empty, so a scan budget charges their bytes too."""
    position = end
    buffer = b""
    while position:
        amount = min(READ_CHUNK, position)
        position -= amount
        stream.seek(position)
        buffer = stream.read(amount) + buffer
        if len(buffer) > MAX_LINE_BYTES + READ_CHUNK:
            raise ActivityReadError("decision ledger row exceeds the safe read limit")
        lines = buffer.split(b"\n")
        buffer = lines[0]
        line_start = position + sum(len(line) + 1 for line in lines)
        for line in reversed(lines[1:]):
            line_start -= len(line) + 1
            yield line_start, line
    if buffer:
        yield 0, buffer


def _row(line: bytes) -> Optional[Dict[str, object]]:
    try:
        row = json.loads(line.decode("utf-8"))
    except (UnicodeError, ValueError):
        return None
    return row if isinstance(row, dict) else None


def _seconds(value: object) -> Optional[float]:
    """A recorded UTC timestamp in epoch seconds, or None for one that cannot be read."""
    if not isinstance(value, str) or not value:
        return None
    try:
        moment = dt.datetime.fromisoformat(value[:-1] + "+00:00" if value.endswith("Z") else value)
    except ValueError:
        return None
    return (moment if moment.tzinfo else moment.replace(tzinfo=dt.timezone.utc)).timestamp()


def _day(value: str, name: str) -> Optional[dt.date]:
    if not value:
        return None
    try:
        if DAY.match(value):
            return dt.date.fromisoformat(value)
    except ValueError:
        pass
    raise ActivityError("activity %s must be a date as YYYY-MM-DD" % name)


class Reach:
    """The dates, outcome and command text a request asks for, decided on the raw row."""

    def __init__(self, filters: Dict[str, str]):
        since, until = _day(filters["since"], "since"), _day(filters["until"], "until")
        if since and until and since > until:
            raise ActivityError("activity since must not be after until")
        midnight = dt.time(tzinfo=dt.timezone.utc)
        self.start = dt.datetime.combine(since, midnight).timestamp() if since else None
        # Exclusive: the midnight that ends the `until` day.
        self.end = dt.datetime.combine(until, midnight).timestamp() + 86_400 if until else None
        self.text = filters["search"].strip().casefold()
        self.outcome = filters["outcome"].strip().casefold()
        self.active = bool(since or until or self.text or self.outcome)

    def past(self, row: Dict[str, object]) -> bool:
        """Whether `row` is old enough that no older row can be in the dates."""
        moment = _seconds(row.get("ts")) if self.start is not None else None
        return moment is not None and moment < self.start - ORDER_SLACK

    def holds(self, row: Dict[str, object]) -> bool:
        """Whether `row` can be in the page, from its raw fields alone."""
        answer = row.get("deterministic_answer")
        if (self.outcome and row.get("kind") == "decision" and isinstance(answer, str)
                and self.outcome not in _decision_state(answer).casefold()):
            return False
        if self.start is not None or self.end is not None:
            moment = _seconds(row.get("ts"))
            if moment is None or (self.start is not None and moment < self.start) or (
                    self.end is not None and moment >= self.end):
                return False
        if not self.text:
            return True
        command = row.get("input") if row.get("kind") == "decision" else _detail(row).get("command")
        return isinstance(command, str) and self.text in command.casefold()

    def seek(self, ledgers: List[Ledger]) -> Position:
        """The newest position that can hold a row in the dates, found by bisection."""
        if self.end is None:
            return _position(ledgers, 0, ledgers[0].size if ledgers else 0)
        bound = self.end + ORDER_SLACK
        for index, ledger in enumerate(ledgers):
            oldest = _dated_row(ledger.stream, 0, ledger.size)
            if oldest is None or oldest[1] < bound:
                return _position(ledgers, index, _seek(ledger, bound))
        return None


def _dated_row(stream: BinaryIO, start: int, end: int) -> Optional[Tuple[int, float]]:
    """The first complete row from `start` with a readable time, as (offset, seconds), looking no
    further than one row of the largest size. `start` is 0 or the middle of any row."""
    stream.seek(start)
    data, offset = b"", start
    partial = start > 0
    budget = min(end - start, MAX_LINE_BYTES + READ_CHUNK)
    while budget > 0:
        chunk = stream.read(min(HEAD_CHUNK, budget))
        if not chunk:
            break
        budget -= len(chunk)
        lines = (data + chunk).split(b"\n")
        data = lines.pop()
        for line in lines:
            row = None if partial else _row(line)
            moment = _seconds(row.get("ts")) if row is not None else None
            if moment is not None:
                return offset, moment
            partial = False
            offset += len(line) + 1
    return None


def _seek(ledger: Ledger, bound: float) -> int:
    """An offset past every row older than `bound`, at most about one chunk too late."""
    low, high = 0, ledger.size
    while high - low > READ_CHUNK:
        middle = (low + high) // 2
        found = _dated_row(ledger.stream, middle, high)
        if found is None:  # nothing to compare: keep the last offset known to be late enough
            break
        if found[1] < bound:
            low = found[0]
        else:
            high = found[0]
    return high


def _detail(row: Dict[str, object]) -> Dict[str, object]:
    value = row.get("detail")
    return value if isinstance(value, dict) else {}


def _repository(row: Dict[str, object], detail: Dict[str, object]) -> str:
    for source in (detail, row):
        for name in ("repository", "repo", "counterparty"):
            value = source.get(name)
            if isinstance(value, str) and value:
                return value
    return ""


def _module(row: Dict[str, object]) -> str:
    value = row.get("module")
    if not isinstance(value, str) or not HOOK_MODULE.fullmatch(value):
        return ""
    source = POLICY_HOOKS / (value.removeprefix("hooks/") + ".py")
    return value if source.is_file() and source.resolve().parent == POLICY_HOOKS.resolve() else ""


def _library_href(module: str) -> str:
    if not module.startswith("hooks/"):
        return ""
    source = "policy/" + module + ".py"
    return "/harness/sources/modules?path=" + urllib.parse.quote(source, safe="/")


def _decision_state(answer: str) -> str:
    if answer in ("deny", "blocked"):
        return "refused"
    if answer == "ask":
        return "confirmation-required"
    if answer in ("allow", "released", "passed"):
        return "allowed"
    return answer or "unknown"


def _decision_detail(row: Dict[str, object], point: str, command: str) -> Dict[str, object]:
    detail = _detail(row)
    if detail or point not in ("governance", "decision-provider"):
        return detail
    try:
        value = json.loads(command)
    except ValueError:
        return {}
    return value if isinstance(value, dict) else {}


def _decision_reason(point: str, answer: str, detail: Dict[str, object]) -> str:
    recorded = detail.get("reason")
    if isinstance(recorded, str) and recorded:
        return recorded
    if answer in ("deny", "blocked"):
        return "%s refused this command under the active guardrails." % (point or "Harness")
    if answer == "ask":
        return "%s required confirmation before this command could run." % (point or "Harness")
    if answer in ("allow", "released", "passed"):
        return "%s allowed this action under the active guardrails." % (point or "Harness")
    return "%s recorded %s." % (point or "Harness", answer or "an unknown decision")


def _decision_entry(row: Dict[str, object]) -> Optional[Dict[str, object]]:
    identity = row.get("decision_id")
    answer = row.get("deterministic_answer")
    if not isinstance(identity, str) or not identity or not isinstance(answer, str):
        return None
    point = row.get("point") if isinstance(row.get("point"), str) else ""
    module = _module(row)
    state = _decision_state(answer)
    command = row.get("input") if isinstance(row.get("input"), str) else ""
    title = {
        "refused": "Command refused",
        "confirmation-required": "Command needed confirmation",
        "allowed": "Command allowed",
    }.get(state, "Harness decision")
    detail = _decision_detail(row, point, command)
    grade = row.get("grade", detail.get("grade"))
    return {
        "id": "decision:" + identity,
        "timestamp": row.get("ts") if isinstance(row.get("ts"), str) else "",
        "source": "decision-log",
        "kind": "decision",
        "title": title,
        "outcome": state,
        "reason": _decision_reason(point, answer, row if point == "grade-bash" and
                                   row.get("reason") else detail),
        "actor": row.get("runtime") if isinstance(row.get("runtime"), str) else "harness",
        "session": row.get("session_id") if isinstance(row.get("session_id"), str) else "",
        "repository": _repository(row, detail),
        "hook": module,
        "grade": str(grade) if isinstance(grade, int) and not isinstance(grade, bool) else "unknown",
        "command": command,
        "draft": "",
        "files": [],
        "evidence_href": _library_href(module),
        "evidence_label": "Open %s in Sources" % module if module else "",
        "apply_id": "",
        "rollback_target": "",
    }


def _strings(value: object) -> List[str]:
    if not isinstance(value, list):
        return []
    return [item for item in value if isinstance(item, str)]


def _event_entry(row: Dict[str, object]) -> Optional[Dict[str, object]]:
    event = row.get("event")
    if not isinstance(event, str) or not event.startswith("studio."):
        return None
    detail = _detail(row)
    action = event.split(".", 1)[1]
    draft = detail.get("draft") if isinstance(detail.get("draft"), str) else ""
    files = _strings(detail.get("files"))
    outcome = detail.get("outcome") if isinstance(detail.get("outcome"), str) else "completed"
    identity = row.get("id") if isinstance(row.get("id"), str) else ""
    if not identity:
        basis = json.dumps(row, sort_keys=True, separators=(",", ":"))
        identity = hashlib.sha256(basis.encode("utf-8")).hexdigest()[:24]
    titles = {"apply": "Draft applied", "rollback": "Apply rolled back",
              "person-confirmed": "Spend or apply confirmed in person"}
    if action == "rollback" and outcome != "completed":
        # An interrupted rollback that recovery undid, or one that failed.
        titles["rollback"] = {"recovered": "Rollback undone",
                              "abandoned": "Rollback abandoned"}.get(outcome, "Rollback failed")
    # The journal id of an apply or rollback; a completed one is what `citizen draft rollback` takes.
    apply_id = (identity if action in ("apply", "rollback") and APPLY_ID.fullmatch(identity)
                else "")
    # A rollback links to the apply (or rollback) it reversed, by that entry's Activity id.
    reverses = detail.get("reverses") if action == "rollback" else None
    linked = isinstance(reverses, str) and APPLY_ID.fullmatch(reverses) is not None
    return {
        "id": "studio:" + identity,
        "timestamp": row.get("ts") if isinstance(row.get("ts"), str) else "",
        "source": "studio-action",
        "kind": action,
        "title": titles.get(action) or "Studio " + action.replace("-", " "),
        "outcome": outcome,
        "reason": detail.get("reason") if isinstance(detail.get("reason"), str)
            else "Studio recorded the governed %s action." % action,
        "actor": detail.get("actor") if isinstance(detail.get("actor"), str) else "Studio",
        "session": detail.get("session") if isinstance(detail.get("session"), str) else "",
        "repository": _repository(row, detail),
        "hook": "",
        "grade": "unknown",
        "command": detail.get("command") if isinstance(detail.get("command"), str) else "",
        "draft": draft,
        "files": files,
        "evidence_href": "/harness/hooks?tab=log&apply=" + urllib.parse.quote(str(reverses), safe="")
        if linked else "",
        "evidence_label": "Open the change this rolled back" if linked else "",
        "apply_id": apply_id,
        "rollback_target": apply_id if outcome == "completed" else "",
    }


def _entry(row: Dict[str, object]) -> Optional[Dict[str, object]]:
    if row.get("kind") == "decision":
        return _decision_entry(row)
    if row.get("kind") == "event":
        return _event_entry(row)
    return None


def _matches(entry: Dict[str, object], filters: Dict[str, str]) -> bool:
    fields = {"session": "session", "repository": "repository", "hook": "hook",
              "outcome": "outcome"}
    for name, field in fields.items():
        wanted = filters[name].strip().casefold()
        actual = str(entry[field]).casefold()
        if wanted and wanted not in actual:
            return False
    return True


def _ownership_source(path: Path) -> Dict[str, object]:
    if not path.exists():
        return {"id": "ownership-journal", "status": "empty",
                "message": "No ownership snapshot has been recorded."}
    try:
        if path.stat().st_size > MAX_OWNERSHIP_BYTES:
            raise ActivityError("ownership journal exceeds the safe read limit")
        with path.open(encoding="utf-8") as stream:
            data = json.load(stream)
        records = data.get("files") if isinstance(data, dict) else None
        if not isinstance(records, dict):
            raise ActivityError("ownership journal has an invalid shape")
    except (OSError, UnicodeError, ValueError, ActivityError) as exc:
        return {"id": "ownership-journal", "status": "failed", "message": str(exc)}
    return {"id": "ownership-journal", "status": "current",
            "message": "Current ownership snapshot records %d owned file%s." % (
                len(records), "" if len(records) == 1 else "s")}


def _request(value: Dict[str, object]) -> Tuple[int, str, Dict[str, str]]:
    allowed = set(FILTERS + REACH) | {"limit", "cursor"}
    if set(value) - allowed:
        raise ActivityError("activity request has unsupported fields")
    limit = value.get("limit", DEFAULT_LIMIT)
    cursor = value.get("cursor", "")
    if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= MAX_LIMIT:
        raise ActivityError("activity limit must be from 1 to %d" % MAX_LIMIT)
    if not isinstance(cursor, str):
        raise ActivityError("activity cursor must be a string")
    filters = {}
    for name in FILTERS + REACH:
        item = value.get(name, "")
        if not isinstance(item, str):
            raise ActivityError("activity filter %s must be a string" % name)
        filters[name] = item
    return limit, cursor, filters


def _command(limit: int, cursor: str, filters: Dict[str, str], json_output: bool = True) -> str:
    words = ["citizen", "activity"]
    if json_output:
        words.append("--json")
    words.extend(["--limit", str(limit)])
    if cursor:
        words.extend(["--cursor", cursor])
    for name in FILTERS + REACH:
        if filters[name]:
            # `=` keeps a value that starts with a dash from reading as an option.
            words.extend(["--%s=%s" % (name, filters[name])] if filters[name].startswith("-")
                         else ["--" + name, filters[name]])
    return " ".join(shlex.quote(word) for word in words)


class _Scan:
    """One page's read back through the open decision files."""

    def __init__(self, ledgers: List[Ledger], start: Position):
        self.ledgers = ledgers
        self.found = []  # type: List[Tuple[Position, Dict[str, object]]]
        # Where the next page resumes; None once the scan is done.
        self.next = start
        self.malformed = 0
        self.limited = False
        self.ended_by_date = False

    def run(self, limit: int, filters: Dict[str, str], reach: Reach) -> None:
        if self.next is None:
            return
        max_rows = MAX_REACH_ROWS if reach.active else MAX_SCAN_ROWS
        max_bytes = MAX_REACH_BYTES if reach.active else MAX_SCAN_BYTES
        rows = scanned = 0
        first, end = self.next
        for index in range(first, len(self.ledgers)):
            ledger = self.ledgers[index]
            for offset, line in _reverse_lines(ledger.stream, end if index == first else ledger.size):
                size = len(line) + 1
                # The first row of a page is always read, so a page never stalls on one large row.
                if (rows or not line) and scanned and scanned + size > max_bytes:
                    self.limited = True
                    return
                scanned += size
                rows += 1 if line else 0
                if line and not self._keep(index, offset, line, filters, reach):
                    self.next = None
                    self.ended_by_date = True
                    return
                self.next = _position(self.ledgers, index, offset)
                if self.next is None or len(self.found) >= limit:
                    return
                if rows >= max_rows or scanned >= max_bytes:
                    self.limited = True
                    return
        self.next = None

    def _keep(self, index: int, offset: int, line: bytes, filters: Dict[str, str],
              reach: Reach) -> bool:
        """Record the line's entry when it matches; False once it is older than the dates."""
        row = _row(line) if len(line) <= MAX_LINE_BYTES else None
        if row is None:
            self.malformed += 1
            return True
        if reach.past(row):
            return False
        item = _entry(row) if reach.holds(row) else None
        if item is not None:
            # A file's own offsets repeat in the next one, so an older file adds its key.
            item["id"] = "%s@%d" % (item["id"], offset) if not index else "%s@%s.%d" % (
                item["id"], self.ledgers[index].key, offset)
            if _matches(item, filters):
                self.found.append(((index, offset), item))
        return True


def _oldest(ledgers: List[Ledger]) -> str:
    """The time of the oldest decision kept, or "" when none can be read."""
    for ledger in reversed(ledgers):
        found = _dated_row(ledger.stream, 0, ledger.size)
        if found is not None:
            return dt.datetime.fromtimestamp(found[1], dt.timezone.utc).strftime(
                "%Y-%m-%dT%H:%M:%SZ")
    return ""


def _decision_source(scan: _Scan, unread: List[str], oldest: str) -> Dict[str, object]:
    notes = []
    if scan.malformed:
        notes.append("%d malformed row%s skipped." % (
            scan.malformed, "" if scan.malformed == 1 else "s"))
    if unread:
        notes.append("Could not read %s." % ", ".join(unread))
    status = "partial" if notes else "current"
    if scan.limited:
        notes.append("Decision ledger page scan limit reached; continue with the returned cursor.")
    elif scan.ended_by_date:
        notes.append("Decision ledger read back to the first day asked for.")
    elif scan.next is None and oldest:
        notes.append("Decision ledger read to its oldest kept row, %s." % oldest[:10])
    elif not notes:
        notes.append("Decision ledger available.")
    return {"id": "decision-log", "status": status, "message": " ".join(notes)}


def query(state_root: Path, request: Dict[str, object]) -> Dict[str, object]:
    """Return one newest-first page while keeping ledger reads bounded by a cursor."""
    ledgers = []  # type: List[Ledger]
    try:
        return _query(Path(state_root), request, ledgers)
    finally:
        for ledger in ledgers:
            ledger.stream.close()


def _query(state_root: Path, request: Dict[str, object],
           ledgers: List[Ledger]) -> Dict[str, object]:
    limit, cursor_text, filters = _request(request)
    reach = Reach(filters)
    decisions = state_root / "decisions.jsonl"
    ownership_source = _ownership_source(state_root / "ownership.json")
    confirmations = state_root / CONFIRMATIONS
    confirmation_source = None  # type: Optional[Dict[str, object]]
    try:
        confirmations_size = confirmations.stat().st_size if confirmations.is_file() else 0
    except OSError:
        confirmations_size = 0
    failure = ""
    if decisions.exists():
        try:
            live = _open_ledger(decisions)
            if live.size:
                ledgers.append(live)
            else:
                live.stream.close()
        except OSError as exc:
            failure = str(exc)
    unread = _open_rotated(decisions, ledgers)
    start, confirmations_end = None, confirmations_size  # type: Position, int
    oldest = ""
    if failure:
        # A cursor cannot be checked against a ledger that did not open; the source says so, and
        # the confirmation ledger still pages.
        confirmations_end = _confirmed_end(cursor_text, confirmations_size)
    else:
        start, confirmations_end = _cursor(cursor_text, ledgers, confirmations_size)
    scan = _Scan(ledgers, start)
    try:
        if not failure:
            oldest = _oldest(ledgers)
            if not cursor_text:
                start = scan.next = reach.seek(ledgers)
            scan.run(limit, filters, reach)
    except OSError as exc:
        failure = str(exc)
        scan.next = None
    if failure:
        decision_source = {"id": "decision-log", "status": "failed", "message": failure}
    elif not ledgers and not unread:
        decision_source = {"id": "decision-log", "status": "empty",
                           "message": "No decisions have been recorded."}
    else:
        decision_source = _decision_source(scan, unread, oldest)
    entries = [item for _place, item in scan.found]
    decision_next, confirmation_next = scan.next, 0
    if confirmations_size:
        # One stream: the newest `limit` of both ledgers; each resumes after its oldest kept row.
        try:
            found, stopped, done = _confirmation_rows(confirmations, confirmations_end, limit,
                                                      filters, reach)
            confirmation_source = {"id": "confirmation-ledger", "status": "current",
                                   "message": "Confirmation ledger available."}
        except OSError as exc:
            # Keep the offset so the next page retries the ledger rather than ending its paging.
            found, stopped, done = [], confirmations_end, confirmations_end == 0
            confirmation_source = {"id": "confirmation-ledger", "status": "failed",
                                   "message": "Confirmation ledger could not be read: %s" % exc}
        # Each ledger is newest first already; a two-way merge keeps a prefix of each, so each
        # resumes exactly after the last row it gave this page.
        decided = scan.found
        kept, i, j = [], 0, 0
        while len(kept) < limit and (i < len(decided) or j < len(found)):
            if j >= len(found) or (i < len(decided) and str(decided[i][1]["timestamp"])
                                   >= str(found[j][1]["timestamp"])):
                kept.append(decided[i][1])
                i += 1
            else:
                kept.append(found[j][1])
                j += 1
        if i < len(decided):
            decision_next = _position(ledgers, *decided[i - 1][0]) if i else start
        if j < len(found):
            confirmation_next = found[j - 1][0] if j else confirmations_end
        else:
            confirmation_next = 0 if done else stopped
        entries = kept
    else:
        entries.sort(key=lambda item: (str(item["timestamp"]), str(item["id"])), reverse=True)
    next_cursor = _cursor_text(ledgers, decision_next, confirmation_next, bool(confirmations_size))
    return {
        "schema_version": SCHEMA_VERSION,
        "entries": entries,
        "next_cursor": next_cursor,
        "sources": [decision_source, ownership_source]
        + ([confirmation_source] if confirmation_source is not None else []),
        "filters": filters,
        "oldest": oldest,
        "command": _command(limit, cursor_text, filters),
        "next_command": _command(limit, next_cursor, filters, json_output=False)
            if next_cursor else "",
    }
