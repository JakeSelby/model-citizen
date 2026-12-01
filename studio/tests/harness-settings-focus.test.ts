import assert from "node:assert/strict";
import test from "node:test";
import { isValidElement, type ReactElement, type ReactNode } from "react";
import { Table } from "@mantine/core";

import { revealFocused, SettingsTable } from "../src/harness/SettingsTable.tsx";
import { WORKFLOW_FIELDS, workflowSettings } from "../src/pages/harness/rolesWorkflowsModel.ts";
import { LIBRARY } from "./fixtures/harness-library.ts";

type Scroll = ScrollIntoViewOptions | boolean | undefined;

function node(calls: Scroll[]): HTMLElement {
  return { scrollIntoView: (options?: Scroll) => { calls.push(options); } } as unknown as HTMLElement;
}

function elements(item: ReactNode): ReactElement<Record<string, unknown>>[] {
  if (Array.isArray(item)) return item.flatMap(elements);
  if (!isValidElement(item)) return [];
  const element = item as ReactElement<Record<string, unknown>>;
  return [element, ...elements(element.props.children as ReactNode)];
}

test("a control that takes focus in the table is brought wholly into view", () => {
  const calls: Scroll[] = [];
  revealFocused({ target: node(calls), currentTarget: node([]) });
  assert.deepEqual(calls, [{ block: "nearest", inline: "nearest" }]);
});

test("the scroll region taking focus itself is left where it is", () => {
  const calls: Scroll[] = [];
  const region = node(calls);
  revealFocused({ target: region, currentTarget: region });
  assert.deepEqual(calls, []);
});

test("the Settings table's scroll region reveals each control it focuses", () => {
  const table = SettingsTable({
    caption: "Workflows: settings", rows: workflowSettings(LIBRARY), fields: WORKFLOW_FIELDS, edits: {},
    onEdit: () => undefined, onDiscard: () => undefined, onDraft: () => undefined,
  });
  const container = elements(table).find((element) => element.type === Table.ScrollContainer);
  assert.ok(container);
  const viewport = (container.props.scrollAreaProps as { viewportProps: Record<string, unknown> }).viewportProps;
  assert.equal(viewport.onFocus, revealFocused);
});
