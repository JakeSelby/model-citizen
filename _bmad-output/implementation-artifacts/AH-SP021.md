---
bmad_id: "AH-SP021"
type: "spike"
title: "Spike: derive setting periods from usage rows"
lifecycle: "active"
provenance: "authored"
github_issue: 1319
github_issue_url: "https://github.com/JakeSelby/model-citizen/issues/1319"
parent_bmad_id: "AH-E029"
parent_github_issue: 1318
updated: "2026-10-12"
---

# AH-SP021 — Spike: derive setting periods from usage rows

<!-- bmad-sync:begin -->
- **GitHub issue:** [#1319](https://github.com/JakeSelby/model-citizen/issues/1319)
- **Primary parent:** [AH-E029](https://github.com/JakeSelby/model-citizen/issues/1318)
- **State:** active

The issue carries the summary, discussion and acceptance evidence; this file carries the design.

This work item was authored as part of the repository's committed BMad planning system.
<!-- bmad-sync:end -->

## Question

Can usage rows' `stances` and `profile_fingerprint` (`policy/hooks/usage-log.py:1284-1288`), joined with `applies.jsonl` (`lib/harness_core/studio/apply.py:742`), give each Harness item a list of periods with the setting in effect and its dates?

## Experiment

- Merge `origin/main` into `feature/v0.18.0-studio` in the `studio-build` worktree first and run the gate.
- A scratch script computes periods over 30 days of `usage.jsonl` on the maintainer's Mac.
- Record the run time and, per surface (Rules, Stances, Hooks, Roles, Workflows, Sources), the boundaries found and the setting each one attributes.

## Exit criterion

Under 2 s, and real boundaries on at least three of Rules, Stances, Hooks, Roles, Workflows and Sources. A fingerprint change with no attributable setting counts as noise, not as a boundary.

If it fails: fall back to `applies.jsonl` plus `git log` of the config, and Efficacy shows one period with a note.

## Result

**Failed: time passed, boundaries failed.**

- **October run.** The build's handoff notes of 2026-10-15 record only: "Periods spike FAILED its
  exit (2 of 6 surfaces attributable: Stances 4, Sources harness versions); fallback in place: one
  period plus a note, applies.jsonl and config git log start new periods." Its run time was not
  recorded.
- **Re-measured 2026-11-30** on the maintainer's Mac (Apple silicon, macOS) with
  `citizen harness periods --surface S --days 30 --json`, through the shipped module rather than a
  scratch script:

  | Surface | Time | Items | Boundaries |
  |---|---|---|---|
  | Rules | 0.55 s | 10 | none |
  | Stances | 0.21 s | 9 | none |
  | Hooks | 0.36 s | 20 | none |
  | Roles | 0.25 s | 5 | none |
  | Workflows | 0.27 s | 0 | none |
  | Sources | 0.22 s | 1 | none |

  Every surface answers under the 2 s limit, and each shows one period with the fallback note.
- **Exit criterion:** the time half passed; the boundaries half failed, with real boundaries on two
  of six surfaces in October and none in the 30 days to 2026-11-30, against the three required.

## Decision

The fallback shipped, as AH-S369 (#1321) built it in `lib/harness_core/studio/periods.py`.
Periods are derived at request time and only read the logs they use:

- **applies:** a completed apply in the Studio's journal, `applies.jsonl`, whose config commands
  name the item's key, with its before value from the journal's `prior_config`;
- **config-git:** a commit of the user's `config.json`, when it is tracked in git, that changes the
  item's value;
- **usage:** usage rows stamped with the item's value, compared within one profile stream; a change
  counts only when the old value stops before the new one starts, within a two-hour tolerance, and
  a usage boundary within a day of an applies or config-git boundary to the same value is the same
  change;
- **baseline:** a baseline recorded from the Baseline page (added by AH-S382, #1334), which starts a
  period at the value its snapshot names.

The profile fingerprint is never a boundary. A surface with no boundary in the window answers one
period per item with the note, which is what Efficacy shows today.

## Dev notes

- Exploratory and on the host profile by design: it measures data availability, not cost or efficacy, so it is never cited as evidence.
- [Source: policy/hooks/usage-log.py#L1284-L1288]
- [Source: lib/harness_core/studio/apply.py#L742] (on `feature/v0.18.0-studio`)
- [Source: .agent-harness/plans/studio-redesign.md#step-2--sync-and-periods-spike]

## Change log

- 2026-10-12: written at filing (#1317).
- 2026-11-30: result and decision recorded: the October outcome from the build's handoff notes and a re-measurement through the shipped module (#1358).
