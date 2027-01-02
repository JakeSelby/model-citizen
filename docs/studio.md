# The Studio

The Studio is a local browser view over the same functions the CLI runs. It shows what the harness
has installed and decided, lets you change it inside a draft, and runs the repository's suites and
benchmarks against a version you name. Every page shows the `citizen` command that does the same
thing, so anything you do in the Studio can be repeated in a terminal or by an agent.

What it is not: a hosted service, a second source of configuration, or a way to change the live
harness without review. Edits stay in a draft until you apply one, an apply runs the governed
`citizen sync` path, and a run keeps its engine's native result files as its record. The Studio
measures nothing itself; every figure it shows is read from the engine that produced it.

## Start it

```sh
citizen studio              # start, then open a signed-in browser tab
citizen studio --detach     # keep running after the terminal closes
citizen studio --no-open    # start without opening a browser
citizen studio status       # print the URL, or exit 1 when none is running
citizen studio stop         # stop it and remove its state file
```

There is one Studio per user. Running `citizen studio` while one is running reuses it, prints its
URL and opens a new signed-in tab. `--port PORT` asks for a port; when it is taken, the Studio picks
a free one and says so. `--json` prints one result object with the URL, port and process id, and
never a credential. State lives under `~/.local/state/agent-harness/studio/`.

The Studio routes pages after a `#`: the server serves the page only at `/`, so a page's address
is the Studio's URL, which ends in `/`, followed by `#/` and the page path, such as
`/#/harness/rules`. An address without the `#`, such as `/harness/rules`, answers 404 `not_found`
even when signed in.

