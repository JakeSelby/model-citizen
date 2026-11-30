import assert from "node:assert/strict";
import test from "node:test";

import { liveControl } from "../src/experiments/model.ts";

test("Pause updates shows only while the run is still running", () => {
  for (const status of ["queued", "admitted", "starting", "running", "cancel_requested"]) {
    assert.equal(liveControl(status, false), "pause", status);
  }
  for (const status of ["succeeded", "failed", "cancelled", "timed_out", "orphaned", "capped", "limited"]) {
    assert.equal(liveControl(status, false), null, status);
  }
  // Held updates can always be read back, even after the run ended.
  assert.equal(liveControl("running", true), "resume");
  assert.equal(liveControl("cancelled", true), "resume");
});
