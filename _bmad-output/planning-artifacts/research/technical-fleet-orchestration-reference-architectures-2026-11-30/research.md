---
title: 'technical research: Fleet orchestration reference architectures'
type: 'technical'
topic: 'Fleet orchestration reference architectures'
decision: 'What must Model Citizen define to run a governed fleet of coding agents on top of the Studio, as the delivery after the Studio?'
source: 'process'
status: complete
preset: 'standard'
validation: 'normal'
claims_verified: 6
claims_unverified: 3
sources: 9
created: '2026-11-30'
updated: '2026-11-30'
---

# technical research: Fleet orchestration reference architectures

**Decision this research serves:** what Model Citizen must define before it can run a governed
fleet of coding agents on top of the Studio, which the
[2026-11-30 roadmap amendment](../../roadmap-2026-11-30.md) places directly after the Studio.

**Material:** one set of reading notes [imports/reading-notes.md](imports/reading-notes.md),
written in the session that fetched and read six primary engineering posts in full between
2026-11-28 and 2026-11-30 [1][2][3][4][5][6]. Three further claims rest on search-result
summaries only and are marked unverified [7][8][9]. Counts in the frontmatter are per source.

## Executive summary

**What to do.** Design the fleet as workflows with typed steps and narrow agents, not as a standing
team of personas. Every company read organises unattended work that way [1][4][5][6], and none
describes a persistent group of role-playing agents.

Three findings drive the design:

- **The agent is the small part.** Stripe's unit is a graph whose nodes are deterministic code or
  an agent loop [4]. Spotify keeps pushing, messaging and prompt authoring outside the agent [6].
  Uber's stated strategy is moving work out of interactive sessions into managed agents, each with
  its own benchmark, model and outcome metric [1].
- **An agent is defined by an enforced record.** Uber's registry holds identity, owner, persona,
  permitted intents, constraints, dependencies and risk tier, and runtime hooks enforce against
  it. Uber calls restricting agents to explicit intents and constraints its most effective
  mitigation [3].
- **Improvement is an evaluated loop on the instructions, not on the agent.** Uber compiles a
  skill and its tests from a spec, ablates it under a blind judge against a noise band, lets
  agents file their own friction reports, and turns rejected pull requests into eval cases [2].

**Biggest caveat.** All four run agents on isolated remote machines. Stripe says constraining a
local agent that has a developer's full shell is "fundamentally difficult" [4]. A fleet on a
developer's own machine has to solve the part these architectures avoid.

## 1. Architecture patterns in practice

**Workflow first, agent inside.** A Stripe blueprint is "workflows defined in code" where "a given
node can run either deterministic code or an agent loop focused on a task". Linting and pushing
are deterministic; implementing and fixing CI failures are agent nodes. Teams write their own
blueprints for their own task classes [4].

**Narrow agents.** Spotify's agent "is built to do one thing" and sees only the codebase, edit
tools and verifiers [6]. Uber runs a separate managed agent per outcome: review, CI repair,
alert triage, maintenance [1].

**Bounded iteration.** Stripe loops on a local lint node, pushes, and allows one more attempt
after CI; "After the second push and CI run, we send the branch back to its human operator" [4].

**Verification the agent cannot argue with.** Spotify's verifiers run in the stop hook before a
pull request can open. A judge then compares the diff with the prompt and vetoes about a quarter
of sessions; the agent recovers about half the time. Spotify ranks a pull request that passes CI
but is wrong as the failure that "erodes trust" [6].

| Company | Unit of work | Where it runs | Iteration bound | Human point |
|---|---|---|---|---|
| Stripe [4] | Blueprint (graph of code and agent nodes) | Isolated remote developer machine | Two CI rounds | Reviews every pull request |
| Spotify [6] | One prompt, one code change | Restricted container | Verifiers and judge before a pull request | Reviews the pull request |
| Uber [1][2] | Managed agent per outcome, built from skills | Company CI and sandboxes | Not stated | "human reviews/escalations" |
| OpenAI [5] | One prompt to merged change | Per-worktree app and telemetry stack | Loop until agent reviewers pass | Optional review; escalation on judgment |

## 2. Knowledge and context

- **A map, then depth.** OpenAI keeps `AGENTS.md` at about 100 lines as a table of contents over
  a `docs/` tree that is the system of record: design docs, execution plans, product specs,
  references and a quality-grade file [5].
