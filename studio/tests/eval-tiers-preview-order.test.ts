import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";

import { requestGeneration } from "../src/experiments/evals/model.ts";

test("a preview answer lands when the form has not changed since it was asked", () => {
  const previews = requestGeneration();
  const asked = previews.begin();
  assert.equal(previews.isCurrent(asked), true);
});

test("an edit while a preview is in flight drops its answer", () => {
  const previews = requestGeneration();
  const asked = previews.begin();
  previews.invalidate();
  assert.equal(previews.isCurrent(asked), false);
  // A newer preview supersedes an older one too.
  const first = previews.begin();
  const second = previews.begin();
  assert.equal(previews.isCurrent(first), false);
  assert.equal(previews.isCurrent(second), true);
});

test("the paid tier form invalidates previews on every edit and checks the answer before showing it", () => {
  const source = readFileSync(new URL("../src/experiments/evals/EvalTiersPanel.tsx", import.meta.url), "utf8");
  assert.match(source, /const reset = \(\) => \{ previews\.current\.invalidate\(\); setPreview\(null\); setError\(""\); \};/);
  assert.match(source, /const asked = previews\.current\.begin\(\);\s*void previewPaidTier\(input\)\.then\(\(value\) => \{ if \(previews\.current\.isCurrent\(asked\)\) setPreview\(value\); \}\)/);
  assert.ok(!source.includes("previewPaidTier(input).then(setPreview)"));
});
