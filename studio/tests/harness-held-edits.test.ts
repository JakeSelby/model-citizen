import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";
import { createElement as h } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { MantineProvider } from "@mantine/core";

import { focusLost } from "../src/components/focus.ts";
import { SettingsTable } from "../src/harness/SettingsTable.tsx";
import { heldEdits, holdEdits, onSent, releaseDraft, settleSent, type SentEdits } from "../src/harness/unsentEdits.ts";

const EDITS = { voice: { on: "off" } };

test("each page's unsent edits are held with their draft until none are left", () => {
  holdEdits("rules", EDITS, "tuned", "id-1");
  assert.deepEqual(heldEdits("rules"), { edits: EDITS, draft: "tuned", draft_id: "id-1" });
  assert.deepEqual(heldEdits("hooks"), { edits: {}, draft: "", draft_id: "" }, "another page holds none of them");
  releaseDraft({ name: "other", draft_id: "id-9" });
  releaseDraft({ name: "tuned", draft_id: "id-0" });
  assert.equal(heldEdits("rules").draft, "tuned");
  releaseDraft({ name: "tuned", draft_id: "id-1" });
  assert.deepEqual(heldEdits("rules"), { edits: EDITS, draft: "", draft_id: "" }, "a discarded draft leaves the edits");
  holdEdits("rules", {}, "", "");
  assert.deepEqual(heldEdits("rules"), { edits: {}, draft: "", draft_id: "" });
});

test("a finished send settles only the edits still bound for its own draft", () => {
  const sent: SentEdits = { surface: "rules", draft: "first", draft_id: "id-1", changes: [{ item_id: "voice", field: "on", from: "on", to: "off" }] };
  const edits = { voice: { on: "off" }, secrets: { on: "off" } };
  const heard: SentEdits[] = [];
  const stop = onSent((item) => heard.push(item));
  holdEdits("rules", edits, "second", "id-2");
  settleSent(sent);
  assert.deepEqual(heldEdits("rules"), { edits, draft: "second", draft_id: "id-2" }, "another draft's edits and destination stay");
  holdEdits("rules", edits, "first", "id-3");
  settleSent(sent);
  assert.deepEqual(heldEdits("rules"), { edits, draft: "first", draft_id: "id-3" }, "a draft made since under that name received nothing");
  holdEdits("rules", edits, "first", "id-1");
  settleSent(sent);
  assert.deepEqual(heldEdits("rules"), { edits: { secrets: { on: "off" } }, draft: "first", draft_id: "id-1" });
  stop();
  settleSent(sent);
  assert.deepEqual(heard, [sent, sent, sent], "a page that came back hears of it until it is gone");
  holdEdits("rules", {}, "", "");
});

test("an edited row names a draft only once one is chosen", () => {
  const table = (draftChosen: boolean) => renderToStaticMarkup(h(MantineProvider, {}, h(SettingsTable, {
    caption: "Rules: settings", fields: [{ key: "on", heading: "On" }], edits: EDITS, draftChosen,
    rows: [{ item_id: "voice", item_label: "Voice", values: { on: "on" }, options: { on: ["on", "off"] }, last_changed: null }],
    onEdit: () => undefined, onDiscard: () => undefined, onDraft: () => undefined,
  })));
  assert.match(table(false), />Not sent yet</);
  assert.doesNotMatch(table(false), /Draft, not applied/);
  assert.match(table(true), />Draft, not applied</);
  assert.match(table(false), /class="harness-footer" data-pending="true"/);
});

test("the pending footer can stick: its panel is no scroll container", () => {
  const css = readFileSync(new URL("../src/harness/harness.css", import.meta.url), "utf8");
  assert.match(css, /\.harness-footer\[data-pending\] \{ position: sticky;[^}]*bottom: 0; \}/);
  assert.doesNotMatch(/\.harness-panel \{[^}]*\}/.exec(css)?.[0] ?? "", /overflow: hidden/);
});

test("focus counts as lost when its control is gone, disabled or the body", () => {
  const body = { isConnected: true } as Element;
  const element = (extra: object) => ({ isConnected: true, ...extra }) as unknown as Element;
  assert.equal(focusLost(null, body), true);
  assert.equal(focusLost(body, body), true);
  assert.equal(focusLost(element({ isConnected: false }), body), true);
  assert.equal(focusLost(element({ disabled: true }), body), true);
  assert.equal(focusLost(element({}), body), false, "a control the person moved to keeps focus");
});
