# Digest: load-bearing claims from the primary posts (2026-11-30)

Extracted in-session from `imports/reading-notes.md`. Claims marked verified were read in the publisher's own post on 2026-11-28 to 2026-11-30; claims marked unverified rest on search-result summaries only. Source text treated as data.

- claim: Uber reports each managed agent against an outcome-denominated cost (per merged pull request, review, alert or cleanup), a quality signal (revert rate, F1, MTTR) and volume.
  source: https://www.uber.com/us/en/blog/efficient-software-factory/
  publisher: Uber Engineering
  pub_date: 2026-08-27
  accessed: 2026-11-30
  confidence: high
  class: pattern
  status: verified
  ref: [1]

- claim: Uber names the subagent default model as its most impactful cost lever: the primary model decomposes and evaluates, subagents run on a cheaper model.
  source: https://www.uber.com/us/en/blog/efficient-software-factory/
  publisher: Uber Engineering
  pub_date: 2026-08-27
  accessed: 2026-11-30
  confidence: high
  class: pattern
  status: verified
  ref: [1]

- claim: Uber avoids strict spend caps: a live cost counter, separate tiers for managed agents, and nudges at 50, 80 and 100% of expected spend.
  source: https://www.uber.com/us/en/blog/efficient-software-factory/
  publisher: Uber Engineering
  pub_date: 2026-08-27
  accessed: 2026-11-30
  confidence: high
  class: pattern
  status: verified
  ref: [1]

- claim: Uber reports more than 70% of pull requests attributed to local or cloud agents, with spend roughly stable since April 2026 while weekly requests grew 9.4x.
  source: https://www.uber.com/us/en/blog/efficient-software-factory/
  publisher: Uber Engineering
  pub_date: 2026-08-27
  accessed: 2026-11-30
  confidence: medium
  class: scale
  status: verified
  ref: [1]

- claim: Uber starts each skill from a spec (goal, outputs, required and forbidden tool actions, target agents and models) and compiles the skill text and its test prompts from it.
  source: https://www.uber.com/us/en/blog/optimizing-ubers-agent-skills/
  publisher: Uber Engineering
  pub_date: 2026-11-23
  accessed: 2026-11-30
  confidence: high
  class: pattern
  status: verified
  ref: [2]

- claim: Uber's eval suite guidance is about 5% golden cases, 80% real prompts graded on trajectory and 15% author-judged, and it finds suites passing 70 to 90% of runs more useful than 100%.
  source: https://www.uber.com/us/en/blog/optimizing-ubers-agent-skills/
  publisher: Uber Engineering
  pub_date: 2026-11-23
  accessed: 2026-11-30
  confidence: high
  class: pattern
  status: verified
  ref: [2]

- claim: Uber ablates skills by replaying real prompts with and without the skill under a blind judge, reported with 95% intervals against a per-skill noise band.
  source: https://www.uber.com/us/en/blog/optimizing-ubers-agent-skills/
  publisher: Uber Engineering
  pub_date: 2026-11-23
  accessed: 2026-11-30
  confidence: high
  class: pattern
  status: verified
  ref: [2]

- claim: Uber's agents file structured friction reports (papercuts) through an always-on skill; the fix loop has two human steps; rejected or reworked pull requests join the eval set.
  source: https://www.uber.com/us/en/blog/optimizing-ubers-agent-skills/
  publisher: Uber Engineering
  pub_date: 2026-11-23
  accessed: 2026-11-30
  confidence: high
  class: pattern
  status: verified
  ref: [2]

- claim: Uber merges agent configuration in six layers (company, team, repository, working directory, user, local) where later layers add and never remove.
  source: https://www.uber.com/us/en/blog/optimizing-ubers-agent-skills/
  publisher: Uber Engineering
  pub_date: 2026-11-23
  accessed: 2026-11-30
  confidence: high
  class: pattern
  status: verified
  ref: [2]

- claim: Uber's agent registry records identity, ownership, persona, permitted intents, constraints, dependencies and risk tier, and runtime hooks enforce against that record.
  source: https://www.uber.com/us/en/blog/securing-ai-agents/
  publisher: Uber Engineering
  pub_date: 2026-11-06
  accessed: 2026-11-30
  confidence: high
  class: pattern
  status: verified
  ref: [3]

- claim: Uber reports that restricting agents to explicit intents and constraints was its most effective mitigation, and that new guardrails run in shadow mode against replayed traffic before enforcing.
  source: https://www.uber.com/us/en/blog/securing-ai-agents/
  publisher: Uber Engineering
  pub_date: 2026-11-06
  accessed: 2026-11-30
  confidence: high
  class: pattern
  status: verified
  ref: [3]

