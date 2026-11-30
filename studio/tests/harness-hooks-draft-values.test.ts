import assert from "node:assert/strict";
import test from "node:test";

import type { SelectionControls } from "../src/configure/api.ts";
import type { ConfigureSchema } from "../src/configure/model.ts";
import type { PeriodRow } from "../src/harness/model.ts";
import { MODES_PATH, modeChoices, nextModes, settingRows } from "../src/pages/harness/hooksModel.ts";

// `POST /api/configure/read` keys each value by the field's whole dotted path, one flat key per
// field, as `_public_values` in lib/harness_core/studio/settings.py builds it.
const VALUES = {
  "governance.jev.mode": "shadow",
  "governance.jev.modes": { "grade-bash": "advise", "stop-gate": "act" },
};

const SCHEMA = {
  sections: [{ fields: [{ path: MODES_PATH, constraints: { keys: ["grade-bash", "stop-gate", "evasion-deny"], values: ["off", "shadow", "advise", "act"] } }] }],
} as unknown as ConfigureSchema;

const CONTROLS = { switches: [{ kind: "hooks", rows: [
  { unit: "grade-bash", value: "on", core: true },
  { unit: "stop-gate", value: "on", core: true },
  { unit: "evasion-deny", value: "on", core: true },
] }] } as unknown as SelectionControls;

function row(item: string): PeriodRow {
  return { item_id: item, item_label: item, setting_label: "on", period: { start: "2026-11-01", end: null },
    status: "measuring", metrics: {}, last_changed: null } as unknown as PeriodRow;
}

test("a saved mode keeps every other hook's mode from the flat draft values", () => {
  assert.deepEqual(nextModes(VALUES, { "evasion-deny": "off" }),
    { "grade-bash": "advise", "stop-gate": "act", "evasion-deny": "off" });
});

test("a loaded draft shows each hook's own mode, and the default for an unset one", () => {
  const draft = { draft: "d", revision: "r", controls: CONTROLS, values: VALUES };
  const rows = settingRows([row("grade-bash"), row("stop-gate"), row("evasion-deny")], draft, modeChoices(SCHEMA));
  assert.deepEqual(rows.map((item) => item.values.mode), ["advise", "act", "shadow"]);
});
