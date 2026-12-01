import assert from "node:assert/strict";
import test from "node:test";
import { MantineProvider } from "@mantine/core";
import { createElement as h } from "react";
import { renderToStaticMarkup } from "react-dom/server";

import { HealthSummary } from "../src/firstrun/FirstRunPage.tsx";
import { healthBadge } from "../src/firstrun/model.ts";
import type { Overview } from "../src/overview/model.ts";

const fixture: Overview = {
  schema_version: 1,
  generated_at: "2026-09-27T10:00:00Z",
  installed: { status: "current", version: "1.2.3" },
  release: { status: "current", version: "1.2.3", changelog_url: null },
  mode: { status: "current", value: "focused", source: "user" },
  doctor: { status: "current", message: null, checks: [] },
  drift: { status: "current", message: null, items: [], command: "citizen sync" },
  runs: { status: "current", message: null, items: [] },
  commands: { doctor: "citizen doctor", diff: "citizen diff", catalog: "citizen catalog", sync: "citizen sync" },
};

const attention = { id: "doctor-1", status: "attention" as const, message: "plugin missing", fix: null, fixes: [] };

function render(overview: Overview): string {
  return renderToStaticMarkup(h(MantineProvider, {}, h(HealthSummary, { overview })));
}

test("a doctor that failed to run is never shown as clear", () => {
  const failed: Overview = { ...fixture, doctor: { status: "failed", message: "Doctor checks are unavailable.", checks: [] } };
  assert.deepEqual(healthBadge(failed), { label: "Doctor checks unavailable", tone: "danger" });
  const html = render(failed);
  assert.ok(html.includes("Doctor checks unavailable"), html);
  assert.ok(!html.includes("Doctor checks clear"), html);
});

test("a successful doctor with nothing to review and no drift is clear", () => {
  assert.deepEqual(healthBadge(fixture), { label: "Doctor checks clear", tone: "success" });
});

test("drift items are counted as drift, not as doctor items", () => {
  const drifted: Overview = { ...fixture, drift: { ...fixture.drift, status: "drift", items: ["missing link", "stale copy"] } };
  assert.deepEqual(healthBadge(drifted), { label: "2 drift items to review", tone: "warning" });
  assert.ok(!render(drifted).includes("doctor item"));
  const both: Overview = { ...drifted, doctor: { status: "current", message: null, checks: [attention] } };
  assert.equal(healthBadge(both).label, "1 doctor item and 2 drift items to review");
  const doctorOnly: Overview = { ...fixture, doctor: { status: "current", message: null, checks: [attention, { ...attention, id: "doctor-2" }] } };
  assert.equal(healthBadge(doctorOnly).label, "2 doctor items to review");
});
