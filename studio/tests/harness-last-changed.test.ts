import assert from "node:assert/strict";
import test from "node:test";

import type { PeriodRow, SettingRow } from "../src/harness/model.ts";
import { ruleSettingRows } from "../src/pages/harness/rulesModel.ts";
import { withSwitchDates } from "../src/pages/harness/skillsModel.ts";
import type { RuleHealth } from "../src/reports/rules/model.ts";
import type { SelectionReport } from "../src/selection/model.ts";

// Hand-typed in the shape `citizen harness periods --surface rules --json` prints; no generator.
function row(item: string, setting: string, start: string, end: string | null): PeriodRow {
  return {
    item_id: item, item_label: item, setting_label: setting, period: { start, end },
    status: end ? "measured" : "measuring", window_days: 7, metrics: {},
  };
}

const START = "2026-12-01T00:00:00Z";
const SWITCHED = "2026-12-20T00:00:00Z";
const BASELINE = "2026-12-31T00:00:00Z";
// `moved` was switched off, then a baseline kept it; `kept` only ever had the baseline; `back`
// was switched off and on again.
const PERIODS = [
  row("moved", "on", START, SWITCHED), row("moved", "off", SWITCHED, BASELINE), row("moved", "off", BASELINE, null),
  row("kept", "on", START, BASELINE), row("kept", "on", BASELINE, null),
  row("back", "on", START, "2026-12-10T00:00:00Z"), row("back", "off", "2026-12-10T00:00:00Z", SWITCHED), row("back", "on", SWITCHED, null),
];
const ITEMS = ["moved", "kept", "back"];

test("a baseline that keeps a rule's setting is not when the rule last changed", () => {
  const selection = {
    groups: [{ kind: "rules", rows: ITEMS.map((unit) => ({ unit, value: "on", source: "user", saved: true, overridden: [] })) }],
  } as unknown as SelectionReport;
  const rows = ruleSettingRows(selection, { rows: [] } as unknown as RuleHealth, PERIODS);
  assert.deepEqual(rows.map((item) => [item.item_id, item.last_changed, item.last_change_note]),
    [["moved", SWITCHED, "now off"], ["kept", null, undefined], ["back", SWITCHED, "now on"]]);
});

test("a baseline that keeps a skill's setting is not when the skill last changed", () => {
  const skills: SettingRow[] = ITEMS.map((item) => ({
    item_id: item, item_label: item, values: {}, last_changed: null, last_change_note: "Default selection",
  }));
  const [moved, kept, back] = withSwitchDates(skills, PERIODS);
  assert.deepEqual([moved.last_changed, moved.last_change_note], [SWITCHED, "Switched to Off"]);
  assert.equal(kept, skills[1], "a skill only a baseline touched keeps its row");
  assert.equal(back.last_changed, SWITCHED);
});
