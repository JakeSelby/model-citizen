import assert from "node:assert/strict";
import test from "node:test";

import { EvalApiError } from "../src/experiments/evals/api.ts";
import { evalTierRefusal } from "../src/experiments/evals/model.ts";
import { runDetailError } from "../src/experiments/history/model.ts";
import { PRESENCE_REFUSED } from "../src/experiments/model.ts";
import { nativeRefusalMessage } from "../src/experiments/native-acceptance/model.ts";
import { failureMessage } from "../src/experiments/replay/model.ts";

const presence = () => new Error("person_confirmation_required");

test("a refused presence check reads as a sentence on every paid form", () => {
  assert.equal(failureMessage(presence(), "fallback"), PRESENCE_REFUSED);
  assert.equal(nativeRefusalMessage(presence(), "fallback"), PRESENCE_REFUSED);
  assert.equal(evalTierRefusal(new EvalApiError("person_confirmation_required", 403), "fallback"), PRESENCE_REFUSED);
  assert.match(PRESENCE_REFUSED, /confirm at the Mac/);
});

test("a tier refusal shows the server's reason, or a sentence for the bare code", () => {
  const reasoned = new EvalApiError("invalid_request", 400, "The per-run cap of $5 is over the spend cap of $1 by $4: lower the per-run cap or raise the spend cap.");
  assert.equal(evalTierRefusal(reasoned, "fallback"), reasoned.reason);
  const bare = evalTierRefusal(new EvalApiError("invalid_request", 400), "fallback");
  assert.ok(!bare.includes("invalid_request") && bare.startsWith("The request was refused"));
  assert.equal(evalTierRefusal(new EvalApiError("eval_target_changed", 409), "fallback"), "eval_target_changed",
    "a code with no sentence yet is shown as it is");
  assert.equal(evalTierRefusal("not an error", "Preview failed."), "Preview failed.");
});

test("an unknown run says it is not in the history and where to look", () => {
  const text = runDetailError(new Error("run_not_found"), "Run unavailable.");
  assert.ok(!text.includes("run_not_found"));
  assert.match(text, /No run with this ID is in the run history/);
  assert.equal(runDetailError(new Error("Request failed (500)."), "x"), "Request failed (500).");
});
