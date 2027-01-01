import assert from "node:assert/strict";
import test from "node:test";
import { MantineProvider } from "@mantine/core";
import { createElement as h, type ReactElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";

import { RollbackResultRegion } from "../src/activity/Rollback.tsx";
import { rollbackNotice, type RollbackResult } from "../src/activity/rollbackModel.ts";
import { ApplyOutcome } from "../src/configure/DraftApply.tsx";
import { engineSpans } from "../src/configure/EngineMessage.tsx";
import type { ApplyResult } from "../src/configure/applyModel.ts";

function render(element: ReactElement): string {
  return renderToStaticMarkup(h(MantineProvider, {}, element));
}

function applied(patch: Partial<ApplyResult> = {}): ApplyResult {
  return {
    schema_version: 1, status: "applied", applied: true, error_code: "", message: "Applied draft tuning.",
    holder: "", apply_id: "a1", review: {}, doctor: { status: "passed", checks: [] }, restored: false, log: [],
    ...patch,
  };
}

test("backtick-quoted spans in an engine message become code spans; stray backticks stay text", () => {
  assert.deepEqual(engineSpans("Roll this rollback back with `citizen draft rollback r1 --json`."), [
    { text: "Roll this rollback back with ", code: false },
    { text: "citizen draft rollback r1 --json", code: true },
    { text: ".", code: false },
  ]);
  assert.deepEqual(engineSpans("no quotes"), [{ text: "no quotes", code: false }]);
  assert.deepEqual(engineSpans("a ` stray"), [{ text: "a ` stray", code: false }]);
  assert.deepEqual(engineSpans("an `` empty pair"), [{ text: "an `` empty pair", code: false }]);
  assert.deepEqual(engineSpans("`a` and `b`"), [
    { text: "a", code: true }, { text: " and ", code: false }, { text: "b", code: true },
  ]);
});

test("the rollback result shows the engine's command as inline code, not literal backticks", () => {
  const result: RollbackResult = {
    ...applied({ message: "Roll this rollback back with `citizen draft rollback r2 --json`." }),
    status: "rolled-back", review: { config: [], files: [] },
  };
  const html = render(h(RollbackResultRegion, { notice: rollbackNotice("a".repeat(32), "tuning", result), onDismiss: () => {} }));
  assert.doesNotMatch(html, /`/);
  assert.match(html, /<code[^>]*>citizen draft rollback r2 --json<\/code>/);
});

test("the apply result shows engine commands as inline code, in the message and doctor checks", () => {
  const html = render(h(ApplyOutcome, { result: applied({
    message: "Applied. Undo with `citizen draft rollback a1 --json`.",
    doctor: { status: "attention", checks: [{ id: "d1", status: "attention", message: "run `citizen init`", fix: null }] },
  }) }));
  assert.doesNotMatch(html, /`/);
  assert.match(html, /<code[^>]*>citizen draft rollback a1 --json<\/code>/);
  assert.match(html, /<code[^>]*>citizen init<\/code>/);
});
