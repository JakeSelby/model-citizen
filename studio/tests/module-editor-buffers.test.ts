import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";

import { bufferKey, keepsNewerBuffer, openedBuffer } from "../src/configure/moduleEditorModel.ts";

const source = readFileSync(new URL("../src/configure/ModuleEditor.tsx", import.meta.url), "utf8");
const canonical = { content: "# Rule\nold\n", sourceDigest: "d1", revision: "r1" };

test("a module with no retained text opens at its canonical text, clean", () => {
  assert.deepEqual(openedBuffer(undefined, canonical),
    { content: canonical.content, saved: canonical.content, sourceDigest: "d1", revision: "r1", restored: false });
});

test("unsaved text left behind by a switch is restored when the module is chosen again", () => {
  const retained = { content: "# Rule\nedited\n", saved: canonical.content, sourceDigest: "d1", revision: "r1" };
  // Another module's save moved the revision on; this module's text did not change.
  const opened = openedBuffer(retained, { ...canonical, revision: "r2" });
  assert.deepEqual(opened, { content: "# Rule\nedited\n", saved: canonical.content, sourceDigest: "d1", revision: "r2", restored: true });
});

test("restored text edited from an older version keeps that base, so saving it is refused as stale", () => {
  const retained = { content: "# Rule\nedited\n", saved: "# Rule\nolder\n", sourceDigest: "d0", revision: "r0" };
  assert.deepEqual(openedBuffer(retained, canonical), { ...retained, restored: true });
});

test("retained text that the module now holds opens clean", () => {
  const retained = { content: canonical.content, saved: "# Rule\nolder\n", sourceDigest: "d0", revision: "r0" };
  assert.equal(openedBuffer(retained, canonical).restored, false);
});

test("retained text is kept per draft and module", () => {
  assert.notEqual(bufferKey("a", "rules/x"), bufferKey("b", "rules/x"));
  assert.notEqual(bufferKey("a", "rules/x"), bufferKey("a", "rules/y"));
});

test("the module picker retains a dirty buffer before switching, and the load restores it", () => {
  assert.match(source, /onChange=\{\(value\) => selectModule\(value \?\? ""\)\}/);
  assert.match(source, /if \(live !== savedContent\) \{\s*retained\.current\.set\(key, \{ content: live, saved: savedContent, sourceDigest, revision: loadedRevision \}\);/);
  assert.match(source, /const opened = openedBuffer\(retained\.current\.get\(key\),/);
  assert.match(source, /setContent\(opened\.content\);\s*setSavedContent\(opened\.saved\);/);
});

test("text typed while a reload reads is kept, not replaced and marked clean", () => {
  assert.equal(keepsNewerBuffer("before", "before"), false);
  assert.equal(keepsNewerBuffer("before", "before and more"), true);
  assert.match(source, /const atStart = view\.current\?\.state\.doc\.toString\(\) \?\? content;\s*try \{\s*const result = await loadDraftModule\(draft, selected\);/);
  assert.match(source, /if \(editor && !newerBuffer\) \{\s*editor\.dispatch/);
  assert.match(source, /if \(!newerBuffer\) setContent\(result\.content\);/);
});
