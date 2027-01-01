import assert from "node:assert/strict";
import test from "node:test";

import { arrivalFor, type Place } from "../src/shell/pageArrival.ts";

const at = (pathname: string, search = "", hash = ""): Place => ({ pathname, search, hash });

test("a new page opens at its top, and one a link names a section of opens there", () => {
  assert.equal(arrivalFor(at("/home"), at("/sessions"), "PUSH"), "top");
  assert.equal(arrivalFor(at("/library"), at("/harness/sources/modules"), "REPLACE"), "top");
  assert.equal(arrivalFor(at("/home"), at("/changes", "", "#governed-sync"), "PUSH"), "section");
  assert.equal(arrivalFor(at("/changes"), at("/changes", "", "#drafts"), "PUSH"), "section");
  assert.equal(arrivalFor(null, at("/changes", "", "#drafts"), "POP"), "section");
});

test("the guided first run is a page of its own on Baseline's path", () => {
  assert.equal(arrivalFor(at("/baseline"), at("/baseline", "?guide=first-run"), "PUSH"), "top");
  assert.equal(arrivalFor(at("/baseline", "?guide=first-run"), at("/baseline"), "PUSH"), "top");
});

test("back, forward, a page's own filters and the first load leave the position alone", () => {
  assert.equal(arrivalFor(at("/sessions/abc"), at("/sessions"), "POP"), "stay");
  assert.equal(arrivalFor(at("/home"), at("/changes", "", "#drafts"), "POP"), "stay");
  assert.equal(arrivalFor(at("/sessions"), at("/sessions", "?days=7"), "REPLACE"), "stay");
  assert.equal(arrivalFor(null, at("/home"), "POP"), "stay");
  assert.equal(arrivalFor(at("/home"), at("/home", "", "#"), "PUSH"), "stay");
});
