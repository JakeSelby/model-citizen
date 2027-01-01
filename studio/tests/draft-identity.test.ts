import assert from "node:assert/strict";
import test from "node:test";

import {
  discardCloses, editorStep, latestRequest, revisionSaved, sameDraft, type DraftIdentity, type EditorRequest,
} from "../src/changes/draftIdentity.ts";
import { createAndSelect } from "../src/changes/DraftPicker.tsx";
import { currentRevision, type ChangesDraft } from "../src/changes/model.ts";

const listed = (name: string, draft_id: string, revision = "r1"): ChangesDraft => ({
  draft_id, name, path: "", branch: `draft/${name}`, base: "installed", revision, behind_by: 0, behind_installed: false,
  created_at: "2026-01-01T00:00:00Z", source: "", status: "open", tested: false, tests: 0, applied: null, rolled_back: null,
});
const A: DraftIdentity = { name: "a", draft_id: "id-a" };
const A_AGAIN: DraftIdentity = { name: "a", draft_id: "id-a2" };
const B: DraftIdentity = { name: "b", draft_id: "id-b" };

test("a name used again is another draft, and an unread identity decides nothing", () => {
  assert.equal(sameDraft(A, A), true);
  assert.equal(sameDraft(A, A_AGAIN), false);
  assert.equal(sameDraft(A, B), false);
  assert.equal(sameDraft(A, { name: "a", draft_id: "" }), true);
});

test("a late save's revision is not given to a draft made since under its name", () => {
  const replacement = listed("a", "id-a2");
  assert.equal(revisionSaved(replacement, "id-a", "r2", null), null);
  assert.equal(currentRevision(replacement, revisionSaved(replacement, "id-a", "r2", null)), "r1");
  const open = listed("a", "id-a");
  assert.equal(currentRevision(open, revisionSaved(open, "id-a", "r2", null)), "r2");
  assert.equal(revisionSaved(open, "id-a", "", null), null, "a save the editor left behind names no revision");
  assert.equal(revisionSaved(null, "id-a", "r2", null), null);
});

test("a late discard closes only the draft it discarded", () => {
  assert.equal(discardCloses("a", [listed("a", "id-a")], A), true);
  assert.equal(discardCloses("a", [], A), true, "the list may have dropped it first");
  assert.equal(discardCloses("a", [listed("a", "id-a2")], A), false);
  assert.equal(discardCloses("b", [listed("b", "id-b")], A), false);
});

test("only the latest request is still wanted", () => {
  const requests = latestRequest();
  const first = requests.ask();
  const waiting = requests.watch();
  assert.equal(first(), true, "a request that waits to succeed overtakes nothing");
  const second = requests.ask();
  assert.deepEqual([first(), waiting(), second()], [false, false, true]);
});

test("a draft created late is not opened over one picked meanwhile", async () => {
  const requests = latestRequest();
  const opened: string[] = [];
  const create = async () => { requests.ask(); return listed("new", "id-new"); };
  assert.equal(await createAndSelect("new", [], create, (name) => opened.push(name), requests.watch()), "");
  assert.deepEqual(opened, []);
  await createAndSelect("new", [], async () => listed("new", "id-new"), (name) => opened.push(name), requests.watch());
  assert.deepEqual(opened, ["new"]);
});

test("the editor follows the latest request, not every change of the selection", () => {
  const byName = (draft: DraftIdentity): EditorRequest => ({ ...draft, byName: true });
  const held = (draft: DraftIdentity): EditorRequest => ({ ...draft, byName: false });
  const at = (selected: DraftIdentity | null, picks = 0) => ({ selected, picks });
  const nothing = held({ name: "", draft_id: "" });
  const loadingB = byName({ name: "b", draft_id: "" });

  assert.equal(editorStep(nothing, "", at(null), at(A)), "load");
  assert.equal(editorStep(nothing, "", at(null), at(null)), "keep");
  assert.equal(editorStep(held(A), "", at(A), at(A, 1)), "keep", "picking the draft held reloads nothing");
  assert.equal(editorStep(held(A), "", at(A), at(A_AGAIN)), "load", "its name was used again");
  assert.equal(editorStep(loadingB, "", at(A), at(A, 1)), "load", "picking the open draft overtakes a load by name");
  assert.equal(editorStep(loadingB, "", at(A), at(A_AGAIN)), "keep", "a changed list does not");
  assert.equal(editorStep(loadingB, "", at(A), at(null)), "keep", "nor does a late discard of the open draft");
  assert.equal(editorStep(loadingB, "id-a", at(null), at(A)), "keep", "nor does an earlier load's own selection");
  assert.equal(editorStep(held(A), "", at(A), at(null)), "close");
  assert.equal(editorStep(held(A), "", at(A), at(B)), "load");
});