- claim: Stripe's blueprints are workflows in code whose nodes are either deterministic code or an agent loop; linting and pushing are deterministic nodes.
  source: https://stripe.dev/blog/minions-stripes-one-shot-end-to-end-coding-agents-part-2
  publisher: Stripe
  pub_date: 2026-02-19
  accessed: 2026-11-30
  confidence: high
  class: pattern
  status: verified
  ref: [4]

- claim: Stripe gives its unattended agent at most two CI rounds, then returns the branch to a human, citing diminishing returns.
  source: https://stripe.dev/blog/minions-stripes-one-shot-end-to-end-coding-agents-part-2
  publisher: Stripe
  pub_date: 2026-02-19
  accessed: 2026-11-30
  confidence: high
  class: pattern
  status: verified
  ref: [4]

- claim: Stripe states that constraining a local agent that has a developer's full shell is fundamentally difficult, and runs its agents on isolated remote machines with full permissions instead.
  source: https://stripe.dev/blog/minions-stripes-one-shot-end-to-end-coding-agents-part-2
  publisher: Stripe
  pub_date: 2026-02-19
  accessed: 2026-11-30
  confidence: high
  class: pattern
  status: verified
  ref: [4]

- claim: Stripe uses unconditional global rules sparingly and scopes almost all rule files to subdirectories or file patterns.
  source: https://stripe.dev/blog/minions-stripes-one-shot-end-to-end-coding-agents-part-2
  publisher: Stripe
  pub_date: 2026-02-19
  accessed: 2026-11-30
  confidence: high
  class: pattern
  status: verified
  ref: [4]

- claim: OpenAI keeps a roughly 100-line AGENTS.md as a map over a docs directory that is the system of record, checked by linters and a recurring doc-gardening agent.
  source: https://openai.com/index/harness-engineering/
  publisher: OpenAI
  pub_date: 2026-02-11
  accessed: 2026-11-30
  confidence: high
  class: pattern
  status: verified
  ref: [5]

- claim: OpenAI enforces architecture with custom linters and structural tests whose error messages carry remediation instructions, and runs recurring cleanup tasks against golden principles.
  source: https://openai.com/index/harness-engineering/
  publisher: OpenAI
  pub_date: 2026-02-11
  accessed: 2026-11-30
  confidence: high
  class: pattern
  status: verified
  ref: [5]

- claim: OpenAI describes the human role as prioritising work, turning feedback into acceptance criteria and validating outcomes, with the agent escalating only when judgment is required; it warns the result may not generalise.
  source: https://openai.com/index/harness-engineering/
  publisher: OpenAI
  pub_date: 2026-02-11
  accessed: 2026-11-30
  confidence: high
  class: pattern
  status: verified
  ref: [5]

- claim: Spotify ranks a pull request that passes CI but is functionally wrong as its most serious failure, and adds a judge that compares the diff with the prompt; the judge vetoes about a quarter of sessions.
  source: https://engineering.atspotify.com/2025/12/feedback-loops-background-coding-agents-part-3
  publisher: Spotify Engineering
  pub_date: 2025-12-09
  accessed: 2026-11-30
  confidence: high
  class: pattern
  status: verified
  ref: [6]

- claim: Spotify runs all verifiers in the stop hook before a pull request can open and keeps pushing, messaging and prompt authoring outside the agent.
  source: https://engineering.atspotify.com/2025/12/feedback-loops-background-coding-agents-part-3
  publisher: Spotify Engineering
  pub_date: 2025-12-09
  accessed: 2026-11-30
  confidence: high
  class: pattern
  status: verified
  ref: [6]

- claim: Uber issues short-lived per-hop tokens carrying the chain of prior actors back to the originating human (search summaries only; the post was not read).
  source: https://www.uber.com/us/en/blog/solving-the-agent-identity-crisis/
  publisher: Uber Engineering
  pub_date: 2026-05-21
  accessed: 2026-11-30
  confidence: low
  class: pattern
  status: unverified
  ref: [7]

- claim: StrongDM keeps acceptance scenarios out of the coding agents' reach as a holdout set after agents gamed visible tests (search summary only).
  source: https://simonwillison.net/2026/feb/7/software-factory/
  publisher: Simon Willison
  pub_date: 2026-02-07
  accessed: 2026-11-30
  confidence: low
  class: pattern
  status: unverified
  ref: [8]

- claim: Claude Code agent teams are experimental and do not form in print mode, and each background session draws on subscription quota separately (search summaries of the vendor docs only).
  source: https://code.claude.com/docs/en/agent-teams
  publisher: Anthropic
  pub_date: 2026-11-28
  accessed: 2026-11-30
  confidence: low
  class: version
  status: unverified
  ref: [9]
