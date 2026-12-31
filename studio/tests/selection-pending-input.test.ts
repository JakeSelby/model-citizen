import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";

import { settledInput } from "../src/selection/model.ts";

test("a returning selection request normalizes an input only if it was not edited meanwhile", () => {
  assert.equal(settledInput("~/repo-a", "~/repo-a", "/srv/repo-a"), "/srv/repo-a", "an untouched input is normalized");
  assert.equal(settledInput("~/repo-b", "~/repo-a", "/srv/repo-a"), "~/repo-b", "a newer edit is kept");
  assert.equal(settledInput("", "", "/srv/cwd"), "/srv/cwd", "the first read fills an empty input");
});

test("the panel settles each input against the value its request sent", () => {
  const source = readFileSync(new URL("../src/selection/SelectionPanel.tsx", import.meta.url), "utf8");
  assert.match(source, /setRepository\(\(current\) => settledInput\(current, nextRepository, next\.repository\)\)/);
  assert.match(source, /setProjectFile\(\(current\) => settledInput\(current, nextProjectFile, next\.project_file\)\)/);
});