- **Scoped rules.** Stripe uses unconditional global rules "very judiciously" and attaches almost
  all context from files scoped to subdirectories [4].
- **Staged loading.** A Uber skill costs about 100 tokens until it runs, then its body, then
  scripts on demand [2].
- **Mechanical freshness.** OpenAI lints the knowledge base for currency and cross-links and runs
  a recurring agent that opens fix-up pull requests [5].
- **Rules promoted into code.** OpenAI enforces layering with custom linters whose error messages
  carry the remedy: "When documentation falls short, we promote the rule into code" [5].
- **Grounding.** Uber's one worked example ran 38 seconds with its context graph and 20 minutes to
  a wrong answer without [1]. This is a single example from the vendor of the graph.

## 3. Learning and evaluation

- **Spec before text.** Goal, outputs, required and forbidden actions, target models; the skill
  and its test prompts compile from it [2].
- **Eval mix.** About 5% golden, 80% real prompts graded on trajectory, 15% author-judged. Uber
  finds 70 to 90% pass rates more informative than 100% [2].
- **Ablation.** With and without, blind judge, 95% intervals against a per-skill noise band [2].
- **Agents report friction.** An always-on skill files structured reports; the fix loop has two
  human steps [2].
- **Human signals become cases.** Reworked or rejected pull requests join the eval set [2].
- **Outcome-denominated cost.** Cost per merged pull request beside revert rate, per agent [1].
- **Model choice follows a benchmark of the agent's real work,** re-run as the frontier moves [1].

Spotify's judge has no evals yet, by its own account [6]. Uber names rarely-run, high-stakes
workflows as its open evaluation problem [2].

## 4. Human role and review points

OpenAI's humans "prioritize work, translate user feedback into acceptance criteria, and validate
outcomes"; the agent can "Escalate to a human only when judgment is required" [5]. Evidence makes
that review cheap: the agent records a video of the failure and another of the fix [5]. OpenAI
merges with minimal blocking gates and says that "would be irresponsible in a low-throughput
environment" [5]. Stripe and Spotify keep a human review on every pull request [4][6].

## 5. Stops, budgets and security

- **Spend.** Uber prefers visibility and nudges at 50, 80 and 100% to strict caps, and gives
  managed agents their own tiers [1]. Its largest lever is the subagent default model [1].
- **Behaviour.** Uber's runtime denies an action outside the agent's declared intent even when
  credentials are valid, and tests new guardrails in shadow mode against replayed traffic [3].
- **Provenance.** Uber ties privileged actions back to what the user asked [3]; per-hop tokens
  carrying the actor chain are reported but were not read here [7].
- **Isolation.** Stripe's agents have no production access, real user data or arbitrary egress,
  which is what lets them run without confirmation prompts [4].

## Cross-dimension insights

- **Determinism is a cost lever, a reliability lever and a security lever at once.** Stripe moves
  anticipated decisions into code to save tokens and remove chances to err [4]; Uber moves fixed
  steps into scripts for cost [2]; Uber's security post finds explicit constraints beat
  detection [3]. One design choice serves all three.
- **Evaluation is what makes autonomy adjustable.** Uber can change models, defaults and skills
  because each managed agent has a benchmark and an outcome metric [1][2]. Spotify, without evals
  for its judge, reports a veto rate but not whether the vetoes are right [6].
- **The companies with the least human review have the most enforcement in the repository.**
  OpenAI's optional review sits on custom linters, structural tests and a per-change runnable
  app [5]. Stripe and Spotify, reviewing every pull request, describe less of that [4][6].

## Contrary evidence

Red team did not run. Two cautions come from the sources themselves: OpenAI warns its end-to-end
autonomy "should not be assumed to generalize" and that long-run architectural coherence is
unknown [5], and every scale number here is a vendor's account of its own system [1][2][4][5].

## Recommendations

Each is bound to the artifact that would consume it. All are proposed, none implemented.

1. **Define an agent as a registry record** (owner, directive, permitted intents, constraints,
   tool and path grant, model class, budget tier, risk tier) and enforce it in hooks. Basis:
   high, one publisher [3]. Feeds: architecture spine; the Studio's Roles page.
2. **Make the unit of fleet work a blueprint per task class,** with deterministic and agent nodes
   and a fixed iteration bound. Basis: high for the pattern [4]; the two-round bound is one
   publisher's judgment. Feeds: architecture spine; the Studio's Routines module.
