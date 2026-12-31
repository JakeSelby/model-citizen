# Draft, apply and recovery follow-ups for v0.17.0

> **Verdict.** Nine deferred review findings on Studio drafts, apply, rollback, discard and recovery are fixed in nine small pull requests, one v0.17.0 issue each. They form three stacks that share no file with each other: drafts and worktrees, the apply journal, and the draft-test claim.
> **Effort** 9 PRs, about three serial build days · **Risk** med: four fixes change what an apply, rebase or discard does on an edge · **Blast radius** `citizen draft *`, `citizen worktree remove`, the Studio Changes and apply panels

## At a glance
- **Outcome** — S1-002, S1-020, S1-033, S1-034, S1-036, S1-112, items 32 and 33 and the listing cost are each fixed with tests, or closed on a recorded decision; nothing merges without the owner's go.
- **Approach** — additive record fields with schema versions unchanged, explicit refusals in place of silent success, one repository lock for draft creation, and a removal that deletes only what its check saw.
- **Touches** — `drafts.py`, `apply.py`, `rollback.py`, one function in `first_run.py`, the draft and worktree commands in `bin/harness`, their tests, `docs/studio.md`, three frontend model files; in shared `server.py` only the draft create, apply recover and draft-test start routes.
- **New deps** — None
- **Not in scope** — S1-108 (`changes.py`), S1-118 (`settings.py`), the run, spend, compare, periods, baseline and home modules, test-support modules, a Studio button for the new recover choice.
- **Exit test** — each PR's own test files pass, one file at a time, while #1359 is open; the full Gate passes before every push once it has merged.
- **Open question** — decision 5: who makes the four-line edit in `runs.py` that S1-020 depends on.

## System design
```text
Stack 1  drafts.py + bin/harness worktree code
  *listing ─▶ *rebase --continue/--abort ─▶ *exact removal ─▶ *create lock
Stack 2  apply.py + rollback.py (the apply journal)
  *root rewrite ─▶ *applied_mode ─▶ *recover bound to id ─▶ *unrecorded
Stack 3  server.py draft-test start
  *bind the claim to a persisted run ◀┄┄ run_id on the error (runs.py)
server.py (shared): create routes ◀─ stack 1 · recover route ◀─ stack 2
```

`*` = changed. Each stack is a chain of pull requests rebased in order; the three stacks merge independently.

