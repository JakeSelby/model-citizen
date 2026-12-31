"""The guided first run: one draft taken from a fresh install to an applied, doctor-checked harness.

The first run keeps no record of its own. Its progress is read from the draft it creates and from
the apply journal, so abandoning it at any step changes nothing live (only governed apply writes
live configuration) and resuming needs nothing beyond the draft itself. Every step is an existing
draft operation, and the status names the `citizen` command that does each one headless.
"""
from __future__ import annotations

import json
import shlex
from pathlib import Path
from typing import Any, Dict, Iterable, List, Mapping, Optional

from . import apply as draft_apply
from . import drafts, targets

SCHEMA_VERSION = 1
DRAFT = "first-run"
STATUS_LOCK_TIMEOUT = 5.0
INIT_RECORD = "init-config.json"
CLI_COMMANDS = {
    "status": ("citizen", "draft", "first-run", "{draft}", "--json"),
    "start": ("citizen", "draft", "create", "{draft}", "--json"),
}
STATES = ("not-started", "in-progress", "interrupted", "complete")
# The order the guide walks; each step's command is the headless equivalent of what it does.
STEPS = (
    ("health", "Check the install", "citizen doctor"),
    ("draft", "Start a draft", "citizen draft create {draft} --json"),
    ("identity", "Say who you are", "citizen draft settings save {draft} --base-revision REVISION "
                                    "--idempotency-key KEY --changes changes.json --json"),
    ("preferences", "Pick a stance for each dimension",
     "citizen draft selection save {draft} --base-revision REVISION --idempotency-key KEY "
     "--changes changes.json --json"),
    ("check", "Run a free check", "citizen lint"),
    ("apply", "Review and apply", "citizen draft review {draft} --json"),
    ("done", "Confirm the doctor checks", "citizen doctor"),
)


class FirstRunError(ValueError):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


def valid_name(name: Any) -> bool:
    return isinstance(name, str) and bool(drafts.NAME.fullmatch(name))


def _journal_rows(home: Path) -> List[Dict[str, Any]]:
    path = draft_apply.journal_path(home)
    if not path.is_file():
        return []
    rows: List[Dict[str, Any]] = []
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        try:
            row = json.loads(line)
        except ValueError:
            continue
        if isinstance(row, dict) and isinstance(row.get("apply_id"), str):
            rows.append(row)
    return rows


