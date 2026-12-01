import assert from "node:assert/strict";
import test from "node:test";

import { draftTestErrorMessage } from "../src/configure/draftTestModel.ts";
import { failureMessage, withEngineReason } from "../src/experiments/replay/model.ts";

// The error configure/draftTestApi.ts throws for a 400 the server sends as
// `{"error": "replay_budget_over_cap", "reason": "..."}`: the code is the message, the reason beside it.
function refusal(): Error {
  return Object.assign(new Error("replay_budget_over_cap"),
    { reason: "The per-run budget of $30 is over the spend cap of $25 by $5." });
}

test("a draft test over its cap says which limit was exceeded and by how much", () => {
  const error = refusal();
  assert.equal(withEngineReason(draftTestErrorMessage(error.message), error),
    "The draft test was refused: lower the per-run budget or raise the whole test cap. " +
    "The per-run budget of $30 is over the spend cap of $25 by $5.");
});

test("the replay form gives the same refusal its figures, not as the engine's words", () => {
  assert.equal(failureMessage(refusal(), "fallback"),
    "The replay was refused: lower the per-run budget or raise the spend cap. " +
    "The per-run budget of $30 is over the spend cap of $25 by $5.");
});
