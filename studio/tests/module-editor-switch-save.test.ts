import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";

import { revisionAfterSwitch } from "../src/configure/moduleEditorModel.ts";

test("a save that finishes after a switch to another module of the same draft publishes its revision", () => {
  // Module A saved from R1; module B loaded at R1 before A's checkpoint committed.
  assert.equal(revisionAfterSwitch({ draft: "tuned", base: "r1", result: "r2" }, { draft: "tuned", revision: "r1" }), "r2");
});

test("a late save publishes nothing into another draft, over a newer revision, or when nothing was saved", () => {
  assert.equal(revisionAfterSwitch({ draft: "tuned", base: "r1", result: "r2" }, { draft: "other", revision: "r1" }), null);
  // B loaded after the checkpoint and already published it, or the draft moved on since.
  assert.equal(revisionAfterSwitch({ draft: "tuned", base: "r1", result: "r2" }, { draft: "tuned", revision: "r2" }), null);
  assert.equal(revisionAfterSwitch({ draft: "tuned", base: "r1", result: "r2" }, { draft: "tuned", revision: "r3" }), null);
  assert.equal(revisionAfterSwitch({ draft: "tuned", base: "r1", result: null }, { draft: "tuned", revision: "r1" }), null);
});

test("the editor consults that rule before dropping a save whose editor was replaced", () => {
  const source = readFileSync(new URL("../src/configure/ModuleEditor.tsx", import.meta.url), "utf8");
  assert.match(source, /if \(editorGeneration\.current !== current\) \{\s*(?:\/\/[^\n]*\n\s*)*const published = revisionAfterSwitch\(/);
  assert.match(source, /if \(published\) onRevision\(published\);\s*return;/);
});