## Steps
### Phase 1: drafts and worktrees
1. **[Listing without a git process per worktree](#step-1--listing)** — scan draft state under the git common directory; `drafts.py`.
   *Exit:* `tests/test_drafts_listing_scale.py` shows the git process count does not grow with non-draft worktrees; the vanishing-worktree tests pass.
2. **[Rebase continue and abort (S1-033)](#step-2--rebase)** — `pending_rebase` in draft state; `citizen draft rebase NAME --continue | --abort`.
   *Exit:* `tests/test_drafts.py`: a conflicted rebase, resolved and continued, can checkpoint, rebase and discard again.
3. **[Removal that deletes only what the check saw (item 32)](#step-3--exact-removal)** — one routine for `draft discard` and `worktree remove` in `bin/harness`.
   *Exit:* an ignored file planted between the check and the removal survives and is named in the result (`tests/test_worktree.py`, `tests/test_drafts.py`).
4. **[Draft creation off the mutation worker (S1-002)](#step-4--create-lock)** — a repository create lock in `drafts.create` and `first_run.clear_partial`; the two create routes in `server.py`.
   *Exit:* a settings save completes while a create is held open, and cleanup cannot remove a draft mid-create (route test, `tests/test_studio_first_run.py`).
### Phase 2: the apply journal
5. **[Registered checkout root (S1-036)](#step-5--registered-root)** — `_config_changes` in `apply.py`, shared by review and apply.
   *Exit:* `tests/test_studio_draft_apply.py`: review and apply both pass for a new personal rule when live registers the checkout root, and both refuse by name when that folder holds files.
6. **[`applied_mode` on journal file rows (S1-112)](#step-6--applied-mode)** — `apply.py`, `rollback.py`.
   *Exit:* rollback and recovery report a conflict after a chmod; a row without the field restores as it does today.
7. **[Recovery bound to the confirmed apply (item 33)](#step-7--bound-recovery)** — `apply.recover`, `citizen draft recover`, the recover route.
   *Exit:* a recover carrying a stale apply id is refused `recovery-changed` and changes nothing (apply and route tests).
8. **[Unrecorded outcomes (S1-034)](#step-8--unrecorded)** — status `unrecorded` and `citizen draft recover --complete`.
   *Exit:* a failed terminal write returns `unrecorded` with exit 1 for apply and rollback; `--complete` writes the `completed` row.
### Phase 3: the draft-test claim
9. **[Claim kept when the run was persisted (S1-020)](#step-9--claim)** — `_draft_test_start` in `server.py`.
   *Exit:* `tests/test_studio_draft_registration.py`: a start that fails after persisting binds the registration to its run; a refused start still releases.

## Decisions for the reviewer
> **1. S1-033: adopt a resolved rebase through `citizen draft rebase NAME --continue` (with `--abort` beside it), or offer abort only?**
> *Recommend* adopt — without it a draft that conflicts with the installed revision can never be brought current, only discarded and redone by hand.
> *Alternative* abort only — no state change and one line of copy, and the ceiling above stays.

> **2. S1-034: which status and reconcile command replace "applied" when the terminal journal row cannot be written?**
> *Recommend* status `unrecorded`, exit 1, and `citizen draft recover --complete`, which re-checks every applied value, re-runs sync and the checks, then writes `completed` — history then tells the truth.
> *Alternative* status `unrecorded` and the existing `recover --abandon` — no new flag, but a finished apply reads as abandoned in history.

> **3. S1-036: rewrite an already-registered `<checkout>/personal-primitives` to the destination when the draft leaves `primitive_roots` unchanged?**
> *Recommend* yes, when the apply writes personal-root files, refused by name (`root-in-checkout`) when the checkout folder holds files — review and apply agree and no existing rule is orphaned.
> *Alternative* the named refusal only — still agrees, and the user moves the root by hand before every such apply.

> **4. S1-002: move draft creation off the shared mutation worker?**
> *Recommend* yes, under one repository-wide create lock held by every create and by partial-draft cleanup — a wedged git stops holding every save and run start for up to 120 s, and terminal creates become safe against cleanup, which they are not today.
> *Alternative* decline — creation stays serialized with unrelated Studio writes and the terminal race stays open.

> **5. S1-020: the route can only keep the claim if `RunSupervisor.start` marks an error raised after the run was persisted. Who edits `runs.py`?**
> *Recommend* the spend session, from a four-line spec in the shared notes; my route reads the marker and behaves as today until it exists — no two sessions in one file.
> *Alternative* I make the additive edit in my pull request — one PR closes the finding, at the cost of crossing the file split.

> **6. Listing: may a broken checkout that holds no draft stop failing the draft listing?**
> *Recommend* yes — the new scan finds draft state without asking any checkout, so no draft can hide behind a broken one, and a broken draft still fails loudly.
> *Alternative* keep the contract — every worktree still costs a git process, so the listing stays near today's cost.

> **7. S1-112 and the other record additions: approve `applied_mode` on journal file rows, `pending_rebase` in draft state and `apply_id` on the recover request as additive fields?**
> *Recommend* yes, schema versions unchanged — readers ignore unknown keys today and each new check is skipped when its field is absent, so old records read as they do now.
> *Alternative* bump the versions — an older build then refuses every new record outright.

## Risks
- **#1359 changes these files before it merges** — every stack is rebased onto `main` after the merge and each PR's test files are re-run before it opens.
- **Exact removal fails half way** — tracked files go first through git's own up-to-date check, which refuses before anything is deleted; later steps remove only listed paths.
- **The `run_id` marker never lands** — step 9 ships safe without it and its issue stays open naming the dependency, or decision 5's alternative is taken.

---

# Addendum

## Working rules for the build

- Check `gh pr view 1359 --json state` first. While it is open: base every worktree on `origin/fix/studio-chrome` (`python3 bin/citizen worktree create <name> --base origin/fix/studio-chrome`), open no pull request, and run only the test files a change touches, one file at a time (`python3 -m unittest tests/<file>.py`), never the Gate block and never a browser or end-to-end suite. After it merges: rebase each stack onto `main` in order, run the Gate through `python3 bin/citizen gate` in the background, read its exit code from the log, and push only on zero.
- Build serially, one builder at a time. The release session needs a quiet machine.
- One delivery issue per pull request, filed with `python3 scripts/bmad_issue_sync.py new --kind <kind> --milestone 16 --body-file <file> --title <title>`; if the reservation fails on list lag, follow with `reserve --issue N`. Each issue carries one `type::*` label and the `v0.17.0` milestone, and is linked under epic #956 while that is open. Stacked pull requests each append to `_bmad-output/issue-map.json`; on a textual conflict re-apply the entry to the base's map in the tool's own JSON format and regenerate `sprint-status.yaml`.
- Every pull request body carries `Closes #N`, a `Landing copy:` line (none of these adds a capability line; say "fix within an existing capability"), a changelog Unreleased entry, and no em dash, personal name, home path or private project name.
- The checkout the explorers read was the landing worktree at a commit slightly behind `origin/fix/studio-chrome`; re-locate every line number below before editing.
- Merge nothing. Report each pull request as ready and wait for the owner's go.

## Issues to file, in pull request order

- **Draft listing runs one git process per registered worktree** — `type::task`, step 1.
- **A resolved rebase conflict leaves a draft unusable through the draft service** — `type::bug`, S1-033, step 2.
- **Discard and worktree remove can delete ignored files that appear after the check** — `type::bug`, item 32, step 3.
- **Draft creation holds the Studio's shared mutation worker** — `type::bug`, S1-002, step 4.
- **Review and apply refuse a new personal rule when the checkout's personal root is already registered** — `type::bug`, S1-036, step 5.
- **Rollback and recovery restore over a changed file mode** — `type::bug`, S1-112, step 6.
- **Recovery can undo a different interrupted apply than the one confirmed** — `type::bug`, item 33, step 7.
- **Apply and rollback report success when the outcome was not journalled** — `type::bug`, S1-034, step 8.
- **A draft test start that fails after its run is queued releases the registration** — `type::bug`, S1-020, step 9.

Order inside a stack is the step order. Stacks 1, 2 and 3 can open in any order relative to each other. A finding the owner declines is closed on its issue with the decision quoted.

## Stored records and messages that change

- **Draft state (`state.json`, schema 1)** — new optional `pending_rebase: {"onto": <sha>, "from": <sha>}`. Absent means no rebase is pending. `_read_state` checks only the version, so an older build reads a record that carries the key, and a record written before the change reads as it does now.
- **Apply journal, intent rows (`applies.jsonl`, schema 1)** — each `files` entry gains `applied_mode` (the permission bits written). Rollback intents gain the same. A row without it skips the mode check. With decision 3, an intent may carry one more `config` entry, for `primitive_roots`, in the existing entry shape.
- **Apply journal, phases** — none added. `recover --complete` writes the existing `completed` row late.
- **Result payloads** — apply and rollback results gain the status value `unrecorded`; the `APPLY_RESULT` route schema and the CLI `--json` output carry it. New refusal codes: `recovery-changed`, `not-fully-applied`, `root-in-checkout`.
- **Recover request** — the Studio recover route body gains `apply_id` and `revision`; `citizen draft recover` gains `--apply-id`, `--revision` and `--complete`.
- **Draft-test registrations** — no shape change; a `.run` binding is now also written when a start fails after its run was persisted.
- **Messages** — the rebase conflict text names `--continue` and `--abort`; discard and worktree remove name any file they kept; an `unrecorded` result names `citizen draft recover --complete`; a create that waits out the lock says another draft is being created; with decision 6 a broken checkout that holds no draft no longer fails `citizen draft list`.
- **Docs** — `docs/studio.md`: the `citizen draft rebase` and `discard` lines and the "Roll back and recover" section.

## Step 1 — listing

Today `_draft_worktrees` (`drafts.py`) lists worktrees once, then runs `git rev-parse --git-dir` in every registered worktree, eight at a time, only to find the admin directory that may hold `agent-harness-draft/state.json`. `describe` then runs about five more processes per draft.

- Resolve the common directory once (`git rev-parse --git-common-dir`, made absolute against the repository).
- Candidates are `<common>/agent-harness-draft/state.json` (the main checkout) and `<common>/worktrees/<id>/agent-harness-draft/state.json` for each entry of one `os.scandir(<common>/worktrees)`. Both are inside the git common directory, which the isolation guard in `tests/isolation.py` allows; nothing under another worktree is opened or stat'ed.
- For a candidate only, read `<common>/worktrees/<id>/gitdir` (documented in gitrepository-layout) to get the worktree path, and keep it only if the single `git worktree list --porcelain` call names it and does not mark it prunable. Yield in that listing's order.
- Pass the admin directory found by the scan into `describe` and `_rebase_in_progress` so they stop re-resolving it, and compute the installed revision once per listing. `describe` still asks git for the draft's `HEAD`, so a draft whose checkout git refuses raises `git-failed`, and a draft that vanished mid-scan is still skipped by `_vanished`.
- Remove `_state_paths`, `SCAN_WORKERS` and the thread pool.
- Tests: rewrite `tests/test_drafts_listing_scale.py`: same drafts in listing order; the number of git processes for a listing is the same with 4 and with 40 non-draft worktrees (count calls through a patch on `drafts._git`, not a timing budget); a draft with a `.git` that points at a missing directory raises `git-failed`; with decision 6, a non-draft worktree with such a `.git` does not fail the listing; the scan opens no file outside the common directory (record `open` audit events). Keep `tests/test_studio_drafts_vanishing_worktree.py` passing unchanged where it can.
- If decision 6 is "keep the contract", the per-worktree process cannot go; close the issue with that ruling and keep only the `describe` savings.

## Step 2 — rebase

`rebase` leaves a conflicted rebase in progress. After the user runs `git rebase --continue`, `HEAD` no longer equals `state["revision"]` and `checkpoint`, `rebase` and `discard` all refuse `stale-revision`.

- `rebase(repo, name, action=None)` with `action` in `None`, `"continue"`, `"abort"`; CLI flags `--continue` and `--abort`, mutually exclusive.
- Start: write `pending_rebase = {"onto": installed, "from": state["revision"]}` before `git rebase`. Clean finish: update `base_ref`, `base_revision`, `revision`, drop the key, snapshot, as today. Conflict: keep the key and raise `rebase-conflict` with git's detail passed through `_public_detail` plus "resolve the conflicts in the draft checkout, then run `citizen draft rebase NAME --continue`, or `--abort` to return to the saved revision".
- `--continue`, rebase still in progress: refuse while `git diff --name-only --diff-filter=U` lists a path; otherwise run `git -c core.editor=true rebase --continue`; a further conflict raises the same error.
- `--continue`, no rebase in progress (finished by the service or by hand): adopt only when a `pending_rebase` record exists, `HEAD` is on `state["branch"]`, the tree is clean, `onto` is an ancestor of `HEAD` (`merge-base --is-ancestor`), and `rev-list --count onto..HEAD` is no larger than `rev-list --count base_revision..from`. Then set `base_ref`, `base_revision = onto`, `revision = HEAD`, drop the key and snapshot. Anything else stays `stale-revision`.
- `--abort`: `git rebase --abort` when one is in progress; otherwise, with a clean tree and the recorded revision still present, return the branch to the recorded revision. This also gives a service path out for a draft that moved before this change and has no record. Drop the key.
- While `pending_rebase` is set, `checkpoint`, a fresh `rebase` and `discard` refuse `rebase-conflict` with the same guidance, and `describe` reports `rebase_conflicted: true`, `can_rebase: false`. No field is added to `describe`, so the route schema in `server.py` is untouched.
- Tests in `tests/test_drafts.py`: conflict then `--continue` after staging; conflict, hand-run continue, then `--continue` adopts; `--abort` in both states; adoption refused on a foreign branch, a dirty tree, or a `HEAD` that does not contain `onto`; a state file without the key behaves as before.

## Step 3 — exact removal

`managed_worktree_removal_preflight` (`bin/harness`) runs `git status --porcelain --ignored --untracked-files=all`; then `git worktree remove` deletes every ignored file present at that later moment, seen or not.

One routine, used by `_draft_remove_worktree` / `remove_managed_worktree_exact` and by `cmd_worktree remove`:

1. Preflight as today, also refusing a worktree `git worktree list --porcelain` marks locked. Keep the list of ignored entries it classed as regenerable: that list is "what the check saw".
2. Branch checks, detach and ref deletion as today for discard; `--merged` proof as today for `worktree remove`.
3. Write the empty tree (`git mktree` with empty input) and run `git read-tree -m -u HEAD <empty-tree>` in the worktree. Git removes each tracked file only if it still matches the index and refuses the whole operation otherwise, before deleting anything. A refusal is reported like today's failed removal.
4. Delete exactly the regenerable entries from the list, without following links.
5. Remove directories bottom-up with `os.rmdir` only. Remove the `.git` file and the root when the root holds nothing else, then `git worktree prune`.
6. Anything left is a file that appeared after the check. Leave it in place, still unregister the worktree (remove `.git`, prune), and return its paths: the result gains `kept`, and the message names the folder. Exit status stays 0, because the draft or worktree is gone and nothing was lost.

Tests: a seam between the check and the removal plants an ignored file, an untracked file, and a file inside a regenerable directory: the first two survive and are named, the third goes with its directory; a tracked file edited after the check refuses the removal with nothing deleted; a locked worktree is refused. Run `tests/test_worktree.py`, `tests/test_drafts.py`, `tests/test_draft_refusal_reason.py` and `tests/test_grade_bash_discard_routes.py`.

## Step 4 — create lock

`_changes_create` and `_first_run_start` (`server.py`) run `_run_draft_create`, a subprocess with a 120 s timeout, on the single mutation thread, where it holds every queued save, preview and run start. Apply, rollback and recover are not on that thread. `drafts.create` takes no lock, so a terminal `citizen draft create` is not serialized against `first_run.clear_partial` at all.

- `drafts.create_lock(repo, timeout)`: an exclusive `flock` on `<common>/agent-harness-draft-create.lock`, polled like `_held`, raising `busy` ("another draft is being created in this repository") after the wait (60 s).
- `drafts.create` holds it from base resolution to the state write or cleanup. `first_run.clear_partial` holds it too, with a short wait, and reports busy through its existing return value. `first_run.py` is in no session's list; this plan claims that one function.
- `server.py`, draft create routes only: call the create closures on the request thread instead of through `handler.server.mutations.call`. In `_create_rule_draft`, move the create step the same way and leave its save step on the worker; if the two cannot be separated cleanly, leave that route and say so in the pull request.
- Tests: with `_run_draft_create` held open on an event, a settings save through the mutation executor completes; `clear_partial` leaves a locked, half-built draft alone while the lock is held; two creates of one name yield one draft and one refusal.

## Step 5 — registered root

`_config_changes` (`apply.py`) rewrites the draft's own root to the destination only for keys the draft changed from its base. When base, draft and live all hold `<checkout>/personal-primitives`, no `primitive_roots` row is produced, the files land in the destination, and `config set rules.X` fails in the simulation and in the real apply alike.

- Give `_config_changes` the fact that the plan writes personal-root files. When it does, the draft registers its own root (`_registered_root`), no `primitive_roots` row was produced, and live lacks the destination: add a `set` row whose value is live's list passed through `_root_target`.
- Refuse `root-in-checkout` instead when `<checkout>/personal-primitives` exists and holds any entry: "move its files to the destination and register that folder, then review again".
- The same function feeds `_simulate`, the intent row and rollback, so review, apply and rollback agree without further change.
- Tests in `tests/test_studio_draft_apply.py`: the passing case end to end, including a rollback that restores the prior list; the refusal; a draft that writes no personal-root file leaves `primitive_roots` alone.

## Step 6 — applied mode

- Write `applied_mode` beside `applied_sha256` in apply intents (`apply.py`) and rollback intents (`rollback.py`).
- In recovery (`apply._recover`), the rollback plan and `_abandoned_holds`: when the live digest equals `applied_sha256`, the row has `applied_mode`, and the live mode differs, report the existing conflict outcome with "its permissions changed since the apply".
- Tests in the apply and rollback guard files: chmod after apply conflicts in rollback and in recovery; a row with the field removed restores.

## Step 7 — bound recovery

The CLI names an apply id and revision in its confirmation, then `apply.recover` re-reads the last open intent under the locks and checks only the draft name. `apply.apply` recovers the last open intent in place the same way.

- `apply.recover(..., expected_apply_id=None, expected_revision=None)` and the matching argument on `apply.apply`: after the locks, a different open intent returns `refused` / `recovery-changed`, naming the intent now open, and changes nothing.
- `citizen draft recover` and `citizen draft apply` pass the intent their preflight displayed. `--apply-id` and `--revision` let the Studio child pass what the person saw.
- Recover route in `server.py`: the body requires `apply_id` and `revision`, forwarded as those flags. The status payload's `interrupted` object must carry both; add them if absent. `studio/src/configure/applyModel.ts` and `DraftApply.tsx` send them back.
- Tests: apply and route test files; a second interrupted intent appended between confirmation and action is refused.

## Step 8 — unrecorded

`_execute` in `apply.py` and its twin in `rollback.py` return `applied` / `rolled-back` with a note when the terminal row cannot be written; the intent stays open and later reads as interrupted.

- Return status `unrecorded`, error code `journal-unavailable`, exit 1, message naming `citizen draft recover --complete`.
- `recover(complete=True)`, bound by step 7's ids: verify every config entry's live value equals its `applied` value (or is absent for an unset) and every file matches `applied_sha256` and `applied_mode` (or is absent for a delete); re-run sync and the doctor checks; write `completed`; return `applied`, or `rolled-back` for a rollback intent. Otherwise `refused` / `not-fully-applied`, pointing at restore and abandon.
- Studio: `APPLY_RESULT` and the frontend models (`applyModel.ts`, `rollbackModel.ts`) accept `unrecorded` and show its message; the recover route keeps its two actions. Check whether a built frontend bundle is committed; if so rebuild it in this pull request.
- Tests: update `test_an_unrecordable_outcome_is_reported_not_raised`; add the rollback twin; `--complete` holding, diverged, and for a rollback intent.

## Step 9 — claim

`_draft_test_start` claims the registration, calls `admission.start_confirmed`, and releases on any exception. `RunSupervisor.start` (`runs.py`) can raise after it has persisted the queued run, so a released claim can be reused while the first run still exists.

- In the `except BaseException` branch, walk the exception and its `__cause__` chain for a string `run_id`. If one is found: bind the registration to it instead of releasing (a failed bind leaves it claimed), record the draft test with the deviation "the start reported an error after the run was queued", and answer as the existing "record failed" path does, naming the run. If none is found: release as today.
- Spec for the owner of `runs.py`, left in the shared notes folder: any exception leaving `RunSupervisor.start` after `persisted = True` carries a `run_id` attribute. `replay.start_confirmed` already chains with `from exc`, so it needs no change.
- Tests in `tests/test_studio_draft_registration.py`: a fake admission raising `ReplayError` chained from an error with `run_id` leaves the registration bound; a plain refusal and a declined person still release.

## Evidence

- PR #1359 was open and mergeable when this was written; the Studio modules exist only on its branch.
- The state reader checks only `schema_version` (`drafts._read_state`); journal readers skip non-JSON lines, require only a string `apply_id` and ignore unknown keys and phases (`apply.unfinished_applies`, `rollback._rows`).
- Apply, rollback, recover and review do not use the mutation executor; create, first-run start and rule try-without do.
- No test today covers an already-registered checkout root, an unrecordable rollback outcome, or a start that fails after persisting.
