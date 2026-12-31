import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";
import { createElement as h } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { MantineProvider } from "@mantine/core";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { MemoryRouter, Route, Routes } from "react-router-dom";

import { routinesQuery } from "../src/routines/api.ts";
import { clearedAfter, typedFor, type RoutineStatus, type RoutinesListing } from "../src/routines/model.ts";
import { RoutinesPage } from "../src/routines/RoutinesPage.tsx";

// Hand-typed in the shape `GET /api/routines` answers with, trimmed from `routines.test.ts`.
const AUDIT: RoutineStatus = {
  name: "rule-adherence", title: "Rule adherence audit", description: "Reads the transcripts written since the last run.",
  command: "citizen studio routine run rule-adherence --json", installed: false,
  schedule: { interval_seconds: 86400, label: "Daily" }, last_run: null, outcome: "never", next_run: null, overdue: false,
};
const LISTING: RoutinesListing = { routines: [AUDIT], history: { "rule-adherence": [] } };

function page(client: QueryClient): string {
  return renderToStaticMarkup(h(MantineProvider, {}, h(QueryClientProvider, { client },
    h(MemoryRouter, { initialEntries: ["/routines"] }, h(Routes, {}, h(Route, { path: "/routines", element: h(RoutinesPage) }))))));
}

function failedQuery(client: QueryClient, data?: RoutinesListing): void {
  const query = client.getQueryCache().build(client, { queryKey: routinesQuery.queryKey });
  query.setState({
    ...query.state, data, dataUpdatedAt: data ? Date.now() : 0, status: "error", fetchStatus: "idle",
    error: new Error("The Studio server stopped answering."), errorUpdatedAt: Date.now(),
  });
}

test("a confirmation is held for the routine it was typed for", () => {
  const typedForB = { routine: "hook-liveness", value: "hook-liveness" };
  assert.equal(typedFor(typedForB, "hook-liveness"), "hook-liveness");
  assert.equal(typedFor(typedForB, "rule-adherence"), "", "another routine's field starts empty");
  assert.deepEqual(clearedAfter(typedForB, "rule-adherence"), typedForB,
    "a finished change for one routine leaves the name typed for another");
  assert.deepEqual(clearedAfter({ routine: "rule-adherence", value: "rule-adherence" }, "rule-adherence"),
    { routine: "rule-adherence", value: "" }, "the submitted routine's confirmation is cleared");
  const source = readFileSync(new URL("../src/routines/RoutinesPage.tsx", import.meta.url), "utf8");
  assert.match(source, /setConfirmation\(\(current\) => clearedAfter\(current, routine\.name\)\)/,
    "a finished change clears only the routine it was submitted for");
});

test("a failed re-read keeps the listing shown, names the error and offers a retry", () => {
  const client = new QueryClient({ defaultOptions: { queries: { staleTime: Infinity, retry: false } } });
  failedQuery(client, LISTING);
  const html = page(client);
  assert.match(html, /data-selected="rule-adherence"/, "the cached listing is still shown");
  assert.match(html, /data-refresh-error="yes"/);
  assert.ok(html.includes("Routines could not be refreshed") && html.includes("The Studio server stopped answering."));
  assert.ok(html.includes("Try again"));
  assert.ok(!html.includes("Routines could not be read"), "no full-page error while data exists");
});

test("a first read that fails still shows the full-page error", () => {
  const client = new QueryClient({ defaultOptions: { queries: { staleTime: Infinity, retry: false, retryOnMount: false } } });
  failedQuery(client);
  const html = page(client);
  assert.ok(html.includes("Routines could not be read"));
  assert.ok(!html.includes("data-selected"));
});
