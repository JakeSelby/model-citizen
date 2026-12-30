# Reading notes: six primary posts on running coding agents unattended (read 2026-11-28 to 2026-11-30)

Session-authored notes from one Claude Code session that fetched each post over HTTPS and read the
extracted text in full. The post texts themselves are third-party copyright and are not copied
here; short quotations are marked. Figures in the posts are images and were not read, so anything
a post states only in a figure is absent from these notes. Source text was treated as data.

## Uber, "Running a Software Factory Efficiently at Uber Scale" (2026-08-27)

https://www.uber.com/us/en/blog/efficient-software-factory/

- More than 70% of pull requests are "attributed to local or cloud agents"; over 3,600 agent
  skills; more than 30K skill executions a day.
- A growing share of sessions are started by "managed agents": code review, self-healing CI
  failures, end-to-end pull requests with visual validation, on-call alert triage, bug debugging
  and code maintenance, "with human reviews/escalations".
- February to August 2026: weekly active users grew 7x and weekly agentic requests 9.4x while
  total spend "relatively stabilized since April". With the model held fixed, cost per 1,000
  requests fell almost 34% from its peak and cost per session 52% from its June peak.
- Agent usage is organised into four layers; "the higher the layer, the more control we have over
  cost, quality, and model selection". The layer names are in a figure and were not read.
- Spend is decomposed into six multiplying terms. The figure's alternative text lists users,
  sessions, turns, requests, tokens and price per token. The first two are grown; the middle three
  are where optimisation effort goes.
- Per managed agent, the tracked outcome metrics are an outcome-denominated cost (per merged pull
  request, review, alert or cleanup), a quality signal (revert rate, F1, MTTR) and volume.
- Model selection: build a benchmark from the agent's real work, run it on a harness that serves
  any model behind one interface, move to the Pareto-optimal model and keep moving.
- The subagent default model "has proven to be the most impactful lever": the primary model
  decomposes and evaluates, subagents run on a cheaper model with manual override.
- Defaults: compaction at 400K tokens even on 1M-window models; reasoning effort Medium.
- Prompt cache: interactive sessions moved to the one-hour entry because idle gaps passed five
  minutes; subagents keep five minutes.
- Tools: every tool call goes through one gateway covering more than 1,000 servers. Preloading
  100 tools cost about 50K to 70K tokens of schema, so tools are projected as shell commands and
  found by search. Batching tool calls in a script ("code mode") cut tokens by more than half in
  their five-query measurement.
- Context graph: 24 million nodes and 80 million edges over 30 internal systems. One example ran
  38 seconds grounded against 20 minutes, two subagents, three errors and a wrong answer ungrounded.
- Spend control avoids "strict caps": a live cost counter in the status line, one shared tier for
  interactive use and separate tiers for managed agents, nudges at 50, 80 and 100% of expected
  spend, and manager approval for a higher tier.
- A session analysis dashboard flags 16 anti-patterns with their cost and a remedy.
- Closing claim: moving workloads from interactive sessions into managed agents "grants complete
  control over model routing, execution harnesses, and operational spend".

## Uber, "How Uber Evals 1 Million Agent Skill Invocations a Month" (2026-11-23)

https://www.uber.com/us/en/blog/optimizing-ubers-agent-skills/

- A skill is one workflow in a directory with a `SKILL.md`. It loads in three stages: name and
  description always (about 100 tokens), the body when it runs (under 500 lines), scripts and
  references on demand.
- Skills live in one Git repository, in three tiers with rising expectations: domain (one peer
  approval and a CI check), core (platform team reviews every change), always-on (about 100).
- One command-line tool starts every agent and installs skills for it. Configuration merges in six
  layers: company, team or program, repository, working directory, user, local override. Later
  layers add and never remove.
- Usage telemetry comes from OpenTelemetry in hooks. Events record the skill, its version and
  whether the agent or the user invoked it, and "carry no prompt text and no file contents". Twelve
  measures are computed per skill.
- A skill starts from a spec: goal, outputs, required and forbidden tool actions, target agents and
  models. The skill text and its test prompts are compiled from the spec and recompiled when a
  model or agent changes.
