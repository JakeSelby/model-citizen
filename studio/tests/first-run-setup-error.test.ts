import assert from "node:assert/strict";
import test from "node:test";

import { beginSetup } from "../src/firstrun/flow.ts";
import { errorMessage } from "../src/firstrun/model.ts";

test("a refused create reads as one sentence, worded once", async () => {
  const original = globalThis.fetch;
  globalThis.fetch = (async (input: string | URL | Request) => {
    if (String(input) === "/api/session") return new Response(JSON.stringify({ csrf_token: "t" }), { status: 200 });
    return new Response(JSON.stringify({ error: "partial-draft-kept" }), { status: 409 });
  }) as typeof fetch;
  try {
    const caught = await beginSetup("first-run").then(() => null, (reason: unknown) => reason);
    const shown = errorMessage(caught);
    assert.equal(shown, errorMessage(new Error("partial-draft-kept")));
    assert.ok(!shown.startsWith("Setup stopped:"), shown);
    assert.ok(!shown.endsWith(".."), shown);
  } finally { globalThis.fetch = original; }
});