3. **Keep human review on every change until an outcome ledger exists,** then relax per task
   class on measured record. Basis: medium; inferred from the contrast in [4][5][6], which no
   source states directly. Feeds: requirements; the open decision on automatic merging.
4. **Record outcomes per work item** (merged without edits, CI rounds, review findings, reverts,
   interventions, cost) joined to the configuration in effect. Basis: high [1][2]. Feeds:
   requirements; the Studio's Evals and Proposals pages.
5. **Add an agent-filed friction report** as an always-on skill with a triage view. Basis: high,
   one publisher [2]. Feeds: requirements; the Studio's Home attention queue.
6. **Prefer budget tiers and nudges to hard caps for interactive use, and hard limits for
   unattended runs.** Basis: medium; the first half is [1], the second is this run's inference
   from [4]. Feeds: requirements; the cost stance.
7. **Treat local isolation as the first feasibility question.** Basis: high that the problem is
   real [4]; no source shows a solution on a developer machine. Feeds: a spike before the epic.

## Open questions

- May any task class merge without a human, and on what record? Needs an owner decision.
- Does the existing sandbox contain an unattended agent well enough to drop confirmation prompts?
  Needs a spike with a pre-registered protocol.
- Do hooks fire in the sessions a scheduler launches? Needs a spike; earlier headless runs here
  showed gaps.
- How is subscription quota read and reserved across concurrent sessions [9]? Needs the vendor
  documentation read directly; the claim is unverified.
- Is an outcome sample from one maintainer large enough to judge a protocol change? Needs a power
  estimate from the replay harness.
- What are Uber's four layers and six cost terms exactly? Needs the figures read [1].
- What does Uber's identity post specify [7], and StrongDM's holdout practice [8]? Needs both read.

## Source appendix

| # | Supports | Publisher | Pub date | Accessed | Confidence |
|---|---|---|---|---|---|
| [1] | Managed agents, outcome metrics, cost levers, spend tiers, context graph | [Uber Engineering](https://www.uber.com/us/en/blog/efficient-software-factory/) | 2026-08-27 | 2026-11-30 | high |
| [2] | Skill spec, eval mix, ablation, friction reports, configuration layers | [Uber Engineering](https://www.uber.com/us/en/blog/optimizing-ubers-agent-skills/) | 2026-11-23 | 2026-11-30 | high |
| [3] | Registry record, intent enforcement, shadow mode, provenance | [Uber Engineering](https://www.uber.com/us/en/blog/securing-ai-agents/) | 2026-11-06 | 2026-11-30 | high |
| [4] | Blueprints, isolation, scoped rules, two CI rounds | [Stripe](https://stripe.dev/blog/minions-stripes-one-shot-end-to-end-coding-agents-part-2) | 2026-02-19 | 2026-11-30 | high |
| [5] | Knowledge layout, enforced architecture, human role, cleanup | [OpenAI](https://openai.com/index/harness-engineering/) | 2026-02-11 | 2026-11-30 | high |
| [6] | Failure ranking, verifiers, judge, narrow agent | [Spotify Engineering](https://engineering.atspotify.com/2025/12/feedback-loops-background-coding-agents-part-3) | 2025-12-09 | 2026-11-30 | high |
| [7] | Per-hop tokens and actor chain (not read) | [Uber Engineering](https://www.uber.com/us/en/blog/solving-the-agent-identity-crisis/) | 2026-05-21 | 2026-11-28 | low |
| [8] | Holdout scenarios (not read) | [Simon Willison](https://simonwillison.net/2026/feb/7/software-factory/) | 2026-02-07 | 2026-11-28 | low |
| [9] | Agent teams and per-session quota (not read) | [Anthropic](https://code.claude.com/docs/en/agent-teams) | 2026-11-28 | 2026-11-28 | low |

## Staleness map

Windows from the technical pack: version and compatibility one month, scale numbers six months,
patterns two years. Computed with `recon_kit.py staleness`.

| Claim class | Sources | Re-check by |
|---|---|---|
| Version and compatibility | [9] | 2026-12-28 |
| Scale numbers | [1] | 2027-02-27 |
| Patterns | [6] | 2027-12-09 |
| Patterns | [4][5] | 2028-02 |
| Patterns | [1][2][3] | 2028-08 to 2028-11 |

The earliest re-check is 2026-12-28, for the vendor's agent-team and quota behaviour, which is
also unverified. This field moves monthly; the pattern windows are the pack's, and a design that
leans on one publisher's pattern should re-read it sooner.