- A skill linter has pass-or-fail checks: numbered single-objective steps with a way to verify
  each, a concrete command per step, an error-recovery table.
- Eval suite guidance: about 5% golden cases with fixed input, expected output and tool mocks; 80%
  real prompts graded on trajectory; 15% judged by the author. Evals run in three clean
  environments, which caught dependencies on the author's machine.
- "evals that pass 70%-90% of runs can be more useful than those that pass 100%."
- Ablation: replay real prompts with and without a skill, a blind judge picks the better answer,
  results are shown with 95% intervals against each skill's noise band. They also test removing
  words. In one warehouse-query skill, sessions without it made 13% more tool calls, had six times
  the tool errors and took 31% longer; the with-skill answer won 87% of comparisons.
- Cost per skill invocation is the difference between the session's running cost total before and
  after the call.
- Cost levers: scripts for steps that never vary; run the skill in a worker on a cheaper model
  with a bounded summary returned (one tracing skill fell 46% per invocation, a deployment skill
  showed no drop); run a script at load time (one skill fell 32%); move polling to a background
  agent.
- Skills and plugins may not ship a tool-server install file.
- Papercuts: an always-on skill lets any agent file a structured report (what it tried, expected,
  got, and what would fix it). Reports are grouped, triaged, root-caused, fixed, evaluated and
  approved; "A person acts at the two marked steps." Agents filed thousands in three months and
  hundreds were fixed.
- Human signals: when a maintenance pull request draws comments, iterations or rejection, that is
  used to improve the skill that produced it, and "The blocked pull requests become part of the
  eval set."
- Stated open problem: evaluating workflows that run rarely, matter a lot and are hard to judge.

## Uber, "Securing AI Agents: Lessons From Real-World Deployment" (2026-11-06)

https://www.uber.com/us/en/blog/securing-ai-agents/

- Three layers: provisioning-time validation, runtime enforcement, continuous assurance.
- A registry is "the authoritative record for an agent's identity, ownership, persona, permitted
  intents, constraints, dependencies, and risk tier", which together form a behavioural contract.
- An analysis tool derives intents from the agent's code, prompts, configuration and tool paths so
  declared behaviour can be compared with observed capability. Repository scanning finds
  unregistered agents and unauthorised tool endpoints.
- Runtime follows administration point, decision point and enforcement points. Hooks at agent and
  tool boundaries call the decision service and apply its verdict. An action can be denied even
  when the agent holds valid credentials, because it falls outside the agent's intent.
- Decisions use small specialised local models under a latency budget, run in parallel.
- New controls go through shadow mode, traffic replay and per-agent calibration to measure false
  blocks and false allows before enforcement.
- One execution trace connects agent actions, tool calls and guardrail decisions. Prompt and
  response content is included only when needed. Recorded interactions are replayed against
  candidate policies.
- Prompt provenance and evidence chaining tie a privileged action back to what the user asked.
- "The most effective mitigation we found was also the least glamorous: restricting agents to
  explicit intents and constraints".
- Uniform guardrails and static thresholds did not fit agents with different purposes and risk.

## Stripe, "Minions: Stripe's one-shot, end-to-end coding agents, Part 2" (2026-02-19)

https://stripe.dev/blog/minions-stripes-one-shot-end-to-end-coding-agents-part-2

- Over 1,300 merged pull requests a week are "completely minion-produced, human-reviewed".
- Unattended agents need an environment that is "parallelizable, predictable, and isolated". The
  post says this is hard on a developer's laptop: "it's fundamentally difficult to build local
  agents that have all the power of a developer's shell but are appropriately constrained."
- Agents run on the standard remote developer machine, ready in about ten seconds from a warm
  pool, in a QA environment without real user data, production services or arbitrary egress.
  Because the blast radius is one machine, the agent runs with full permissions and no
  confirmation prompts.
