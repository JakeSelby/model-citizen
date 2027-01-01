import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";

import { withoutSent, type DraftChange } from "../src/harness/model.ts";

const sent: DraftChange[] = [{ item_id: "voice", field: "enabled", from: "on", to: "off" }];

test("a sent edit is cleared once its draft is saved", () => {
  assert.deepEqual(withoutSent({ voice: { enabled: "off" } }, sent), {});
});

test("an edit to another item made while the save was pending stays unsent", () => {
  assert.deepEqual(withoutSent({ voice: { enabled: "off" }, cost: { enabled: "off" } }, sent), { cost: { enabled: "off" } });
});

test("a sent edit changed again while the save was pending keeps its newer value", () => {
  assert.deepEqual(withoutSent({ voice: { enabled: "on", level: "high" } }, sent), { voice: { enabled: "on", level: "high" } });
});

test("the Harness page clears only what it sent after a save", () => {
  const source = readFileSync(new URL("../src/harness/HarnessPage.tsx", import.meta.url), "utf8");
  assert.match(source, /setEdits\(\(current\) => withoutSent\(current, sent\.changes\)\);/);
  assert.ok(!/await saveToDraft\([^\n]*\n\s*setEdits\(\{\}\);/.test(source));
});
