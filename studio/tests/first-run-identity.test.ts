import assert from "node:assert/strict";
import test from "node:test";

import { identityStart } from "../src/firstrun/flow.ts";

test("a field still at the example value starts empty and is sent for checking", () => {
  const start = identityStart({
    values: { "identity.name": "Your Name", "identity.role": "Runs the demo", "identity.timezone": "UTC" },
    example_identity: ["identity.name"],
  });
  assert.deepEqual(start.values, { "identity.name": "", "identity.role": "Runs the demo", "identity.timezone": "UTC" });
  assert.deepEqual(start.changes, { "identity.name": "" });
});

test("an identity already entered is shown as it is, with nothing to save", () => {
  const start = identityStart({ values: { "identity.name": "Casey" }, example_identity: [] });
  assert.deepEqual([start.values, start.changes], [{ "identity.name": "Casey" }, {}]);
});
