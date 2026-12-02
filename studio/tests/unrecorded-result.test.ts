import assert from "node:assert/strict";
import test from "node:test";

import { changedLive, resultHeadline, type ApplyResult } from "../src/configure/applyModel.ts";
import {
  noticeHeadline, noticeTone, restoredChanges, rollbackHeadline, rollbackLanded, rollbackNotice, type RollbackResult,
} from "../src/activity/rollbackModel.ts";

const message = "the apply of draft tuning wrote everything and sync and the doctor checks ran, but the apply "
  + "journal could not record that it finished (disk full), so it reads as interrupted. Once the journal is "
  + "writable, run `citizen draft recover --complete` to record it; nothing needs to be applied again";

function applyResult(): ApplyResult {
  return {
    schema_version: 1, status: "unrecorded", applied: false, error_code: "journal-unavailable", message,
    holder: "", apply_id: "a".repeat(32), review: {}, doctor: { status: "passed", checks: [] },
    restored: false, log: [],
  };
}

function rollbackResult(): RollbackResult {
  return {
    schema_version: 1, status: "unrecorded", applied: false, error_code: "journal-unavailable", message,
    holder: "", apply_id: "b".repeat(32), doctor: { status: "passed", checks: [] }, restored: true, log: [],
    review: {
      config: [{ key: "primitive_roots", action: "set", current: ["x"], current_present: true, restored: [], restored_present: true }],
      files: [{ path: "rules/greeting.md", action: "delete" }],
    },
  };
}

test("an unrecorded apply is live and names the command that records it", () => {
  const result = applyResult();
  assert.equal(changedLive(result), true);
  assert.match(resultHeadline(result), /could not record it/);
  assert.match(resultHeadline(result), /citizen draft recover --complete/);
  assert.doesNotMatch(resultHeadline(result), /Nothing changed/);
});

test("an unrecorded rollback warns, names the command and lists what it restored", () => {
  const result = rollbackResult();
  assert.match(rollbackHeadline(result), /citizen draft recover --complete/);
  const notice = rollbackNotice(result.apply_id, "tuning", result);
  assert.equal(noticeTone(notice), "warning");
  assert.equal(noticeHeadline(notice), rollbackHeadline(result));
  const restored = restoredChanges(notice);
  assert.deepEqual(restored.keys.map((row) => row.key), ["primitive_roots"]);
  assert.deepEqual(restored.files.map((row) => row.path), ["rules/greeting.md"]);
});

test("an unrecorded rollback landed, so the panel clears its preview and refreshes Activity", () => {
  assert.equal(rollbackLanded(rollbackResult()), true);
  assert.equal(rollbackLanded({ ...rollbackResult(), status: "rolled-back" }), true);
  assert.equal(rollbackLanded({ ...rollbackResult(), status: "refused" }), false);
  assert.equal(rollbackLanded({ ...rollbackResult(), status: "failed" }), false);
});
