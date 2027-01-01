# Paid-run and spend-accounting follow-ups for v0.17.0

> **Verdict.** Five fixes to the Studio's paid runs, each under its own v0.17.0 issue and pull request: bind a launch to what was previewed, charge the cap when a run leaves no spend result, hold the slot while an orphaned command lives, pin price tables in compare, and label Studio spend in the usage report. Each is a validator-backed record change with tests; nothing merges without the owner's go.
> **Effort** 5 PRs, 1 decision record · **Risk** med, run records are strictly validated in three places · **Blast radius** run history, the usage ledger, compare, `citizen usage`

## At a glance

- **Outcome** — S1-005, S1-016, S1-018, S1-021 and item 31 are each fixed in a merge-ready PR; S1-152 is closed with the owner's ruling.
- **Approach** — Small additive fields on the confirmation, the run record, the ledger row and the replay row, each refused or labelled where it is missing.
- **Touches** — `native_acceptance.py`, `run_worker.py`, `runs.py`, `run_store.py`, `compare.py`, `spend_guard.py`, `scripts/cost_bench.py`, the usage report in `bin/harness`, the ledger row schema, `docs/usage.md`; in shared `server.py` one name added to the run-record field list.
- **New deps** — None.
- **Not in scope** — S1-152 (stays as it is, the owner's stated default, recorded in a decision issue); S1-020 (the drafts session's, though its fix lands in `runs.py`); the replay preview; any Studio frontend redesign.
- **Exit test** — Each PR's touched test files pass alone before #1359 merges, the full Gate passes after, and a completed review is on each PR.
- **Open question** — Decision 2: which cap a run with no spend result is charged at.

## System design

```text
preview ── source tree + config digest ──▶ *confirmation ──▶ start
                                                               │ refuses a moved target
                                                               ▼
worker ── readable result, else *cap charge ──▶ run record ──▶ ledger row
  └─ *capacity_group holds the slot while the group lives        │ *spend_basis
                                                                 ▼
                                                           *usage report
cost_bench ── *price hash on every replay row ──▶ *compare (refuses unstamped)
```

`*` marks what is new or changed; every other box keeps its shape.

## Steps

