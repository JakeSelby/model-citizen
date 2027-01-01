import assert from "node:assert/strict";
import test from "node:test";
import { createElement as h } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { MantineProvider } from "@mantine/core";
import { MemoryRouter } from "react-router-dom";

import { BeforeAfterView } from "../src/evals/EvalsPage.tsx";
import { emptyPeriodText, type BeforeAfter, type Boundary, type Side } from "../src/evals/model.ts";

// Hand-typed in the shape `citizen evals before-after --json` prints; no generator exists.
const BEFORE: Side = {
  setting: "concise", period: { start: "2026-12-01T00:00:00Z", end: "2026-12-31T00:00:00Z" }, status: "measured",
  metrics: { sessions: 5, output_tokens: 13060 },
};
const AFTER: Side = {
  setting: "scannable", period: { start: "2026-12-31T00:00:00Z", end: null }, status: "measuring", measuring_day: 1,
  metrics: { sessions: 0, output_tokens: 0 }, no_sessions: true,
};
const BOUNDARY: Boundary = {
  id: "stances:voice:2026-12-31T00:00:00Z", surface: "stances", item_id: "voice", item_label: "Voice",
  at: "2026-12-31T00:00:00Z", source: "applies", from: "concise", to: "scannable", before: BEFORE, after: AFTER,
  changes: [
    { key: "output_tokens", before: 13060, after: 0, delta: null }, { key: "sessions", before: 5, after: 0, delta: null },
  ],
  href: "/evals",
};
const DATA: BeforeAfter = {
  label: "observational", standard_label: "exploratory", note: "Observational.", schema_version: 1, days: 30,
  window_days: 7, surfaces: { stances: "ok" }, boundaries: [BOUNDARY],
};

test("a period nobody ran in says so and shows neither its zeroes nor a difference", () => {
  const html = renderToStaticMarkup(h(MantineProvider, {}, h(MemoryRouter, {}, h(BeforeAfterView, { data: DATA }))));
  assert.match(html, /No sessions yet since the change\./);
  const cells = [...html.matchAll(/<td[^>]*harness-num[^>]*>([^<]*)<\/td>/g)].map((match) => match[1]);
  assert.deepEqual(cells, ["13060", "–", "–", "5", "–", "–"]);
});

test("each empty side is named, and a finished one is not promised a session", () => {
  assert.equal(emptyPeriodText({ before: BEFORE, after: BEFORE }), "");
  assert.equal(emptyPeriodText({ before: { ...BEFORE, no_sessions: true }, after: BEFORE }), "No sessions in the period before.");
  assert.equal(emptyPeriodText({ before: BEFORE, after: { ...BEFORE, no_sessions: true } }), "No sessions in the period after.");
});
