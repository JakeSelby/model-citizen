#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""PreToolUse policy: keep a session's edits out of a repository's primary checkout.

Answers for Edit, Write, MultiEdit and NotebookEdit through the lifecycle coordinator, in every git
repository. The first guarded edit of a session in a checkout warns and every later one, on any
path, is denied: what is checked is the session's place, not one file. A session with no id only
ever warns, because its repeats cannot be told from another session's first edit.

A repository changes that in a fenced block under the `## Worktree guard` heading of its agent
instructions, in the file and by the reader `stop-gate.py` uses for its gate. The line `off` opts
the repository out. Every other line is a path that stays editable in the primary checkout,
relative to the repository root and matched the way a write-intent claim is (`matches` in
`lib/harness_core/intents.py`); `#` starts a comment.

Linked worktrees, submodules, ignored files and files outside a repository are never affected, nor is
the root `.agent-harness/`, where plans, handoffs and task files are written by design, nor a
repository with no commit, which cannot have a worktree yet. The target is judged by its real path, so a link into a primary checkout is an edit to that checkout.
Shell-mediated writes are not covered.

**Headless.** A `claude -p` run (`CLAUDE_CODE_ENTRYPOINT=sdk-cli`), which is what a benchmark
replay is, is logged and not guarded: where a later edit would be denied the row says `would-deny`
and the edit goes through with a warning. `HARNESS_WORKTREE_GUARD_HEADLESS=enforce` turns the
denial back on for a test that wants it.

Silent, and never failing the edit, when git, the instructions or anything here cannot be read.

Test: echo '{"tool_name":"Edit","session_id":"s","cwd":"'"$PWD"'","tool_input":{"file_path":"'"$PWD"'/README.md"}}' | python3 worktree-guard.py
"""
import importlib.util
import json
import os
import re
import shlex
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
INTENTS = HERE.parents[1] / "lib" / "harness_core" / "intents.py"
POINT = "worktree-guard"
HEADING = "## Worktree guard"
OPT_OUT = "off"
ARTEFACTS = ".agent-harness/"
# Ends the checkout's name in the intent ledger's hit counter, so the guard counts in a file of its
# own: `intent release` deletes the checkout's.
COUNTER = "#" + POINT
HEADLESS_ENTRY = "sdk-cli"
HEADLESS_VARIABLE = "HARNESS_WORKTREE_GUARD_HEADLESS"


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, str(path))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def headless(env):
    """Whether a denial is held back: a `claude -p` run nobody opted in."""
    return (env.get("CLAUDE_CODE_ENTRYPOINT") == HEADLESS_ENTRY
            and env.get(HEADLESS_VARIABLE) != "enforce")


def target(event):
    """The real path the edit writes, or None."""
    inputs = event.get("tool_input") or {}
    path = inputs.get("file_path") or inputs.get("notebook_path") or inputs.get("path")
    if not isinstance(path, str) or not path:
        return None
    return (Path(event.get("cwd") or os.getcwd()) / path).resolve()


def primary_checkout(path, intents):
    """The root of the primary checkout holding `path`, or None anywhere else."""
    where = intents._existing(path)
    out = intents._git(where, "rev-parse", "--show-toplevel", "--git-dir", "--git-common-dir",
                       "--show-superproject-working-tree")
    lines = (out or "").splitlines()
    if len(lines) != 3:  # no work tree here, or a fourth line naming a submodule's parent
        return None
    root, own, common = ((where / line).resolve() for line in lines)
    return root if own == common else None


def declaration(root, gate):
    """`(instructions file name, declared lines)`. Raises OSError when the file cannot be read,
    since what it declares is then unknown."""
    path = gate.gate_file(root)
    if path is None:
        return gate.GATE_FILES[0], []
    with open(str(path), encoding="utf-8", errors="replace") as stream:
        return path.name, gate.block_lines(stream.read(), HEADING)


def create_flags(root, intents):
    """The `worktree create` flags that work here: its defaults fetch `origin` and branch from
    `origin/main`, so without either the worktree starts from HEAD."""
    usable = (intents._git(root, "remote", "get-url", "origin") is not None
              and intents._git(root, "rev-parse", "--verify", "--quiet",
                               "refs/remotes/origin/main^{commit}") is not None)
    return "" if usable else " --no-fetch --base HEAD"


def judge(event, intents, gate, env=None):
    """The PreToolUse output for one edit, or None when the guard has nothing to say."""
    if event.get("tool_name") not in intents.EDIT_TOOLS:
        return None
    path = target(event)
    root = primary_checkout(path, intents) if path is not None else None
    rel = intents.relative(path, root) if root is not None else None
    if rel is None or intents.matches(ARTEFACTS, rel):
        return None
    name, lines = declaration(root, gate)
    if OPT_OUT in lines or any(intents.matches(re.sub(r"^\.?/+", "", line), rel) for line in lines):
        return None
    # `git worktree add` needs a commit, so without one there is no way to comply.
    if intents._run_git(root, "rev-parse", "--verify", "--quiet", "HEAD")[0] != 0:
        return None
    # 0 is ignored and 1 is not; anything else is git failing, which must not block an edit.
    if intents._run_git(root, "check-ignore", "-q", "--", str(path))[0] != 1:
        return None
    session = str(event.get("session_id") or "")
    count = intents.hit(session, str(root) + COUNTER, POINT, env) if session else 1
    answer = intents.answer_for(count, "deny")
    held = headless(os.environ if env is None else env)
    if answer == "deny" and held:
        answer = "would-deny"
    intents.log(POINT, answer, str(event.get("tool_name")) + " " + rel, session,
                os.environ.get("HARNESS_RUNTIME", ""), {"path": rel, "checkout": str(root)})
    what = "`" + rel + "` is in the primary checkout of " + str(root) + ", not a worktree"
    how = ("`citizen worktree create <task> " + shlex.quote(str(root))
           + create_flags(root, intents) + "`")
    opt_out = (" The repository's owner can opt it out with a fenced block under `" + HEADING
               + "` in its " + name + ": the line `" + OPT_OUT + "`, or the paths that stay "
               "editable here.")
    if answer == "deny":
        return {"hookSpecificOutput": {
            "hookEventName": "PreToolUse", "permissionDecision": "deny",
            "permissionDecisionReason": "worktree-guard: " + what + ", and this session was "
            "already warned about it. Do not write it here: run " + how + " and make the edit in "
            "the worktree it prints." + opt_out}}
    if answer == "would-deny":
        return {"hookSpecificOutput": {
            "hookEventName": "PreToolUse",
            "additionalContext": "worktree-guard warning: " + what + ". This headless run was "
            "already warned about it; the edit was let through."}}
    later = ("Later edits in this checkout are logged, not denied, in this headless run." if held
             else "This session's next edit in this checkout is denied.")
    return {"systemMessage": "worktree-guard: " + what + "." + opt_out,
            "hookSpecificOutput": {
                "hookEventName": "PreToolUse",
                "additionalContext": "worktree-guard warning: " + what + ". " + later + " Run "
                + how + " and work in the worktree it prints." + opt_out}}


def main():
    try:
        event = json.loads(sys.stdin.read() or "{}")
        if not isinstance(event, dict):
            return
        result = judge(event, load("harness_intents", INTENTS),
                       load("harness_stop_gate", HERE / "stop-gate.py"))
    except Exception:
        return
    if result:
        print(json.dumps(result))


if __name__ == "__main__":
    main()