Which browsers and platforms are supported, and the release evidence behind that, is in
[the compatibility catalog](compatibility.md#studio-browser-and-platform-support).

## Security model

The Studio binds `127.0.0.1` only; no flag binds it anywhere else. The browser reaches it at a
random `*.localhost` host name, unique to the running instance.

- **Only the launcher signs you in.** `citizen studio` writes a one-use sign-in form to a private
  file in the state folder and opens it. The form posts a single-use token, which the server
  exchanges for an `HttpOnly`, `SameSite=Strict` session cookie. No secret appears in a URL, and a
  copied URL alone opens nothing. To sign in again, run `citizen studio` again.
- **Every `/api` route needs the session cookie** and answers 401 without it. A request for another
  host name answers 403.
- **Every change needs a CSRF token and the Studio's own `Origin`**, or it gets 403 and nothing is
  written.
- **Responses carry a content security policy** with no inline script and
  `frame-ancestors 'none'`, plus `nosniff` and `no-referrer`, and no CORS header.
- **Secrets stay out.** A secret or keychain reference in your configuration is shown as its source
  and name, never its value, and file access is refused outside the Studio's known roots.
- **Applying a draft and starting a paid run need you at the Mac.** A session proves a browser,
  not a person, so both ask for Touch ID or your login password first, as
  [runtime controls](runtime-controls.md) describes. That check exists only on macOS: on Linux
  the Studio shows, edits and tests drafts and runs the free suites, and refuses an apply or a
  paid run. Installing a routine also needs macOS, since routines are launchd agents.

## The pages

The nav groups the pages by the question each answers. The header names the page's `citizen`
command, the command its evidence comes from, so every page can be repeated in a terminal.

- **Home** (`/#/home`, `citizen home`): your last day in sessions, and what needs you first. Each
  item in the queue carries one action. A drift fix goes through a reviewed `citizen sync --dry-run`
  on Changes first; Home updates and syncs nothing by itself. On a fresh install it offers the
  guided first run.

  ![Home: the last day's sessions, spend and context, and a queue of what needs you, each item with one action](images/studio/home.png)
- **Sessions** (`/#/sessions`, `citizen sessions list`): what each session cost and how much context
  it carried, against your context stance, with the top sessions, context per call, and each
  auto-trim, compaction and harness reseed. A session's detail is at `/#/sessions/SESSION`. Costs
  are read from your session transcripts and priced at the current price table; the
  [usage ledger](usage.md) is not consulted.

  ![Sessions: spend, cost per turn and context per call against the 160k and 400k lines, with each compaction and reseed](images/studio/sessions.png)
- **Harness**: seven pages, one per part of the harness. Each opens on **Efficacy**, its rows
  stamped with the setting in effect at the time (see [Setting periods](#setting-periods)), and
  has a **Settings** tab whose edits go into a draft, never live. Edits not yet sent stay while you
  open other pages, until the browser tab reloads.
  - **Rules** (`/#/harness/rules`, `citizen usage --rules`): guidance the model reads every
    session, measured against the setting that was in effect, with [rule health](#rule-health).

    ![Rules on its Efficacy tab: each rule's sessions, detector hits and context tokens, before and after the setting that was in effect](images/studio/rules.png)

    ![Rules on its Settings tab: each rule's switch, the layer that set it, its context cost and when it last changed](images/studio/rules-settings.png)
  - **Stances** (`/#/harness/stances`, `citizen stances`): one variant per stance, and its
    efficacy against the variant that was in effect.

    ![Stances on its Efficacy tab: each stance's variant, sessions, output tokens and cache-read share per setting period](images/studio/stances.png)
  - **Skills** (`/#/harness/skills`, `citizen harness skills`): which skills each session loaded,
    and which it actually invoked.

    ![Skills on its Efficacy tab: sessions read, skills loaded and invoked, and description tokens per skill](images/studio/skills.png)
  - **Hooks** (`/#/harness/hooks`, `citizen activity`): guardrails that run outside the model,
    which are firing, failing or silent. A hook's detail is at `/#/harness/hooks/HOOK`. Its third
    tab, `?tab=log`, is the log: blocked, asked and warned actions worst first, then hook
    decisions and governed changes newest first, as `citizen activity` queries them. An apply's
    entry there is where it is rolled back. From, To and Command contains set how far back both
    lists look: whole UTC days, and text in the command, in any case. `citizen activity --since
    DAY --until DAY --search TEXT` takes the same. Both read the log's rotated files too, and say
    when they have reached the oldest decision kept. A command of several lines shows its
    first line, with a button for the rest. Why gives the kind of harm `grade-bash` matched and
    Outcome its grade; decisions recorded without them have a general sentence.

    ![Hooks on its Efficacy tab: each hook's fires, blocks, warnings and errors, and whether it is live or silent](images/studio/hooks.png)
  - **Roles** (`/#/harness/roles`, `citizen usage --by role`): which roles spawned, at what tier
    and effort, what they cost, and how often they ran past their budget.

    ![Roles on its Efficacy tab: each role's spawns, model and effort, cost percentiles and over-budget share](images/studio/roles.png)
  - **Workflows** (`/#/harness/workflows`, `citizen usage --by role`): how many workflow runs there
    were, how many agents each started, and what they cost.

    ![Workflows on its Efficacy tab: Workflow-tool runs, agents per run and cost per run](images/studio/workflows.png)
  - **Sources** (`/#/harness/sources`, `citizen catalog --library`): where everything that loads
    comes from, against the harness version in effect. Its module browser,
    `/#/harness/sources/modules`, lists every module with its root, manifest, state, the layer that
    switched it on or off, the files it projects for Claude Code and Codex, and its token cost. A
    module whose name collides with a core module is flagged, and a fork shows its core original.

    ![Sources on its Efficacy tab: each source's sessions, tokens per session and module count against the harness version in effect](images/studio/sources.png)
- **Routines** (`/#/routines`, `citizen studio routine list`): checks that run on a schedule on this
  Mac, and how their last runs went. A routine reads and never changes your setup. Two ship: the
  daily rule adherence audit, which reads new transcripts with the rule detectors and makes no
  model call, and the hourly hook liveness check. `citizen studio routine install NAME` and
  `citizen studio routine remove NAME` add and remove a routine's per-user launchd agent, and
  `citizen studio routine run NAME` runs one now. Home lists a routine only when its last run failed
  or it is overdue. The unit tests drive a fake `launchctl`; with `STUDIO_LAUNCHD_LIVE=1` on macOS,
  `tests/test_studio_routines_launchd_live.py` loads a disposable agent into launchd, waits for it
  to fire and removes it.

  ![Routines: the hook liveness check and the rule adherence audit, their schedules, last runs and run history](images/studio/routines.png)
- **Changes** (`/#/changes`, `citizen draft list`): every draft, waiting or applied, with the
  history of applies and rollbacks, the draft editor, review, apply, roll back and discard. Nothing
  applies until you approve it, and a draft applied without a test says so. See [Drafts](#drafts).

  ![Changes: a draft waiting for a test, the history of applies and rollbacks, and the draft editor](images/studio/changes.png)
- **Evals** (`/#/evals`, `citizen runs history`): three tabs. **Experiments** runs suites and keeps
  their history (see [Runs](#runs)); a run's detail is at `/#/evals/runs/RUN_ID`. **Before and
  after** shows what each setting change did, period against period; a period no session ran in says
  so and shows no difference. **Runtime qualification**
  lists the native qualification records the compatibility catalog validates. [Trends](#trends)
  are at `/#/evals/trends` (`citizen reports trends`).

  ![Evals on its Experiments tab: the pre-registered experiments and the free local suites](images/studio/evals.png)
- **Baseline** (`/#/baseline`, `citizen baseline show`), pinned to the foot of the nav: what you
  have now and the baselines you recorded. See [Baseline](#baseline).

  ![Baseline: the installed version, doctor checks, projection drift and the stance variants you already run](images/studio/baseline.png)

An old address from before this layout, such as `/#/library` or `/#/reports/rules`, still opens its
page, keeping its query. Any other unknown address opens Home.

Pages refresh within two seconds of a change made from the CLI, an agent or an editor. The header
can pause updates; resuming shows how many changes arrived meanwhile.

## Drafts

A draft is a managed Git worktree of the harness checkout, at `~/worktrees/<repo>/draft-<name>` on
branch `draft/<name>`, with its own copy of your configuration. Nothing in it is live until it is
applied. Each save is a checkpoint commit; a save made against an old revision is refused rather
than merged, and an interrupted save is recovered: completed when its commit exists, otherwise
undone.

```sh
citizen draft create NAME [--base installed|vX.Y.Z] [--source PAGE]
citizen draft list           # drafts, open, tested, applied or rolled back, and installed drift
citizen draft history        # every apply and rollback, newest first
citizen draft diff NAME      # source and private configuration changes
citizen draft rebase NAME [--continue|--abort]  # onto the installed revision; stops at a Git conflict
citizen draft discard NAME   # refuses a dirty draft or one with a rebase to finish
```

A rebase that stops at a conflict leaves the draft mid-rebase, and saving, rebasing again and
discarding are refused until it is finished. Resolve and stage the conflicts in the draft checkout,
then run `citizen draft rebase NAME --continue`, which also adopts a rebase you finished with Git by
hand; `--abort` returns the draft to its saved revision.

Discard deletes only what its check saw: tracked files through Git's own up-to-date check, and the
cache folders it found, each deleted whole, so a file written inside one after the check goes with
it. A file that appears anywhere else in the checkout after the check is left in place and named in
the result, while the draft is still discarded. A checkout holding an initialised submodule is
refused, as `git worktree remove` refuses it.

In the Studio, **Discard** on a draft's card in Changes asks first, then runs the same command and
shows its reason when it refuses.

On Changes, open a draft from its card or the picker, then change it in the draft editor, which
loads the draft you opened:

- **Mode, stance variants and switches.** Each change is previewed by running `citizen config set`
  in a throwaway home, with the before and after selection, stance text and context budget. A
  change that breaks a dependency, or that turns off a core hook without the acknowledgement it
  asks for, is refused and nothing is saved. CLI: `citizen draft selection read|preview|save`.
- **Identity, preferences and integrations** through forms built from the configuration schema.
  CLI: `citizen draft settings schema|read|preview|save`.
- **Hand-edit a rule, skill or stance** with live lint, the context budget and the runtime
  projection, then save an explicit checkpoint. CLI: `citizen draft module read|preview|save`.

Every `save` needs `--base-revision` (the revision you read or previewed) and `--idempotency-key`,
so a retried save is applied once. `citizen draft selection save` and `citizen draft settings save`
also need `--changes FILE`, a JSON file of the changes, and `citizen draft module save NAME MODULE`
needs `--content FILE`, the new source, and `--source-digest`, the digest of the source you read:

```sh
citizen draft selection save NAME --base-revision REV --idempotency-key KEY --changes FILE
citizen draft settings save NAME --base-revision REV --idempotency-key KEY --changes FILE
citizen draft module save NAME MODULE --base-revision REV --source-digest DIGEST \
  --idempotency-key KEY --content FILE
```

### Templates and forks

Add your own module from a template, or fork a core module into your personal root. With no
personal root, the draft offers to create one and registers it in `primitive_roots`. The new
module's manifest and the whole selection are checked before the checkpoint exists. A fork switches
the core original off in the draft; when an update later changes the original, the fork's entry in
the module browser shows the upstream diff.

```sh
citizen draft module templates NAME             # personal root, templates, forkable modules
citizen draft module plan NAME --request FILE   # check it and show what it would write
citizen draft module add NAME --request FILE --base-revision REV --idempotency-key KEY
citizen draft module library NAME               # the library as the draft resolves it
```

`FILE` is a JSON object: `action` (`add` or `fork`), `kind`, `name`, `description`, `source` and
`create_root`. Lint's always-loaded cap counts a switched-off core rule too, so forking a long core
rule can be refused with lint's own finding.

### Review and apply

**Review this draft** shows every file and configuration key the draft changes, the result of
`citizen lint` and strict resolution run in the draft, the context-budget delta, and the exact
commands an apply runs. Apply then runs those commands under the sync and configuration locks: it
fast-forwards your personal root, sets each changed key with `citizen config set`, runs
`citizen sync`, then the doctor checks, whose result shows on Home and Baseline.

```sh
citizen draft review NAME
citizen draft apply NAME --revision REV   # REV: the revision you reviewed
```

Apply refuses a draft with lint findings, a draft changed since the reviewed revision, and a draft
that edits a core module in place; for that one it offers a fork, or a branch with the draft's
commits and the commands to open a pull request. When another process holds the sync lock, apply
names the holder and does not interleave.

### Roll back and recover

Every apply first journals the configuration and file contents it is about to replace, and reports
an apply id. Rolling it back puts exactly those keys and files back, then runs `citizen sync` and
the doctor. When nothing else changed since, the configuration and personal root return byte for
byte. A rollback is refused, naming the later change, when a later apply or edit touched the same
keys or files. A rollback is journalled like an apply, so it can be rolled back too.

```sh
citizen draft rollback APPLY_ID --preview   # what would be restored, or why not
citizen draft rollback APPLY_ID [--draft NAME]
citizen draft recover [--draft NAME]        # restore after an interrupted apply or rollback
citizen draft recover --abandon             # close it and keep what it wrote
citizen draft recover --complete            # record one whose changes all landed as finished
citizen draft recover --apply-id ID --revision REV   # only if that interrupted apply is open
```

Recovery acts only on the interrupted apply it showed when you confirmed. If a different one is
open by the time it holds the locks, it is refused as `recovery-changed`, naming the one open
now, and nothing changes; review and confirm again. `citizen draft apply` holds to what it showed
the same way: an apply confirmed with nothing interrupted never restores one that appeared since.

An apply or rollback whose writes, sync and doctor checks all finished but whose journal could not
record it reports the status `unrecorded` (error code `journal-unavailable`, exit 1). It is live,
yet reads as interrupted. Once the journal is writable, `citizen draft recover --complete` checks
that every key and file it wrote still holds that value, runs sync and the doctor again and records
it, answering `applied` or `rolled-back`. It is for any interrupted apply or rollback whose changes
all landed, an `unrecorded` one included. If anything differs it is refused as `not-fully-applied`
and nothing changes; restore or abandon it instead. Retried with `--apply-id` after it was recorded,
with nothing else open, it answers that recorded outcome again. `--complete` is bound by `--apply-id` and
`--revision` like the other two, and the Studio shows the `unrecorded` message without offering it.

In the Studio, the Changes page lists every draft with its status and the history of applies and
rollbacks; roll back from a draft there or from the apply's entry in the Hooks log. An interrupted
apply or rollback shows an alert in the apply panel offering the same two recover choices; the
Studio sends back the apply id and revision it showed, as `--apply-id` and `--revision`.

## First run

On a fresh install Home offers **Set up Model Citizen**, which opens the guide on Baseline
(`/#/baseline?guide=first-run`). It walks one draft named
`first-run` to an applied, doctor-checked harness: check the install, start a draft, say who you
are, pick a stance for each dimension, run a free check (`citizen lint`), review and apply, and
confirm the doctor checks. The example name and role are shown as hints and never saved, since the
doctor counts them as unset. Leaving halfway changes nothing live, and the draft is kept, so setup
resumes where it stopped. Its last page lists the CLI commands that reproduce the same setup;
`citizen draft first-run [NAME]` prints where it stands and those commands.

## Runs

Every run is built against a target you choose, in a profile isolated from your live home:

| Target | Reference |
|---|---|
| `installed` | the installed checkout |
| `release` | a `v*` tag |
| `branch` | a branch or commit |
| `worktree` | a worktree path; uncommitted changes are snapshotted, never touched |
| `draft` | a draft name; its checkpoint and configuration |

The run records the resolved commit and the configuration digest, and a rerun refuses when either
has drifted.

### Free suites

The Experiments tab of Evals lists the free local suites with the exact command for each: `lint`,
`unit-tests` (all of them, or one module, class or test), `lifecycle-acceptance`, `static-context`
and `detector-corpus`. From the CLI:

```sh
citizen runs catalog
citizen runs start SUITE --target-kind KIND --target-ref REF [--param NAME=VALUE]
citizen runs list
citizen runs show RUN_ID
citizen runs cancel RUN_ID
```

### Spend guard

A suite that spends model usage starts nothing until you confirm the estimate and its caps: a
per-run ceiling and a whole-set cap, in dollars, and a pricing basis (API credit or subscription
limits) that says how to read them. A confirmation is single-use and bound to the request it was
shown for. A run that reaches its cap stops, keeps its finished cases and marks the rest not run; a
client usage-limit error stops it as a limit, not a failure. Its spend is recorded in the usage
ledger under the run's id.

The CLI applies the same guard. The paid suites in the catalog (`native-acceptance`,
`live-replay`, `micro-tier` and `unit-eval`) start only through their own commands, which run the
Studio's route handlers and so resolve targets and refuse exactly as the Studio does;
`citizen runs start` refuses them and names the command to use. Each is a preview, then a start:

```sh
citizen runs replay preview --request FILE --json      # live replay
citizen runs eval preview --request FILE --json        # micro tier and unit eval
citizen runs native preview --request FILE --json      # native acceptance
citizen runs draft-test plan --request FILE --json     # a draft's paired test
```

`FILE` (or `-` for standard input) is the JSON body the Studio would send. The preview answers
with the estimate, the per-run ceiling (`max_budget_usd`), the whole-set cap (`spend_cap_usd`),
the pricing basis, the resolved request and a one-use `confirmation_token`; a draft test's plan
carries them under `preview`. Nothing has started.
To start, send the same group's `start` a body carrying the preview's resolved request, unchanged,
and its token, for example `citizen runs replay start --request FILE --json`. A changed request
needs a new preview, and a token is never reused. The bodies, with an example of each, are in the
studio-loop skill's [request reference](../primitives/skills/studio-loop/requests.md).

`citizen runs start` also defines `--max-budget-usd`, `--spend-cap`, `--pricing-source` and
`--confirm-spend`, but every suite in today's catalog that spends usage is refused there before
its spend guard runs, so those flags apply to none of them; a free suite starts at once.

**Preview definitive evaluation** on the replay form holds the launch to the definitive run's
registered budget as well. The budget is the structured **Definitive budget** field of the one
pre-registration committed under `benchmarks/preregistrations/` that declares it, written
`per_run_usd=AMOUNT, whole_run_cap_usd=AMOUNT` as the
[template](pre-registration-template.md#guardrails) shows, and the launch must name that plan as
its pre-registration. A per-run budget, spend cap or estimate above it is refused; so is a launch
when no plan declares the field, more than one does, or the field lacks an amount or holds a
malformed one, and the refusal says what to add and where. The Spend prose is never read, and
there is no default budget.

### Native acceptance

Pick the cases a change touches; only those run, against the target, and each verdict shows with
its evidence. A rerun at the same commit skips cases that already have a verdict, an interrupted
run keeps the verdicts in its partial log, and failed cases can be retried into a fresh log. Paid
launches are Claude Code only: Codex has no in-flight dollar ceiling for the Studio to enforce.
The cases are the qualification cases described in [the compatibility catalog](compatibility.md).

### Live replay

Runs the [live replay benchmark](benchmarks.md#live-replay) with two explicit targets, each built
into its own profile, under one spend cap. A replay with no explicit target is refused, as the
engine refuses one. You choose the evaluator pack, tasks, model and repetitions; a pre-registration
is required when either target is a release, and only a release target enters benchmark history.
The result is a per-task table with cost per passed task and pass rate for each arm.

### Evaluation tiers

- **Offline rule detection** runs every rule detector over a saved replay's streams, and the
  **hook replay matrix** runs every hook under every stance variant against the recorded calls,
  with a verdict per hook, variant and call. Both are free.
- **Micro tier** checks whether each claimed mechanism fires, on the cheap model the micro manifest
  pins. **Test this rule** runs the [unit eval](benchmarks.md#unit-evals-the-two-by-two) for one
  rule against the chosen target. Both spend usage.

A tier whose engine is not in the target checkout is absent from the list rather than broken.

### Plugin eval import

`citizen runs reindex` imports `claude plugin eval` results found under the repository's `evals/`
directory or a plugin's own eval directory, as runs with their cases, both arms and scores. A
run's detail page links the original HTML report. A result in a schema version other than 1 is
skipped and reported, never guessed at.

Each paid group also reads its results: `citizen runs replay result`, `citizen runs eval result`
and `citizen runs native progress`, each with `--request FILE`. `citizen runs eval run` starts a
free tier (offline rule detection or the hook replay matrix), and `citizen runs native retry`
retries one failed case into a fresh log.

### History and detail

The Experiments tab keeps a filterable history (suite, target, status, date, cost and duration),
each run's detail with its cases, lineage, exact command and bounded logs, and a rerun that reuses
the original target and parameters and links back to it. A test with different outcomes in two runs
at one commit is marked flaky in both runs and in its own history.

```sh
citizen runs history [--suite S] [--target T] [--status S] [--created-from D] [--created-to D]
citizen runs detail RUN_ID
citizen runs case-history CASE_ID
citizen runs evidence RUN_ID ARTIFACT
citizen runs rerun RUN_ID
citizen runs reindex         # rebuild history from the durable result files
```

## Test a draft

**Test this draft** on Changes runs a live replay whose first target is the commit the draft was
based on and whose second is the draft's checkpoint, so both run as one pair on the same tasks,
model, trials, evaluator pack and caps. Before the run it says when the trial count is too low to
detect the stated effect, and offers the number needed. The verdict is the comparison below, kept
per checkpoint, linked to that comparison, and marked stale once the draft changes.

A draft test is exploratory by default, so its readings carry no direction. To let it read
**helped** or **worse**, register it before running it:

```sh
citizen draft test NAME --register --model MODEL --repetitions N --task TASK [--task TASK ...] \
  --pack PACK --pack-digest DIGEST --effect 0.10
citizen draft test NAME      # each checkpoint's verdict, whether it is stale, and its comparison
```

Registration writes a plan in the [pre-registration template](pre-registration-template.md)'s
format, naming the draft's commit, its base, the task set and pack, the trials, the model and the
smallest effect worth detecting (at most 0.15). It is refused, with the engine's minimum detectable
effect and the fewest trials that would do, when the trial count cannot detect that effect. A
registration cannot be edited after it is written, and a draft edit makes it stale. Only a run
that matches its registration exactly can read helped or worse, under
[the evidence standard's decision rule](evidence-standard.md#1-a-pre-registered-plan); any other
run is labelled exploratory. The Studio's **Register this test** uses the same path.

## Compare two runs

Compares two finished replay targets, paired by task, with the replay engine's intervals:

```sh
citizen runs compare BASE_RUN:1 CANDIDATE_RUN:2   # RUN_ID:TARGET, base first
```

Both sides must come from succeeded runs that finished every task and trial and did not stop at a
cap, on the same tasks, model, trials, evaluator pack, per-trial cap and environment stamps;
otherwise the comparison is refused and each difference is named. No figure shows without its
interval and trial count, and a ratio whose interval spans 1.0 reads inconclusive whatever its
point estimate.

## Trends

At `/#/evals/trends`, linked from Evals: each benchmark series plotted by version, with its change
notes and the intervals its engine stored, beside the project's proof set and its
`citizen evidence verify` status. Ratios are compared across days, never dollars. History appears
after `citizen runs reindex`; with none indexed, the page says so. `citizen reports trends --json`
prints the same report.

## Rule health

The Rules page reads the same rule-health report as `citizen usage --rules`. Its Efficacy tab shows
each rule per setting period: sessions, detector hits, where it fired, detector precision and
context tokens. Its Settings tab shows whether the rule is on, the layer that set it and its context
cost. Hits come from your own sessions, so they are labelled exploratory and shown as fired, never
as followed. With no draft picked, switching a rule off in Settings goes through **Try without it**:
a draft with that rule switched off and its test ready to run. From the CLI it is
`citizen draft try-without rules.NAME`. What each detector looks for is in
[rule telemetry](usage.md#rule-telemetry).

## Setting periods

Each Harness page's Efficacy rows come from `GET /api/harness/periods?surface=NAME&days=N`
(`days` defaults to 30): one row per item per setting period, with the setting, its dates and
its usage figures. A period that started under seven days ago is still measuring. A period starts
at a completed apply from the Studio's Changes flow, a commit of `config.json` when that file is
tracked in git, or a clean change in the setting your usage rows were stamped with; a profile
fingerprint change alone starts none. A surface with no change in the window answers one period
per item and a `note` saying so. An unknown surface is a 400; all seven Harness pages are served.
`citizen harness periods --surface NAME [--days N] --json` prints the same answer, and
exits 2 with the route's error code on a refusal.

## From the CLI

Every page shows its CLI equivalents, and every command on this page runs headless, so an agent
can create a draft, edit it, review and apply it, roll it back, run free suites, preview and start
paid runs, read history and trends, compare replays and register and run a draft test without the
browser. The commands that answer for a Studio route (`citizen runs replay|eval|native|draft-test`,
`citizen reports trends` and `citizen draft try-without`) call that route's own handler, so they
print the JSON the Studio would receive.

The [studio-loop skill](../primitives/skills/studio-loop/SKILL.md) is the agent's guide to that
loop: draft, test and apply with `--json` throughout, then open the Studio with
`citizen studio --detach --json` and hand over its `url` when the user has to see or decide
something. It holds the agent to the same limits as the Studio: a paid run starts only on the
user's go for the exact preview shown, an apply only on their go for the reviewed revision, and a
refusal is reported, never worked around.

## Baseline

Baseline (`/#/baseline`) starts from what you have rather than a preset. **What you have now**
shows the installed version, doctor checks, projection drift and release line, from
`GET /api/overview`. Below it are the stances,
rule switches, settings and enabled third-party plugins in effect now, read from `config.json` and
Claude Code's `enabledPlugins`, and the baselines recorded so far. **Record baseline** appends one
row, holding the redacted config and the plugins it saw, to `baselines.jsonl` in the Studio state
directory. It writes nothing else, never `config.json`, so like other state-only actions it asks
for no confirmation at the Mac. A recorded baseline starts a setting period on every Harness
surface, and its row in `GET /api/harness/periods` carries `baseline: true`, so Evals can compare
later periods against it. The guided first run is one link away, at `/#/baseline?guide=first-run`,
and leads the page when there is no configuration yet. `citizen baseline show --json` and
`citizen baseline record [--label TEXT] --json` answer through the routes' own handlers
(`GET /api/baseline`, `POST /api/baseline/record`).