1. **[File six v0.17.0 issues and leave a note for the sibling sessions](#step-1--issues)** — `scripts/bmad_issue_sync.py new`, in the first worktree.
   *Exit:* six issue numbers, each with one `type::*` label, the `v0.17.0` milestone and an issue-map entry.
2. **[Pin price tables](#step-2--price-tables-s1-021)** — `scripts/cost_bench.py`, `compare.py`.
   *Exit:* `tests/test_studio_compare.py` passes with a new case that refuses an unstamped side.
3. **[Charge the cap when no spend result is readable](#step-3--cap-charge-s1-018)** — `run_worker.py`, `runs.py`, `run_store.py`, `spend_guard.py`.
   *Exit:* `tests/test_studio_spend_guard.py` and `tests/test_studio_run_worker_spend_interrupted.py` pass with new timeout, cancel, failed-exit and recovery cases.
4. **[Keep the slot while the command group lives](#step-4--capacity-reservation-s1-016)** — same modules, built on step 3's branch.
   *Exit:* `tests/test_studio_runs.py` passes with a case where identity lookup fails, the group survives and a second run stays queued.
5. **[Bind the launch to the preview](#step-5--preview-binding-s1-005)** — `native_acceptance.py`, `runs.py`.
   *Exit:* `tests/test_studio_native_acceptance.py` passes with a case that moves the branch between preview and start and is refused.
6. **[Label Studio spend in the usage report](#step-6--usage-report-item-31)** — `bin/harness`, `docs/usage.md`.
   *Exit:* `tests/test_usage_session_basis.py` and `tests/test_usage_studio_runs.py` pass and the table prints a Studio line.
7. **[Open the pull requests once #1359 has merged](#step-7--pull-requests)** — rebase on `main`, full Gate, review.
   *Exit:* five PRs green with a completed review, reported as merge-ready; none merged.

## Decisions for the reviewer

> **1. S1-005: bind the launch to what the preview resolved, or refuse a paid launch with no pinned commit?**
> *Recommend* bind on the server — the confirmation stores the previewed source tree and config digest, and start refuses with "preview again" when its own build differs; the panel and its default flow do not change.
> *Alternative* refuse unpinned launches — the smallest change, but the panel's default flow breaks.

> **2. S1-018: charge at the whole-run spend cap, and mark the charge as assumed?**
> *Recommend* yes to both — any paid run whose command started and that ends with no readable result is charged `spend_cap_usd`, marked `spend_basis: cap`; it is the only bound that holds for a multi-trial run and matches how replay already settles unknown spend.
> *Alternative* the per-trial budget `max_budget_usd` — a smaller figure, but not an upper bound for the run.

> **3. S1-021: after stamping every replay row, refuse a compare whose side has no price stamp?**
> *Recommend* refuse, with its own reason — unrecorded price parity is unproven; only runs made on v0.16.x are affected and a rerun clears it.
> *Alternative* a note with `comparable` still true — old runs stay usable, at the cost of presenting an unverified comparison.

> **4. Item 31: does a Studio run's recorded spend stay inside `usd`?**
> *Recommend* stay, labelled — it is the runner's own priced figure for usage recorded nowhere else; add a table line and fix the docs that say every dollar is priced from tokens. Cap charges from decision 2 are shown beside `usd`, never inside it.
> *Alternative* move it out — one basis per figure, but the total omits real usage and a published figure, three tests and telemetry change.

> **5. S1-016: a new capacity-only field, or `command_pid` allowed without its identity?**
> *Recommend* a new `capacity_group` field, watched and never signalled — a pid with no verified identity is still never treated as ours.
> *Alternative* relax the pairing rule — no new field, but it weakens the validator that guards signalling.

## Risks

- **#1359 changes under these branches** — rebase each on `main` after it merges and rerun the touched tests before opening anything.
- **A cap charge overstates a run killed in its first moments** — the charge is marked assumed and shown apart; the rule narrows by one condition if the owner wants.
- **A reused process-group id holds a slot** — the same exposure orphans with a known pid have today; noted in the issue, not widened.

---

# Addendum

## Working rules for the build

- PR #1359 (`fix/studio-chrome`) is open at planning time. While it is open: base each worktree on `origin/fix/studio-chrome`, open no pull request, and run only the test files named in each step, one at a time. No full Gate, no browser suites.
- After it merges: rebase onto `main`, run the Gate through `python3 bin/citizen gate` so the push has its gate record, then push and open the PR.
- Worktrees come from `python3 bin/citizen worktree create`, one per issue. Steps 3, 4 and 5 all edit `runs.py`, so they are built in that order, each branch cut from the one before; after each squash merge the next is rebased on `main`.
- Steps 2 and 6 share no file with 3 to 5 and can be built beside them, two builders at most at once.
- Every PR body carries `Closes #N`, a `Landing copy:` line (these are fixes with no new capability, so the line says none is needed and why), and no em dash. Issue text likewise.
- Each issue gets its story file and the regenerated sprint status, per `docs/bmad-governance.md`. `new` tends to fail its reservation on list lag; follow it with `reserve --issue N`.
- Files other sessions own and this work does not edit: `drafts.py`, `apply.py`, `rollback.py`, `draft_registration.py`, `periods.py`, `baseline.py`, `home.py`, and the test-support modules.
- Files outside the named list that this work does edit, because the spend path runs through them: `lib/harness_core/studio/spend_guard.py` (the ledger row) and the `studio_run` row schema in `policy/hooks/usage-log.py`. Neither is on another session's list; the note in step 1 tells the siblings.

## Step 1 — issues

All on milestone number 16 (`v0.17.0`). Parent: the release session's follow-up epic if it has filed one, else none.

- **Bug** — Compare treats unrecorded price tables as matching (S1-021).
- **Bug** — A paid run that ends with no readable spend result records no spend (S1-018).
- **Bug** — An orphaned run loses its capacity reservation while its command group is alive (S1-016).
- **Bug** — A paid native acceptance launch can run a different commit than the one previewed (S1-005).
- **Bug** — The usage report labels a total that mixes Studio run spend as list-price equivalent (item 31).
- **Decision** — Effort and surface-drift stops stay marked as cap stops in the spend sidecar (S1-152). Closed with the owner's ruling once confirmed; no PR.

Note for the shared notes folder: the files this session edits, the two unlisted ones above, the one-name `server.py` change, and that S1-020's fix (a distinct "run persisted" error from `RunSupervisor.start`) lands in `runs.py`, so the drafts session should ask this session for it or sequence after step 5.

## Step 2 — price tables (S1-021)

- `scripts/cost_bench.py`: the stamp is built near line 3730 and `prices_sha256` is added only inside `if pair:` (3743 to 3750). Move the stamp entry out of the pair branch so every `replay` row carries the SHA-256 of `policy/prices.json`; leave the pair-only launch-spec parity entry (`opts["prices_sha256"]`, read near line 406) as it is.
- Check what `summarise` (near 2769 to 2778) now does for a non-pair run: it reads row hashes and sets `price_table_changed`. If a non-pair summary changes its output, cover it with a test and say so in the PR.
- `lib/harness_core/studio/compare.py`: `_stamps` (177 to 183) yields `[None]` for a missing field and `refusals` (240 to 243) compares lists, so two unstamped sides match. Under decision 3's recommendation add a refusal per side, worded like the others: "the base run did not record its price table". Under the alternative, emit it from `notes` instead.
- Tests: `tests/test_studio_compare.py` `Runs.add(..., stamp=None)` and `two_runs` (70 to 118) build unstamped rows; give the helper a default stamp and keep one explicit unstamped case. Regenerate `studio/tests/fixtures/compare.json` through the test file's `--write` path. The refusal lists pinned near lines 223, 243, 256, 275, 306, 317 and 422 need rereading.
- Add a `cost_bench` test that a non-pair replay row carries the stamp.
- The server route types `refusals` as a plain array and the panel renders each string, so a new reason needs no schema or frontend change.

## Step 3 — cap charge (S1-018)

The rule: a `spends_usage` run whose command was started and that reaches a final status with no readable spend result gets `spend_actual = spend_cap["spend_cap_usd"]`, `spend_basis = "cap"` and `usage_ledger_state = "pending"`. A run whose command never started gets nothing. A readable result always wins.

Paths in `lib/harness_core/studio/run_worker.py` (terminal block near 219 to 262):

- cancelled or timed out with `paid_result is None`;
- `paid_error` set (a normal or failed exit with an unreadable result), which today records `failed` and the reason only;
- the identity-lookup failure after spawn (151 to 165) once its group is stopped.

Paths in `lib/harness_core/studio/runs.py`:

- `_record_cancelled_spend_locked` (near 1771) returns silently on `SpendGuardError`; charge instead when the record shows the command had started.
- `_recover_locked` (near 1136): an orphan whose group is gone is final; try `spend_guard.read_result` first, then charge.
- An orphan that holds a reservation is not final. Settle it at the write that releases the reservation, in `_recover_locked` and `_admit_locked`.

Record shape:

- `_validate_record`: new optional `spend_basis`, only the value `"cap"`, only with `spend_actual` on a paid run. `usage_ledger_state` already requires `spend_actual` and a terminal status (774 to 779). `case_results` may be absent (767).
- `run_store.py`: add the field to the sidecar shape; `_legal_transition` (233 to 244) lets `orphaned` to `orphaned` only remove the reservation, so the release-and-charge write needs that rule widened to allow the spend fields in the same write. Cover it with a test.
- `server.py`: add `spend_basis` to the run-record `optional` set (near line 128). This is the one shared-file change in the plan.
- `spend_guard.upsert_usage` (221 to 244) adds `spend_basis` to the `studio_run` row when set; the row schema in `policy/hooks/usage-log.py` accepts it.
- Set `reason` to say the spend is assumed, so a surface that prints the reason needs no change. Whether run history shows the mark is checked at build time; a label there is a one-component change and goes in this PR only if its test is a unit test, otherwise it is filed as a follow-up.

Precedent: `replay.py` near 1244 to 1258 charges the remaining cap when spend is unknown and exempts only `_NothingSpent`. `spend_guard.estimate` samples succeeded runs only, so estimates do not move.

Tests that change: `tests/test_studio_spend_guard.py` `test_invalid_caps_and_unreported_spend_fail_closed` (asserts no spend today); new cases beside `tests/test_studio_run_worker_spend_interrupted.py` lines 70 and 79; a recovery case in `tests/test_studio_runs_recovery.py`.

## Step 4 — capacity reservation (S1-016)

- Today the identity-failure path pops `command_pid` and `command_identity` and sets `capacity_reserved`; `_recover_locked` (1141 to 1145) and `_admit_locked` (1228 to 1234) then drop a reservation with no pid on their next pass, while the group may still be running. `_spawn_locked` (1205 to 1212) does the same for the runner.
- Add `capacity_group` (an int in the pid range): written with `capacity_reserved` when the pid is known but its identity is not. The two release checks treat a live `capacity_group` like a live `command_pid`. It is never passed to a signal call.
- `_validate_record`: allowed only with `capacity_reserved` and only without `command_pid`. `run_store.py`: sidecar shape, and removal together with the reservation is a legal transition.
- `_public` (816) strips it, so `server.py` does not change for this step.
- Tests: `tests/test_studio_runs.py` `test_missing_command_identity_reaps_before_failure` (384) and `test_orphan_capacity_releases_only_after_its_group_disappears` (467); `tests/test_studio_run_worker_ownership.py` line 69.

## Step 5 — preview binding (S1-005)

- Today `SupervisorAdmission._validate_target` (`native_acceptance.py` 410 to 419) builds the target, discards the resolved revision when no commit was pinned, and the confirmation digest (`spend_guard.confirmation_request`) binds no revision. `RunSupervisor.start` builds again (`runs.py` near 1362).
- A dirty worktree's snapshot commit has no fixed date, so its id differs on every build; the tree id does not. Bind the tree.
- `_issue_confirmation_locked` (`runs.py` 882) takes an optional target identity: the built source's git tree id and the target's `config_digest`, stored beside `request_digest`. `_check_confirmation_locked` returns it; `start` compares it with its own build after `target_service.build` and raises `RunError("target changed since the preview; preview again")` on a difference, the same shape as the rerun check at "rerun target changed since the original run".
- The native adapter passes the identity it resolved in `_validate_target`. Suites that do not pass one behave as today, so the replay preview is untouched.
- No route schema or frontend change: the refusal travels the existing error path, and `parameters.source_commit` keeps `resolve-at-launch`.
- Tests: `test_dirty_worktree_snapshot_is_reused_by_its_synthetic_commit` (551) must still pass unchanged; new cases for a moved branch and for a worktree edited between preview and start.

## Step 6 — usage report (item 31)

- `bin/harness`: `cmd_usage` (near 6579) adds a `studio_run` row's `spend_usd` to the same accumulator as list-priced tokens (6807 to 6811, 6909) and already reports `actual_spend_runs` and `actual_spend_usd` beside it; the table (6974 to 6991) shows only the mixed column.
- Under decision 4's recommendation: keep the sum; print a table line for the Studio share; report rows with `spend_basis: cap` in new `assumed_spend_runs` and `assumed_spend_usd` fields, outside `usd`; correct `docs/usage.md` lines 38 to 46 and 901 so they say what `usd` holds.
- `docs/telemetry.md` line 183 has the same wording for `harness.usd`; the telemetry hook is not this session's file, so the doc line is corrected here only if the PR stays docs-and-report, and the hook is named as a follow-up otherwise.
- At build time confirm the premise that a runner's recorded spend is a list-priced figure for both pricing sources; if it is not, stop and bring it back before changing the docs.
- Under the alternative: `usd` excludes Studio rows, the table gains an actual-spend column, and `tests/test_usage_session_basis.py` lines 65 and 140 and `tests/test_usage_studio_runs.py` line 76 change.

## Step 7 — pull requests

Order: price tables, cap charge, capacity reservation, preview binding, usage report. Each waits for the one before only where they share `runs.py`. Review follows the repository's review loop; a merge waits for the owner's go.

## S1-152, for the record

Effort and surface-drift stops write `stopped_at_cap: true` and exit 1; the Studio requires the two to agree and charges the remaining cap on a mismatch, so writing `false` would turn every such stop into a spend-unknown failure. The owner's stated default is to leave it. `cost_bench` already writes the real reason to `stop.json` beside the results, which the Studio does not read, so a later label fix needs no disk-shape change. The decision issue records this.
