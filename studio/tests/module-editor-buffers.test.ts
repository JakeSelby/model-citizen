import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";

import { bufferKey, keepsNewerBuffer, openedBuffer, retainedAfterLateSave } from "../src/configure/moduleEditorModel.ts";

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

test("text kept through a reload is checked again, so Save does not wait for another edit", () => {
  // The reload clears the last check; with the text and the checkpoint both unchanged, nothing
  // else would ask for a new one.
  assert.match(source, /setPreview\(null\);\s*(?:\/\/[^\n]*\n\s*)*if \(newerBuffer\) setPreviewRetry\(\(value\) => value \+ 1\);\s*setMessage\(newerBuffer\s*\? "Canonical draft module reloaded;/);
  assert.match(source, /\}, \[content, draft, module, previewRetry, savedContent\]\);/);
});

test("text retained over a save that finishes after a switch rests on that save's checkpoint", () => {
  // Saved "one" from r1, typed on to "one two", switched away; the save then made r2.
  const left = { content: "one two", saved: "old", sourceDigest: "d1", revision: "r1" };
  const kept = retainedAfterLateSave(left, { sourceDigest: "d1", revision: "r1" },
    { content: "one", sourceDigest: "d2", revision: "r2" });
  assert.deepEqual(kept, { content: "one two", saved: "one", sourceDigest: "d2", revision: "r2" });
  // Coming back, the module's canonical text is the checkpoint: the newer text opens on it, saveable.
  assert.deepEqual(openedBuffer(kept, { content: "one", sourceDigest: "d2", revision: "r2" }),
    { content: "one two", saved: "one", sourceDigest: "d2", revision: "r2", restored: true });
  // Left as it was, the same buffer opens on its old base, which only a reload gets past.
  assert.equal(openedBuffer(left, { content: "one", sourceDigest: "d2", revision: "r2" }).revision, "r1");
});

test("a late save leaves alone a buffer it does not describe", () => {
  const base = { sourceDigest: "d1", revision: "r1" };
  const saved = { content: "one", sourceDigest: "d2", revision: "r2" };
  assert.equal(retainedAfterLateSave(undefined, base, saved), undefined);
  // Retained text equal to the checkpoint is clean, so it is no longer retained.
  assert.equal(retainedAfterLateSave({ content: "one", saved: "old", ...base }, base, saved), undefined);
  // Text retained from another base (the module was reopened and left again) keeps that base.
  const other = { content: "three", saved: "else", sourceDigest: "d9", revision: "r1" };
  assert.equal(retainedAfterLateSave(other, base, saved), other);
  const later = { content: "three", saved: "old", sourceDigest: "d1", revision: "r0" };
  assert.equal(retainedAfterLateSave(later, base, saved), later);
  // A save that reports no checkpoint revision changes nothing.
  const left = { content: "one two", saved: "old", ...base };
  assert.equal(retainedAfterLateSave(left, base, { ...saved, revision: null }), left);
});

test("the editor rebases the retained buffer when a save lands after a switch", () => {
  assert.match(source, /if \(result\.saved\) \{\s*const key = bufferKey\(draft, selectedModule\.key\);\s*const kept = retainedAfterLateSave\(retained\.current\.get\(key\), \{ sourceDigest, revision: loadedRevision \},\s*\{ content: candidate, sourceDigest: result\.content_digest, revision: result\.result\?\.revision \?\? null \}\);\s*if \(kept\) retained\.current\.set\(key, kept\); else retained\.current\.delete\(key\);/);
});
