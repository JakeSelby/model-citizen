import assert from "node:assert/strict";
import test from "node:test";
import { createElement as h, type ReactNode } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { MantineProvider } from "@mantine/core";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { MemoryRouter } from "react-router-dom";

import { HarnessFrame, type DraftSelection } from "../src/harness/HarnessPage.tsx";
import type { HarnessTab, SettingRow } from "../src/harness/model.ts";
import { pendingLabel } from "../src/harness/SettingsTable.tsx";

// Hand-typed rows in the shape the Settings tab receives; no generator exists.
const SETTINGS: SettingRow[] = [
  { item_id: "voice", item_label: "Voice", values: { enabled: "on" }, options: { enabled: ["on", "off"] }, last_changed: null },
  { item_id: "cost", item_label: "Cost", values: { enabled: "on" }, options: { enabled: ["on", "off"] }, last_changed: null },
];

function frame(draft: DraftSelection, edits: Record<string, Record<string, string>>) {
  return HarnessFrame({
    title: "Rules", question: "Which rules hold?", itemNoun: "Rule", fields: [{ key: "enabled", heading: "Enabled" }],
    tab: "settings" as HarnessTab, onTabChange: () => undefined,
    periods: { state: "ready" as const, rows: [] }, settings: { state: "ready" as const, rows: SETTINGS }, edits,
    onEdit: () => undefined, onDiscard: () => undefined, onDraft: () => undefined, draft,
  });
}

function render(node: ReactNode): string {
  return renderToStaticMarkup(h(MantineProvider, {}, h(QueryClientProvider, { client: new QueryClient() },
    h(MemoryRouter, { initialEntries: ["/harness/rules?tab=settings"] }, node))));
}

function selection(value: string): DraftSelection {
  return { value, source: "rules", optional: true, onChange: () => undefined };
}

test("the save bar counts unsent changes until a draft is chosen, then changes in draft", () => {
  assert.equal(pendingLabel(1, false), "1 unsent change");
  assert.equal(pendingLabel(2, false), "2 unsent changes");
  assert.equal(pendingLabel(1, true), "1 change in draft");
  assert.equal(pendingLabel(3, true), "3 changes in draft");
});

test("with no draft chosen, one switched rule reads as unsent, not as in a draft that does not exist", () => {
  const one = render(frame(selection(""), { voice: { enabled: "off" } }));
  assert.match(one, /1 unsent change</);
  assert.doesNotMatch(one, /in draft</);
  const two = render(frame(selection(""), { voice: { enabled: "off" }, cost: { enabled: "off" } }));
  assert.match(two, /2 unsent changes</);
  const chosen = render(frame(selection("try-rules"), { voice: { enabled: "off" } }));
  assert.match(chosen, /1 change in draft</);
  assert.doesNotMatch(chosen, /unsent/);
});
