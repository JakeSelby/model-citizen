import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";
import { createElement as h } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { MantineProvider } from "@mantine/core";

import { CatalogFailure } from "../src/configure/DraftTest.tsx";
import { planKey, samePlanKey, type DraftTestRegistration } from "../src/configure/draftTestModel.ts";

function registration(id: string): DraftTestRegistration {
  return { registration_id: id } as DraftTestRegistration;
}

test("a plan made at one checkpoint no longer holds once the draft moves to the next", () => {
  const made = planKey("tuned", "r1", false, null);
  assert.equal(samePlanKey(made, planKey("tuned", "r1", false, null)), true);
  assert.equal(samePlanKey(made, planKey("tuned", "r2", false, null)), false);
  assert.equal(samePlanKey(made, planKey("other", "r1", false, null)), false);
});

test("a pre-registered plan holds only for the registration it was checked against", () => {
  const made = planKey("tuned", "r1", true, registration("a"));
  assert.deepEqual(made, { draft: "tuned", revision: "r1", registration: "a" });
  assert.equal(samePlanKey(made, planKey("tuned", "r1", true, registration("a"))), true);
  assert.equal(samePlanKey(made, planKey("tuned", "r1", true, registration("b"))), false);
  // A plan checked before any registration existed does not cover the one a refresh brings in.
  assert.equal(samePlanKey(planKey("tuned", "r1", true, null), planKey("tuned", "r1", true, registration("a"))), false);
  // Without pre-registration the registration is not sent, so it does not bind the plan.
  assert.equal(samePlanKey(planKey("tuned", "r1", false, registration("a")), planKey("tuned", "r1", false, registration("b"))), true);
});

test("the panel shows only a plan whose identity still matches, and Start reads that plan", () => {
  const source = readFileSync(new URL("../src/configure/DraftTest.tsx", import.meta.url), "utf8");
  assert.match(source, /const plan = planned && samePlanKey\(planned\.key, planKey\(draft, revision, preRegister, registration\)\) \? planned\.value : null;/);
  assert.ok(!/setPlan\(/.test(source), "every plan is stored with the key it was made for");
});

test("a failed catalog read is stated beside the form with a way to read it again", () => {
  let retried = 0;
  const html = renderToStaticMarkup(h(MantineProvider, {}, h(CatalogFailure, {
    error: "The evaluator catalog could not be read (http_500).", onRetry: () => { retried += 1; },
  })));
  assert.ok(html.includes("No tasks to choose from"), html);
  assert.ok(html.includes("The evaluator catalog could not be read (http_500)."), html);
  assert.ok(html.includes("Read the catalog again"), html);
  assert.equal(retried, 0);
  const source = readFileSync(new URL("../src/configure/DraftTest.tsx", import.meta.url), "utf8");
  // The read reruns on each retry and clears the old failure first; it is no longer swallowed.
  assert.ok(!source.includes(".catch(() => {})"));
  assert.match(source, /setCatalogError\(""\);\s*void loadReplayCatalog\(\)/);
  assert.match(source, /\}, \[catalogAttempt\]\);/);
});
