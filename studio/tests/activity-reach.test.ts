import assert from "node:assert/strict";
import test from "node:test";
import { MantineProvider } from "@mantine/core";
import { createElement as h } from "react";
import { renderToStaticMarkup } from "react-dom/server";

import { loadActivity } from "../src/activity/api.ts";
import {
  EMPTY_FILTERS, EMPTY_REACH, endOfList, hasReach, mergeSources, reachError, type ActivitySource,
} from "../src/activity/model.ts";
import { ReachForm } from "../src/activity/ReachForm.tsx";
import { loadSafetyLog, safetyQuery, safetyQueryFor } from "../src/pages/harness/HooksPage.tsx";
import { safetyNote, type SafetyPage } from "../src/pages/harness/hooksModel.ts";

const REACH = { since: "2026-10-01", until: "2026-10-02", search: "rm -rf" };
const PAGE: SafetyPage = { entries: [], complete: true, oldest: "2026-09-01T08:00:00Z", end: "oldest", problem: "" };

/** Every `/api/activity` body sent while `body` runs, each answered by `answer`. */
async function withActivity(answer: (sent: Record<string, unknown>) => object, body: () => Promise<void>) {
  const sent: Record<string, unknown>[] = [];
  const original = globalThis.fetch;
  globalThis.fetch = (async (input: string | URL | Request, init?: RequestInit) => {
    if (String(input) === "/api/session") return new Response(JSON.stringify({ csrf_token: "t" }), { status: 200 });
    const request = JSON.parse(String(init?.body)) as Record<string, unknown>;
    sent.push(request);
    return new Response(JSON.stringify(answer(request)), { status: 200 });
  }) as typeof fetch;
  try { await body(); } finally { globalThis.fetch = original; }
  return sent;
}

test("the dates and the command search are sent with every activity request", async () => {
  const sent = await withActivity(() => ({ entries: [], sources: [], next_cursor: "", oldest: "" }), async () => {
    await loadActivity({ ...EMPTY_FILTERS, ...REACH });
    await loadSafetyLog(REACH);
  });
  assert.equal(sent.length, 4);
  for (const request of sent) {
    assert.deepEqual({ since: request.since, until: request.until, search: request.search }, REACH);
  }
});

test("the Safety log says when older actions remain and when the log could not be read", async () => {
  await withActivity(({ outcome }) => ({
    entries: [], oldest: PAGE.oldest, next_cursor: outcome === "warn" ? "v1:9" : "",
    sources: [{ id: "decision-log", status: outcome === "warn" ? "failed" : "partial", message: `${outcome} message` }],
  }), async () => {
    const page = await loadSafetyLog();
    assert.equal(page.complete, false);
    assert.equal(page.oldest, PAGE.oldest);
    assert.equal(page.problem, "warn message", "a failure outranks a partial read");
  });
  const more = safetyNote({ ...PAGE, complete: false }, EMPTY_REACH);
  assert.match(more, /Older ones remain: load them in the list below/, "a day of over 50 can still be paged");
  assert.equal(safetyNote({ ...PAGE, end: "", problem: "Ledger unreadable." }, EMPTY_REACH), "Ledger unreadable.");
  assert.equal(safetyNote({ ...PAGE, complete: false, problem: "1 malformed row skipped." }, EMPTY_REACH),
    `1 malformed row skipped. ${more}`, "a read problem never hides what remains");
  assert.match(safetyNote(PAGE, EMPTY_REACH), /oldest decision kept in the log, from 2026-09-01\./);
  assert.match(safetyNote({ ...PAGE, end: "since" }, REACH), /Read back to 2026-10-01/);
  assert.match(safetyNote(PAGE, REACH), /oldest decision kept/, "a From before the log names the log's own start");
});

test("the Activity list names the oldest decision only once nothing older is left", () => {
  const page = { next_cursor: "", oldest: PAGE.oldest, end: "oldest" as const, filters: EMPTY_FILTERS };
  assert.equal(endOfList({ ...page, next_cursor: "v1:20" }), "");
  assert.match(endOfList(page), /Reached the oldest decision kept in the log, from 2026-09-01\./);
  assert.match(endOfList({ ...page, end: "since", filters: { ...EMPTY_FILTERS, ...REACH } }), /Read back to 2026-10-01/);
  assert.match(endOfList({ ...page, filters: { ...EMPTY_FILTERS, ...REACH } }), /Reached the oldest/);
  assert.equal(endOfList({ ...page, end: "" }), "", "a scan that failed claims nothing");
});

test("a healthy source's message follows the newest page loaded", () => {
  const source = (status: ActivitySource["status"], message: string): ActivitySource[] => [{ id: "decision-log", status, message }];
  assert.equal(mergeSources(source("current", "limit reached"), source("current", "oldest row"))[0].message, "oldest row");
  assert.equal(mergeSources(source("partial", "2 malformed"), source("current", "oldest row"))[0].message, "2 malformed");
});

test("the form names the oldest day and refuses dates in the wrong order", () => {
  const render = (reach = EMPTY_REACH) => renderToStaticMarkup(h(MantineProvider, {},
    h(ReachForm, { reach, oldest: PAGE.oldest, onReach: () => undefined })));
  assert.match(render(), /The log goes back to 2026-09-01\./);
  assert.doesNotMatch(render(), /Clear dates and search/);
  assert.match(render(REACH), /Clear dates and search/);
  assert.match(render({ ...REACH, until: "2026-09-30" }), /From must not be after To\./);
  assert.equal(reachError(REACH), "");
  assert.equal(hasReach({ ...EMPTY_REACH, search: "  " }), false);
  assert.notDeepEqual(safetyQueryFor(REACH).queryKey, safetyQuery.queryKey, "each reach is its own query");
});
