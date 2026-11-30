import assert from "node:assert/strict";
import test from "node:test";
import { QueryClient } from "@tanstack/react-query";

import { CHANGES_LIVE_TOPICS, draftsQuery, historyQuery, refreshChanges } from "../src/changes/api.ts";
import { updateTouchesTopics, type LiveUpdate } from "../src/live/model.ts";

function change(topics: string[]): LiveUpdate {
  return { kind: "change", instance_epoch: "e", sequence: 1, topics, paths: [] };
}

test("refreshing Changes marks both the drafts and the history stale", async () => {
  const queries = new QueryClient();
  queries.setQueryData(draftsQuery.queryKey, { schema_version: 1, drafts: [] });
  queries.setQueryData(historyQuery.queryKey, { schema_version: 1, entries: [] });
  assert.equal(queries.getQueryState(draftsQuery.queryKey)?.isInvalidated, false);
  await refreshChanges(queries);
  // A list read before a save or rollback elsewhere is read again when Changes next shows it.
  assert.equal(queries.getQueryState(draftsQuery.queryKey)?.isInvalidated, true);
  assert.equal(queries.getQueryState(historyQuery.queryKey)?.isInvalidated, true);
});

test("an apply or rollback's live update reaches Changes; a hook decision does not", () => {
  const topics = new Set(CHANGES_LIVE_TOPICS);
  // The topics the watcher raises when the live configuration file changes
  // (lib/harness_core/studio/live_updates.py, `_scan`).
  assert.equal(updateTouchesTopics(change(["configure", "library-index", "overview", "selection"]), topics), true);
  // The ledger's topics: every hook decision writes it, and the draft list must not reread for each.
  assert.equal(updateTouchesTopics(change(["activity", "overview", "reports"]), topics), false);
  // A gap or snapshot after a reconnect may hide either; it rereads.
  assert.equal(updateTouchesTopics({ ...change([]), kind: "gap" }, topics), true);
});
