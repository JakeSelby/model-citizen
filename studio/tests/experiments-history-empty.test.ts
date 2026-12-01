import assert from "node:assert/strict";
import test from "node:test";
import { createElement as h } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { MantineProvider } from "@mantine/core";

import { EvidenceState } from "../src/components/StudioKit.tsx";
import { emptyFilters, emptyHistory } from "../src/experiments/history/model.ts";

test("a filter that matches nothing names the filters, not an empty table", () => {
  const empty = emptyHistory({ ...emptyFilters, suite_id: "live-replay", status: "failed", min_cost_usd: 0.5 });
  assert.deepEqual(empty, {
    title: "No runs match these filters",
    detail: "No recorded run has suite live-replay, status failed, minimum cost $0.5. Clear a filter to see more.",
  });
  const html = renderToStaticMarkup(h(MantineProvider, {}, h(EvidenceState, { kind: "empty", title: empty.title }, empty.detail)));
  assert.match(html, /role="status"/);
  assert.ok(html.includes("No runs match these filters"));
});

test("with no filter set, an empty history says nothing is recorded yet", () => {
  assert.equal(emptyHistory(emptyFilters).title, "No runs recorded yet");
});
