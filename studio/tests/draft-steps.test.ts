import assert from "node:assert/strict";
import test from "node:test";
import { createElement as h } from "react";
import { renderToStaticMarkup } from "react-dom/server";

import { DraftSteps } from "../src/changes/ChangesPage.tsx";
import { currentRevision, draftSteps, savedRevision, type ChangesDraft, type DraftStatus } from "../src/changes/model.ts";

function draft(status: DraftStatus, tested: boolean): ChangesDraft {
  return {
    draft_id: "id-1", name: "tuned", path: "", branch: "draft/tuned", base: "installed", revision: "r1",
    behind_by: 0, behind_installed: false, created_at: "2026-10-11T09:00:00+00:00", source: "",
    status, tested, tests: 0, applied: null, rolled_back: null,
  };
}

const reached = (item: ChangesDraft) => draftSteps(item).filter((step) => step.reached).map((step) => step.label);

test("a draft applied without a test says so, in its steps and in their name", () => {
  const html = renderToStaticMarkup(h(DraftSteps, { draft: draft("applied", false) }));
  assert.match(html, /aria-label="tuned: Applied, not tested"/);
  assert.match(html, /<li data-reached="true">Drafted<\/li><li>Not tested<\/li><li aria-current="step" data-reached="true">Applied<\/li>/);
  assert.deepEqual(reached(draft("rolled back", false)), ["Drafted", "Applied", "Rolled back"]);
});

test("a tested draft keeps its Tested step, and an open one has simply not got there", () => {
  assert.deepEqual(reached(draft("applied", true)), ["Drafted", "Tested", "Applied"]);
  assert.deepEqual(reached(draft("tested", true)), ["Drafted", "Tested"]);
  const open = renderToStaticMarkup(h(DraftSteps, { draft: draft("open", false) }));
  assert.match(open, /aria-label="tuned: Drafted"/);
  assert.match(open, /<li>Tested<\/li>/);
});

test("the panels keep a just-saved revision until the list catches up, and never step back", () => {
  const listed = (revision: string) => ({ ...draft("open", false), revision });
  const first = savedRevision(listed("r1"), "r2", null);
  const second = savedRevision(listed("r1"), "r3", first);
  for (const late of ["r1", "r2", "r3"]) assert.equal(currentRevision(listed(late), second), "r3", late);
  assert.equal(currentRevision(listed("r4"), second), "r4", "a later save from elsewhere wins");
  assert.equal(currentRevision({ ...listed("r1"), draft_id: "id-2" }, second), "r1",
    "a draft recreated under the same name has none of the deleted one's revisions");
  assert.deepEqual(savedRevision({ ...listed("r1"), draft_id: "id-2" }, "r5", second).before, ["r1"]);
});
