import assert from "node:assert/strict";
import test from "node:test";

import { discardDraft } from "../src/changes/api.ts";
import { discardWarning } from "../src/changes/DiscardDraft.tsx";
import type { ChangesDraft } from "../src/changes/model.ts";

async function answering<T>(status: number, answer: unknown, run: () => Promise<T>) {
  const calls: { url: string; init?: RequestInit }[] = [];
  const original = globalThis.fetch;
  globalThis.fetch = (async (input: string | URL | Request, init?: RequestInit) => {
    calls.push({ url: String(input), init });
    return String(input) === "/api/session"
      ? new Response(JSON.stringify({ csrf_token: "token-1" }), { status: 200 })
      : new Response(JSON.stringify(answer), { status });
  }) as typeof fetch;
  try {
    return { calls, result: await run().then((value) => ({ value, error: "" }), (error: Error) => ({ value: null, error: error.message })) };
  } finally {
    globalThis.fetch = original;
  }
}

test("discardDraft posts the name with the session's CSRF token", async () => {
  const answer = { discarded: "tuned", draft_id: "id-1", branch: "draft/tuned", kept: [] };
  const { calls, result } = await answering(200, answer, () => discardDraft("tuned"));
  assert.deepEqual(result.value, answer);
  assert.equal(calls[1].url, "/api/changes/drafts/discard");
  assert.equal((calls[1].init?.headers as Record<string, string>)["X-Studio-CSRF"], "token-1");
  assert.deepEqual(JSON.parse(String(calls[1].init?.body)), { draft: "tuned" });
});

test("a refused discard shows the CLI's reason, or its code when it gave none", async () => {
  const refused = await answering(409, { error: "discard-failed", reason: "refusing to discard draft" }, () => discardDraft("tuned"));
  assert.equal(refused.result.error, "refusing to discard draft");
  const bare = await answering(409, { error: "discard-timeout" }, () => discardDraft("tuned"));
  assert.equal(bare.result.error, "discard-timeout");
});

test("discarding an applied draft says what stays live", () => {
  assert.match(discardWarning({ status: "applied" } as ChangesDraft), /What it applied stays live/);
  assert.doesNotMatch(discardWarning({ status: "open" } as ChangesDraft), /live/);
});
