import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";

import { savedSchemeRead, type ColorScheme } from "../src/preferences.ts";

function deferred(): { promise: Promise<ColorScheme>; resolve: (scheme: ColorScheme) => void } {
  let resolve: (scheme: ColorScheme) => void = () => {};
  const promise = new Promise<ColorScheme>((done) => { resolve = done; });
  return { promise, resolve };
}

test("the saved theme is applied when nothing was picked first", async () => {
  const applied: ColorScheme[] = [];
  await savedSchemeRead(async () => "dark").apply((scheme) => applied.push(scheme));
  assert.deepEqual(applied, ["dark"]);
});

test("a theme picked while the saved one is being read is not replaced by it", async () => {
  const read = deferred();
  const applied: ColorScheme[] = [];
  const saved = savedSchemeRead(() => read.promise);
  const pending = saved.apply((scheme) => applied.push(scheme));
  saved.picked();
  read.resolve("dark");
  await pending;
  assert.deepEqual(applied, []);
});

test("the shell reads the saved theme once, not on every render", () => {
  const source = readFileSync(new URL("../src/StudioApp.tsx", import.meta.url), "utf8");
  assert.match(source, /void savedScheme\.current\.apply\([\s\S]*?\n  \}, \[\]\);/);
  assert.ok(!source.includes("[setColorScheme]"), "the effect must not depend on Mantine's per-render setter");
  assert.match(source, /savedScheme\.current\.picked\(\);\s*setColorScheme\(selected\);/);
});
