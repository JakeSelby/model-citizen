import assert from "node:assert/strict";
import test from "node:test";

import { NEVER_INVOKED, leadFigures, type SkillSummary } from "../src/pages/harness/skillsModel.ts";

// Hand-typed in the shape `GET /api/harness/skills` answers with.
const SUMMARY: SkillSummary = {
  window_days: 30, sessions: 34, indexing: false, pending: 0,
  basis: "Observational: read from your own Claude Code transcripts on this machine.",
  skills: [
    { skill: "plan-authoring", loaded_sessions: 34, invoked_sessions: 6, invocations: 9, use: "invoked" },
    { skill: "sandbox", loaded_sessions: 34, invoked_sessions: 0, invocations: 0, use: NEVER_INVOKED },
    { skill: "retired-skill", loaded_sessions: 12, invoked_sessions: 0, invocations: 0, use: NEVER_INVOKED },
  ],
};

test("a loaded skill with no token entry leaves the token totals unknown instead of understated", () => {
  const figures = leadFigures(SUMMARY, new Map([["plan-authoring", 74], ["sandbox", 66]]));
  assert.equal(figures.neverTokens, undefined, "the never-invoked total is not shown short of a skill");
  assert.equal(figures.loadedTokens, undefined, "the loaded total is not shown short of a skill");
});

test("token totals are summed when every counted skill has an entry", () => {
  const figures = leadFigures(SUMMARY, new Map([["plan-authoring", 74], ["sandbox", 66], ["retired-skill", 10]]));
  assert.equal(figures.neverTokens, 76);
  assert.equal(figures.loadedTokens, 150);
});
