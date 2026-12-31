import assert from "node:assert/strict";
import test from "node:test";

import { createDraft } from "../src/changes/api.ts";
import { createAndSelect } from "../src/changes/DraftPicker.tsx";
import { newDraftError, type ChangesDraft } from "../src/changes/model.ts";

test("a taken name created before the list loads reads as it does once the list is loaded", async () => {
  const original = globalThis.fetch;
  globalThis.fetch = (async (input: string | URL | Request) => {
    if (String(input) === "/api/session") return new Response(JSON.stringify({ csrf_token: "token-1" }), { status: 200 });
    // `POST /api/changes/drafts/create` refuses a name already taken with this body.
    return new Response(JSON.stringify({ error: "draft-exists" }), { status: 409 });
  }) as typeof fetch;
  const chosen: string[] = [];
  try {
    const unloaded: ChangesDraft[] = [];
    const refusal = await createAndSelect(" taken ", unloaded, (name) => createDraft(name, "changes"), (name) => chosen.push(name));
    const loaded = newDraftError("taken", [{ name: "taken" } as ChangesDraft]);
    assert.equal(refusal, loaded);
    assert.equal(refusal, "A draft named taken already exists; pick it instead.");
  } finally { globalThis.fetch = original; }
  assert.deepEqual(chosen, []);
});
