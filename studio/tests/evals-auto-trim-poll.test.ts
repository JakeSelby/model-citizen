import assert from "node:assert/strict";
import test from "node:test";

import { autoTrimPoll, evalsQueries } from "../src/evals/api.ts";
import type { AutoTrim } from "../src/evals/model.ts";

// Only the fields the poll reads; the rest of `GET /api/evals/auto-trim` does not decide it.
function reading(state: AutoTrim["state"], indexing: boolean): AutoTrim {
  return { state, indexing, pending: indexing ? 3 : 0 } as AutoTrim;
}

test("the auto-trim reading is read again while the index is still reading, and not after", () => {
  const interval = evalsQueries.autoTrim().refetchInterval;
  assert.equal(interval({ state: { data: reading("indexing", true) } }), 2_000);
  assert.equal(interval({ state: { data: reading("ready", true) } }), 2_000, "partial figures still grow");
  assert.equal(interval({ state: { data: reading("ready", false) } }), false);
  assert.equal(interval({ state: { data: reading("empty", false) } }), false);
  assert.equal(autoTrimPoll(undefined), false, "nothing read yet is the query's first fetch, not a poll");
});