def _choices(worktree: Path, _state: Mapping[str, Any], config: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Every configuration key the draft changes from its base, as the command that sets it."""
    base = drafts._config_value(drafts._paths(worktree)["base_config"])
    before, after = draft_apply._flatten(base), draft_apply._flatten(config)
    rows: List[Dict[str, Any]] = []
    for key in sorted(set(before) | set(after)):
        if key in before and key in after and draft_apply._canonical(before[key]) == \
                draft_apply._canonical(after[key]):
            continue
        command = ({"action": "unset", "key": key, "value": None} if key not in after else
                   {"action": "set", "key": key, "value": draft_apply._value_text(after[key])})
        rows.append(command)
    rows.sort(key=draft_apply._priority)
    return [{"key": row["key"], "action": row["action"], "value": row["value"],
             "command": draft_apply._citizen(row)} for row in rows]


def _applied_choices(intent: Mapping[str, Any]) -> List[Dict[str, Any]]:
    """The configuration commands a completed apply recorded, in the order it ran them."""
    rows: List[Dict[str, Any]] = []
    for item in intent.get("config") or []:
        if not isinstance(item, dict) or item.get("action") not in ("set", "unset"):
            continue
        command = {"action": item["action"], "key": str(item.get("key", "")),
                   "value": None if item["action"] == "unset" else str(item.get("value", ""))}
        rows.append(dict(command, command=draft_apply._citizen(command)))
    return rows


def _matches(row: Mapping[str, Any], name: str, draft: Optional[Mapping[str, Any]]) -> bool:
    """A journal row of this run: of this very draft while it exists, else of the name."""
    if draft is not None:
        return row.get("draft_id") == draft.get("draft_id")
    return row.get("draft") == name


def derive(name: str, draft: Optional[Mapping[str, Any]], rows: Iterable[Mapping[str, Any]],
           unfinished: Iterable[Mapping[str, Any]], other_drafts: Iterable[str],
           configured: bool = False) -> Dict[str, Any]:
    """The first run's state from its draft, the apply journal, the drafts beside it, and whether
    the home was already set up from the CLI."""
    rows = list(rows)
    unfinished = list(unfinished)
    completed = [row for row in rows if row.get("phase") == "completed"]
    mine = [row for row in completed if _matches(row, name, draft)]
    interrupted = [row for row in unfinished if _matches(row, name, draft)]
    blocking = [row for row in unfinished if not _matches(row, name, draft)]
    if interrupted:
        state = "interrupted"
    elif mine:
        state = "complete"
    elif draft is not None:
        state = "in-progress"
    else:
        state = "not-started"
    applied: Dict[str, Any] = {}
    # A rollback journals a completed row with the same draft; the run's result is the apply.
    applies = [row for row in mine if (row.get("kind") or "apply") == "apply"]
    if applies:
        last = applies[-1]
        intent = next((row for row in rows if row.get("phase") == "intent"
                       and row.get("apply_id") == last.get("apply_id")), {})
        applied = {"apply_id": str(last.get("apply_id", "")), "ts": str(last.get("ts", "")),
                   "revision": str(last.get("revision", "")),
                   "doctor": str(last.get("doctor", "unavailable")),
                   "choices": _applied_choices(intent)}
    return {
        "state": state,
        # Fresh: nothing was ever applied, nothing set beyond what init wrote, and no other
        # draft exists. Only then does the Studio open on the guide by itself.
        "fresh": not completed and not configured and not any(item != name for item in other_drafts),
        # Whether this run has changed anything live; a configured home may differ from defaults.
        "nothing_live_changed": state in ("not-started", "in-progress"),
        "applied": applied,
        "interrupted": draft_apply._interrupted_offer(interrupted[-1]) if interrupted else {},
        "blocked_by": draft_apply._interrupted_offer(blocking[-1]) if blocking else {},
    }


def _read_object(path: Path) -> Optional[Dict[str, Any]]:
    value = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(value, dict):
        raise ValueError("not a JSON object")
    return value


def configured(home: Path) -> bool:
    """The user has set something beyond what `citizen init` wrote: any key, identity included.

    `init` keeps a copy of the configuration it wrote; a live configuration that differs from it
    in any key was configured from the CLI. With no record (a configuration older than the record,
    or one written by `config set` alone) or anything unreadable, the home counts as configured,
    so the Studio never pushes a first run on someone who may have set up already.
    """
    path = draft_apply.config_file(home)
    if not path.is_file():
        return False
    record = draft_apply.journal_path(home).parent / INIT_RECORD
    try:
        written = _read_object(record) if record.is_file() else None
        live = _read_object(path)
    except (OSError, UnicodeError, ValueError):
        return True
    return written is None or draft_apply._canonical(live) != draft_apply._canonical(written)


def _command(template: str, name: str) -> str:
    return template.replace("{draft}", shlex.quote(name))


def status(repo: Path, name: str = DRAFT, home: Optional[Path] = None) -> Dict[str, Any]:
    """Where the first run stands and the headless commands that reproduce it. Writes nothing."""
    if not valid_name(name):
        raise FirstRunError("invalid-name", "draft name must use only letters, numbers, dots, "
                                            "underscores, and hyphens")
    repo = Path(repo).resolve()
    home = draft_apply.home_dir() if home is None else Path(home)
    try:
        try:
            worktree, _state = drafts.find(repo, name)
            draft: Optional[Dict[str, Any]] = drafts.describe(repo, worktree)
        except drafts.DraftError as exc:
            if exc.code != "not-found":
                raise
            draft = None
        others = [item["name"] for item in drafts.list_drafts(repo)]
        derived = derive(name, draft, _journal_rows(home), draft_apply.unfinished_applies(home),
                         others, configured(home))
        choices: List[Dict[str, Any]] = []
        if derived["applied"]:
            choices = derived["applied"].pop("choices")
        elif draft is not None:
            # Bounded: a save's checks hold the writer lock for minutes; report busy instead.
            # The draft fields and its choices come from one snapshot, so they describe the same
            # revision even when a save lands between the two reads.
            draft, choices = drafts.read_snapshot(
                repo, name, lambda tree, state, config: (drafts.describe(repo, tree, state),
                                                         _choices(tree, state, config)),
                lock_timeout=STATUS_LOCK_TIMEOUT)
    except drafts.DraftError as exc:
        raise FirstRunError(exc.code, str(exc)) from exc
    except OSError as exc:
        raise FirstRunError("unreadable", "first-run state could not be read: %s" % exc) from exc
    public_draft = {} if draft is None else {
        key: draft[key] for key in ("name", "draft_id", "revision", "base_revision", "behind_installed", "created_at")}
    headless = [item["command"] for item in choices] + ["citizen sync", "citizen doctor"]
    agent = [_command(STEPS[1][2], name)] + [
        _command(template, name) for step, _label, template in STEPS[2:4]] + [
        _command("citizen draft review {draft} --json", name),
        _command(" ".join(draft_apply.CLI_COMMANDS["apply"]).replace("{revision}", "REVISION"), name),
    ]
    return dict(
        derived,
        schema_version=SCHEMA_VERSION,
        draft_name=name,
        draft=public_draft,
        steps=[{"id": step, "label": label, "command": _command(template, name)}
               for step, label, template in STEPS],
        choices=choices,
        commands={"headless": headless, "agent": agent,
                  "status": "citizen draft first-run --json" if name == DRAFT
                  else _command(" ".join(CLI_COMMANDS["status"]), name)},
    )


CLEARED, NOTHING, KEPT, FAILED, BUSY = "cleared", "nothing", "kept", "failed", "busy"
CLEAR_LOCK_TIMEOUT = 2.0


def clear_partial(repo: Path, name: str) -> str:
    """Remove what an interrupted `draft create` left: a branch and worktree with no draft state.

    A create killed partway (a timeout) can leave `draft/NAME` checked out, possibly still locked
    as initializing, with no state file, so `find` reports not-found and every later create fails
    on the existing branch. Returns `cleared`, `nothing` when there was no leftover, `kept` when
    the leftover may hold work (draft state present or unknown, or a commit beyond the installed
    revision) and is left for the user, `failed` when git did not remove it, or `busy` when
    there is something to remove and a create holds the repository's create lock, since what
    looks half-built may be its checkout.

    Looking removes nothing, so it takes no lock: `nothing` and `kept` are answered whatever
    else the repository is creating. Only a removal waits for the lock, and looks again under it.
    """
    repo = Path(repo).resolve()
    verdict = _clear_partial(repo, name, remove=False)
    if verdict != _REMOVABLE:
        return verdict
    try:
        with drafts.create_lock(repo, CLEAR_LOCK_TIMEOUT):
            return _clear_partial(repo, name, remove=True)
    except drafts.DraftError as exc:
        return BUSY if exc.code == "busy" else FAILED


_REMOVABLE = "removable"


def _clear_partial(repo: Path, name: str, remove: bool) -> str:
    """Judge the leftover and, when `remove` is set, remove one that holds no work."""
    branch = "draft/" + name
    shown = drafts._git(repo, "show-ref", "--verify", "--quiet", "refs/heads/" + branch, check=False)
    listed = targets.worktree_records(repo)
    if listed is None:
        return FAILED
    worktree = None
    initializing = False
    for record in listed:
        if record["branch"] == "refs/heads/" + branch:
            worktree = record["path"]
            initializing = record["locked"]
    if shown.returncode != 0 and worktree is None:
        return NOTHING
    if worktree is not None and worktree.exists():
        if (worktree / ".git").exists():
            try:
                if drafts._paths(worktree)["state"].exists():
                    return KEPT
            except drafts.DraftError:
                return KEPT  # state unknown: never force-remove what may be a real draft
            if not initializing:
                # A finished checkout may hold an edit or a new file; the forced remove below
                # would bypass git's own clean-worktree check, so make that check here.
                local = drafts._git(worktree, "status", "--porcelain", "--untracked-files=all",
                                    check=False)
                if local.returncode != 0 or local.stdout.strip():
                    return KEPT
        elif any(worktree.iterdir()):
            return KEPT
    if shown.returncode == 0:
        ahead = drafts._git(repo, "rev-list", "--count", "HEAD.." + branch, check=False)
        if ahead.returncode != 0 or ahead.stdout.strip() != "0":
            return KEPT
    if not remove:
        return _REMOVABLE
    if worktree is not None:
        # Twice forced: a create killed mid-checkout leaves the worktree locked as initializing.
        removed = drafts._git(repo, "worktree", "remove", "--force", "--force", str(worktree), check=False)
        if removed.returncode != 0 and worktree.exists():
            return FAILED
    if drafts._git(repo, "worktree", "prune", check=False).returncode != 0:
        return FAILED
    if shown.returncode == 0:
        if drafts._git(repo, "branch", "-D", branch, check=False).returncode != 0:
            return FAILED
    still = drafts._git(repo, "show-ref", "--verify", "--quiet", "refs/heads/" + branch, check=False)
    return FAILED if still.returncode == 0 else CLEARED
