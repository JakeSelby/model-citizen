import assert from "node:assert/strict";
import test from "node:test";

import { RECORD_REFUSALS } from "../src/baseline/model.ts";
import { SESSION_REFUSALS } from "../src/pages/sessions/sessionsModel.ts";
import { refusalText, SIGNED_OUT } from "../src/shell/refusals.ts";

test("a signed-out tab says so and how to sign in, on any page", () => {
  assert.equal(refusalText(new Error("unauthorized")), SIGNED_OUT);
  assert.equal(refusalText(new Error("unauthorized"), RECORD_REFUSALS), SIGNED_OUT);
  assert.match(SIGNED_OUT, /Run `citizen studio` again to sign in\./);
  assert.ok(!SIGNED_OUT.includes("unauthorized"));
});

test("a refused baseline label and a malformed session address read as sentences", () => {
  const label = refusalText(new Error("invalid_request"), RECORD_REFUSALS);
  assert.match(label, /^The Studio refused the label: use up to 80 printable characters/);
  const session = refusalText(new Error("invalid_request"), SESSION_REFUSALS);
  assert.match(session, /^This address does not name a session/);
  for (const text of [label, session]) assert.ok(!text.includes("invalid_request"));
});

test("a code a page has no sentence for is shown as it came, and a non-error falls back", () => {
  assert.equal(refusalText(new Error("Request failed (500).")), "Request failed (500).");
  assert.equal(refusalText(null, {}, "Home could not be read."), "Home could not be read.");
});
