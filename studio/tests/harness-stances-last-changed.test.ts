import assert from "node:assert/strict";
import test from "node:test";

import type { PeriodRow } from "../src/harness/model.ts";
import { lastChanges } from "../src/pages/harness/stancesModel.ts";

// Hand-typed in the shape `citizen harness periods --surface stances --json` prints; no generator.
function row(item: string, setting: string, start: string, end: string | null, extra: Partial<PeriodRow> = {}): PeriodRow {
  return {
    item_id: item, item_label: item, setting_label: setting, period: { start, end }, status: "measured",
    window_days: 7, metrics: {}, evals_href: "/evals", ...extra,
  } as PeriodRow;
}

const BASELINE = "2026-12-31T00:00:00Z";

test("a baseline that keeps the variant is not when the stance last changed", () => {
  const rows = [
    row("voice", "concise", "2026-12-01T00:00:00Z", "2026-12-20T00:00:00Z"),
    row("voice", "scannable", "2026-12-20T00:00:00Z", BASELINE),
    row("voice", "scannable", BASELINE, null, { status: "measuring", measuring_day: 1 }),
    row("testing", "required", "2026-12-01T00:00:00Z", BASELINE),
    row("testing", "required", BASELINE, null, { status: "measuring", measuring_day: 1 }),
  ];
  assert.deepEqual(lastChanges(rows), { voice: { at: "2026-12-20T00:00:00Z", note: "variant" } });
});

test("a variant switched away and back counts its return as the last change", () => {
  const rows = [
    row("voice", "concise", "2026-12-01T00:00:00Z", "2026-12-10T00:00:00Z"),
    row("voice", "scannable", "2026-12-10T00:00:00Z", "2026-12-20T00:00:00Z"),
    row("voice", "concise", "2026-12-20T00:00:00Z", null),
  ];
  assert.equal(lastChanges(rows).voice.at, "2026-12-20T00:00:00Z");
});
