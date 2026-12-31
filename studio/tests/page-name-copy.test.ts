import assert from "node:assert/strict";
import test from "node:test";
import { MantineProvider } from "@mantine/core";
import { createElement as h, type ReactElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { MemoryRouter } from "react-router-dom";

import { DoneSummary } from "../src/firstrun/FirstRunPage.tsx";
import { checkEndedMessage, type FirstRunStatus } from "../src/firstrun/model.ts";
import { LibraryPage } from "../src/library/LibraryPage.tsx";
import { LiveUpdatesProvider } from "../src/live/LiveUpdates.tsx";

function render(element: ReactElement): string {
  return renderToStaticMarkup(h(MantineProvider, {}, h(MemoryRouter, {}, element)));
}

test("the module browser's crumb names Sources, not the retired Library page", () => {
  const html = render(h(LiveUpdatesProvider, {}, h(LibraryPage)));
  assert.match(html, /Sources \/ Module browser/);
  assert.doesNotMatch(html, /Library/);
});

test("the setup guide sends the reader to the Safety log and Evals, not retired pages", () => {
  const status = {
    schema_version: 1, state: "applied", draft_name: "first-run", steps: [],
    applied: { revision: "0123456789abcdef", doctor: "pass" },
  } as unknown as FirstRunStatus;
  const html = render(h(DoneSummary, { status, overview: null }));
  assert.match(html, /The Hooks Safety log records the governed decision\./);
  assert.doesNotMatch(html, /Activity records/);
  assert.equal(checkEndedMessage("succeeded"), "The free check passed.");
  assert.equal(checkEndedMessage("failed"), "The free check ended failed. Read its findings in Evals.");
  assert.doesNotMatch(checkEndedMessage("failed"), /Experiments/);
});