- Blueprints: "workflows defined in code that direct a minion run", where "a given node can run
  either deterministic code or an agent loop focused on a task". Agent nodes include "Implement
  task" and "Fix CI failures"; deterministic nodes include "Run configured linters" and "Push
  changes". Deterministic nodes save tokens and give the agent "a little less opportunity to get
  things wrong". Teams write their own blueprints, for example for migrations.
- Rules: unconditional global rules are used "very judiciously"; context comes "almost
  exclusively" from files scoped to subdirectories or file patterns, attached as the agent
  traverses. One rule format is synced across three agents.
- Tools: one central tool server of nearly 500 tools; each agent requests a small curated subset.
- Feedback: a subset of linters runs as a deterministic node and loops locally before a push. After
  the push, CI runs and autofixes apply; remaining failures go back to an agent node once. "After
  the second push and CI run, we send the branch back to its human operator". The stated reason is
  diminishing returns against tokens, compute and time.

## OpenAI, "Harness engineering: leveraging Codex in an agent-first world" (2026-02-11)

https://openai.com/index/harness-engineering/

- Five months, about a million lines, roughly 1,500 merged pull requests, three engineers growing
  to seven, no manually written code.
- When something failed the question was "what capability is missing, and how do we make it both
  legible and enforceable for the agent?"
- The application boots per worktree; the agent drives it through a browser protocol and queries
  an ephemeral per-worktree log, metric and trace stack. Single runs last upwards of six hours.
- "give Codex a map, not a 1,000-page instruction manual." One large instruction file failed
  because it crowds out the task, flattens priority, rots and cannot be checked mechanically.
- `AGENTS.md` is about 100 lines and a table of contents. `docs/` is the system of record: design
  docs with an index and verification status, active and completed execution plans, a technical
  debt tracker, generated schema docs, product specs, references, and files for design, frontend,
  plans, product sense, quality score, reliability and security.
- Linters and CI jobs check the knowledge base is current, cross-linked and structured. A
  recurring agent finds stale documentation and opens fix-up pull requests.
- Anything the agent cannot reach in context "effectively doesn't exist".
- Architecture: each domain has fixed layers with validated dependency directions, enforced by
  custom linters and structural tests. Lint error messages are written "to inject remediation
  instructions into agent context". "When documentation falls short, we promote the rule into code".
- Merge philosophy: minimal blocking gates and short-lived pull requests, because "corrections are
  cheap, and waiting is expensive". The post says this would be irresponsible at low throughput.
- Humans "prioritize work, translate user feedback into acceptance criteria, and validate outcomes".
- A single prompt can now reproduce a bug, record a video of it, fix it, record a second video,
  open a pull request, respond to feedback, repair build failures, "Escalate to a human only when
  judgment is required" and merge. The post warns this depends on the repository's structure and
  tooling and "should not be assumed to generalize".
- Entropy: the agent copies existing patterns, including poor ones. Manual cleanup took 20% of the
  week. It was replaced by "golden principles" in the repository and recurring background tasks
  that scan for deviations, update quality grades and open small refactoring pull requests.
- Unknown, by the post's own account: how architectural coherence holds over years.

## Spotify, "Background Coding Agents: Predictable Results Through Strong Feedback Loops (Honk, Part 3)" (2025-12-09)

https://engineering.atspotify.com/2025/12/feedback-loops-background-coding-agents-part-3

- Three failure modes in rising severity: no pull request; a pull request that fails CI; a pull
  request that passes CI and is functionally wrong. The third "erodes trust in our automation".
- Verifiers activate from the component's contents and are exposed through one abstract tool; the
  agent "doesn't know what the verification does and how". Verifiers parse output and return only
  the relevant errors.
- All relevant verifiers run before a pull request opens, in Claude Code through the stop hook. If
  one fails, no pull request opens.
- A judge model compares the diff with the original prompt. It "vetoes about a quarter" of
  sessions and "the agent is able to course correct half the time". The usual trigger is work
  outside the prompt. The post says the judge has no evals yet.
- The agent "is built to do one thing". Pushing code, messaging users and authoring prompts are
  handled by surrounding infrastructure. It runs in a container with few binaries and almost no
  access to other systems.
