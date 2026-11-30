import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";
import { createElement as h } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { MantineProvider } from "@mantine/core";
import { MemoryRouter } from "react-router-dom";

import { BeforeAfterView, PreregisteredTable } from "../src/evals/EvalsPage.tsx";
import { codeSpans, type BeforeAfter, type Preregistrations } from "../src/evals/model.ts";
import { liveControl } from "../src/experiments/model.ts";

function wrap(node: ReturnType<typeof h>): string {
  return renderToStaticMarkup(h(MantineProvider, {}, h(MemoryRouter, {}, node)));
}

test("Pause updates shows only while the run is still running", () => {
  for (const status of ["queued", "admitted", "starting", "running", "cancel_requested"]) {
    assert.equal(liveControl(status, false), "pause", status);
  }
  for (const status of ["succeeded", "failed", "cancelled", "timed_out", "orphaned", "capped", "limited"]) {
    assert.equal(liveControl(status, false), null, status);
  }
  // Held updates can always be read back, even after the run ended.
  assert.equal(liveControl("running", true), "resume");
  assert.equal(liveControl("cancelled", true), "resume");
});

test("backtick-quoted spans split into code, and an unpaired backtick stays as written", () => {
  assert.deepEqual(codeSpans("Does `delegation-nudge` cut cost?"), [
    { code: false, text: "Does " }, { code: true, text: "delegation-nudge" }, { code: false, text: " cut cost?" },
  ]);
  assert.deepEqual(codeSpans("`a` and `b`"), [
    { code: true, text: "a" }, { code: false, text: " and " }, { code: true, text: "b" },
  ]);
  assert.deepEqual(codeSpans("one ` stray"), [{ code: false, text: "one ` stray" }]);
  assert.deepEqual(codeSpans(""), []);
});

test("a pre-registration question shows its quoted names as inline code, never as markup", () => {
  const data: Preregistrations = { schema_version: 1, directory: "benchmarks/preregistrations", items: [{
    path: "benchmarks/preregistrations/x.md", file: "x.md", title: "Nudge", date: null, status: null,
    question: "Does `delegation-nudge` beat `<b>bare</b>`?", deviations: 0, label: "pre-registered",
  }] };
  const html = wrap(h(PreregisteredTable, { data, lines: [] }));
  assert.ok(html.includes("Does <code>delegation-nudge</code> beat <code>&lt;b&gt;bare&lt;/b&gt;</code>?"), html);
  assert.ok(!html.includes("`"), "no literal backtick is shown");
});

test("before and after keeps whole words in its change column and heads the last column Difference", () => {
  const side = { setting: "advise", period: { start: "2026-09-22T12:00:00Z", end: "2026-10-02T12:00:00Z" }, status: "measured" as const, metrics: { sessions: 3 } };
  const data: BeforeAfter = {
    label: "observational", standard_label: "exploratory", note: "Observational.", schema_version: 1, days: 30,
    window_days: 7, surfaces: { rules: "ok" },
    boundaries: [{ id: "rules:cache-hygiene:2026-10-02T12:00:00Z", surface: "rules", item_id: "cache-hygiene",
      item_label: "cache-hygiene", at: "2026-10-02T12:00:00Z", source: "applies", from: "advise", to: "enforce",
      before: side, after: { ...side, setting: "enforce" }, changes: [{ key: "sessions", before: 3, after: 4, delta: 1 }],
      href: "/evals?tab=before-after&surface=rules&item=cache-hygiene" }],
  };
  const html = wrap(h(BeforeAfterView, { data }));
  const headings = [...html.matchAll(/<th[^>]*scope="col"[^>]*>([^<]*)<\/th>/g)].map((m) => m[1]);
  assert.deepEqual(headings, ["Change", "Metric", "Before", "After", "Difference"]);
  const changeCells = [...html.matchAll(/<th\b[^>]*>/g)].map((m) => m[0]).filter((tag) => /\bevals-change\b/.test(tag));
  assert.equal(changeCells.length, 2, "the change heading and each change cell carry the column class");
  assert.ok(changeCells.some((tag) => tag.includes('scope="rowgroup"')));
  const css = readFileSync(new URL("../src/evals/evals.css", import.meta.url), "utf8");
  assert.match(css, /\.evals-change \{ min-width: [^;]+rem/, "the column keeps a minimum width");
  assert.match(css, /\.evals-change p \{ overflow-wrap: normal; word-break: normal; \}/, "names never break mid-word");
});
