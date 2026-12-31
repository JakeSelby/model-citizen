import assert from "node:assert/strict";
import test from "node:test";

import { FirstRunEntryView } from "../src/firstrun/FirstRunEntry.tsx";
import type { FirstRunStatus } from "../src/firstrun/model.ts";

test("a fresh install that opens setup lands on the guide, not plain Baseline", () => {
  // Navigate acts in an effect, which a static render never runs, so read where it points.
  const element = FirstRunEntryView({ status: { state: "not-started" } as FirstRunStatus, opened: true });
  assert.equal((element.props as { to: string }).to, "/baseline?guide=first-run");
});
