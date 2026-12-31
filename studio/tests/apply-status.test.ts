import assert from "node:assert/strict";
import test from "node:test";
import { MantineProvider } from "@mantine/core";
import { createElement as h, type ReactElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";

import { ApplyStatus } from "../src/configure/DraftApply.tsx";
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

function count(html: string, text: string): number {
  return html.split(text).length - 1;
}

test("a finished apply's headline appears once, inside the panel's one live region", () => {
  const result = applied({ doctor: { status: "attention", checks: [] } });
  const html = render(h(ApplyStatus, { message: "", result }));
  assert.equal(count(html, "Applied. The doctor checks need attention."), 1);
  assert.equal(count(html, 'role="status"'), 1);
  assert.equal(count(html, 'role="alert"'), 0);
  assert.equal(count(html, "aria-live"), 1);
  const progress = render(h(ApplyStatus, { message: "Applying tuning under the sync lock…", result: null }));
  assert.match(progress, /Applying tuning under the sync lock/);
});
