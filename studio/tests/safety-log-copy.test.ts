import assert from "node:assert/strict";
import test from "node:test";
import { MantineProvider } from "@mantine/core";
import { createElement as h, type ReactElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { MemoryRouter } from "react-router-dom";

import { ActivityTimeline } from "../src/activity/ActivityPage.tsx";
import { evidenceLabel, type ActivityEntry } from "../src/activity/model.ts";
import { RollbackResultRegion } from "../src/activity/Rollback.tsx";
import { rollbackNotice } from "../src/activity/rollbackModel.ts";

function render(element: ReactElement): string {
  return renderToStaticMarkup(h(MantineProvider, {}, h(MemoryRouter, {}, element)));
}

const DECISION: ActivityEntry = {
  id: "decision:one", timestamp: "2026-09-28T12:00:00Z", source: "decision-log", kind: "decision",
  title: "Command refused", outcome: "refused", reason: "grade-bash refused this command.", actor: "codex",
  session: "", repository: "", hook: "hooks/grade-bash", grade: "3", command: "", draft: "", files: [],
  evidence_href: "/harness/sources/modules?path=policy/hooks/grade-bash.py",
  evidence_label: "Open hooks/grade-bash in Sources", apply_id: "", rollback_target: "",
};

test("a decision's module link names the Sources page, not the retired Library", () => {
  assert.equal(evidenceLabel(DECISION), "Open hooks/grade-bash in Sources");
  // A record written before the page was renamed still links to Sources.
  assert.equal(evidenceLabel({ ...DECISION, evidence_label: "Open hooks/grade-bash in Library" }),
    "Open hooks/grade-bash in Sources");
  assert.equal(evidenceLabel({ ...DECISION, hook: "", evidence_href: "/changes?apply=1", evidence_label: "Open the change this rolled back" }),
    "Open the change this rolled back");
  assert.equal(evidenceLabel({ ...DECISION, hook: "", evidence_href: "/x", evidence_label: "" }), "Open source evidence");
  const html = render(h(ActivityTimeline, {
    payload: { schema_version: 1, entries: [DECISION], sources: [], next_cursor: "" } as never,
    onRollback: () => {},
  }));
  assert.match(html, /Open hooks\/grade-bash in Sources/);
  assert.doesNotMatch(html, /in Library/);
});

test("a rollback with no answer sends the reader to the Safety log, not the retired Activity page", () => {
  const html = render(h(RollbackResultRegion, { notice: rollbackNotice("a".repeat(32), "tuning", null), onDismiss: () => {} }));
  assert.match(html, /Check the Safety log before retrying\./);
  assert.doesNotMatch(html, /Check Activity/);
});
