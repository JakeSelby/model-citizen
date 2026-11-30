import assert from "node:assert/strict";
import { readdirSync, readFileSync } from "node:fs";
import test from "node:test";

test("no Harness stylesheet paints behind a table's cells, so their contrast stays decidable", () => {
  // The scroll shade is an overlay on the panel (harness.css); a gradient on the scroll viewport
  // would sit behind every cell's text and every select's border.
  const folders = ["../src/harness/", "../src/pages/harness/"];
  for (const folder of folders) {
    const url = new URL(folder, import.meta.url);
    for (const name of readdirSync(url).filter((file) => file.endsWith(".css"))) {
      const css = readFileSync(new URL(name, url), "utf8");
      for (const rule of css.matchAll(/([^{}]*ScrollArea-viewport[^{}]*)\{([^}]*)\}/g)) {
        assert.doesNotMatch(rule[2], /background/, `${name}: ${rule[1].trim()}`);
      }
    }
  }
});
