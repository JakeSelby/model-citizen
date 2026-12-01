import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";

import { REVEAL_GAP, SETTLE_MS, reveal, type Revealable, type RevealView } from "../src/experiments/reveal.ts";

const HEADER_BOTTOM = 52;

/** A window stand-in: it records listeners and scrolls, and fires events and the timer on demand. */
function fakeView(log: string[]) {
  const listeners = new Map<string, Set<() => void>>();
  let timer: (() => void) | null = null;
  const view: RevealView = {
    addEventListener: (type, listener) => {
      if (!listeners.has(type)) listeners.set(type, new Set());
      listeners.get(type)!.add(listener);
    },
    removeEventListener: (type, listener) => { listeners.get(type)?.delete(listener); },
    setTimeout: (handler, ms) => { log.push(`timer ${ms}`); timer = handler; return 7; },
    clearTimeout: (id) => { log.push(`clear ${String(id)}`); timer = null; },
    scrollBy: (left, top) => { log.push(`scrollBy ${left} ${top}`); },
    coveredTop: () => HEADER_BOTTOM,
  };
  return {
    view,
    fire(type: string) { for (const listener of [...(listeners.get(type) ?? [])]) listener(); },
    elapse() { const handler = timer; timer = null; handler?.(); },
    listening() { return [...listeners.values()].reduce((sum, set) => sum + set.size, 0); },
  };
}

/** A section whose heading sits at `top()` in the viewport once the page has scrolled. */
function parts(log: string[], top: () => number): [Revealable, Revealable] {
  const section: Revealable = {
    focus: () => {},
    scrollIntoView: (options?: boolean | ScrollIntoViewOptions) => { log.push(`section scroll ${JSON.stringify(options)}`); },
  };
  const heading: Revealable = {
    focus: (options?: FocusOptions) => { log.push(`heading focus ${JSON.stringify(options)}`); },
    getBoundingClientRect: () => ({ top: top() }) as DOMRect,
  };
  return [section, heading];
}

test("a smooth reveal overtaken by a layout shift is corrected once the scroll ends", () => {
  const log: string[] = [];
  const page = fakeView(log);
  // The render the pick triggers moved the section while the smooth scroll ran; the instant
  // re-scroll puts the heading back at its margin below the header.
  const [section, heading] = parts(log, () => HEADER_BOTTOM + REVEAL_GAP);
  reveal(section, heading, false, page.view);
  assert.deepEqual(log.splice(0), [
    'section scroll {"block":"start","behavior":"smooth"}',
    'heading focus {"preventScroll":true}',
    `timer ${SETTLE_MS}`,
  ]);
  page.fire("scrollend");
  assert.deepEqual(log, [
    "clear 7",
    'section scroll {"block":"start","behavior":"auto"}',
  ]);
  assert.equal(page.listening(), 0, "every listener is released after the correction");
});

test("a heading left under the pinned header is moved below it", () => {
  const log: string[] = [];
  const page = fakeView(log);
  const [section, heading] = parts(log, () => 20);
  reveal(section, heading, false, page.view);
  log.splice(0);
  page.fire("scrollend");
  assert.deepEqual(log, [
    "clear 7",
    'section scroll {"block":"start","behavior":"auto"}',
    `scrollBy 0 ${20 - HEADER_BOTTOM - REVEAL_GAP}`,
  ]);
});

test("a heading already below the header is not moved again", () => {
  const log: string[] = [];
  const page = fakeView(log);
  const [section, heading] = parts(log, () => HEADER_BOTTOM + REVEAL_GAP);
  reveal(section, heading, false, page.view);
  log.splice(0);
  page.fire("scrollend");
  assert.equal(log.filter((line) => line.startsWith("scrollBy")).length, 0);
});

test("the landing is checked even when no scrollend arrives", () => {
  const log: string[] = [];
  const page = fakeView(log);
  const [section, heading] = parts(log, () => 0);
  reveal(section, heading, false, page.view);
  log.splice(0);
  page.elapse();
  assert.deepEqual(log, [
    'section scroll {"block":"start","behavior":"auto"}',
    `scrollBy 0 ${0 - HEADER_BOTTOM - REVEAL_GAP}`,
  ]);
  assert.equal(page.listening(), 0);
});

test("a person who scrolls or types before the scroll ends keeps their place", () => {
  for (const takeover of ["wheel", "touchstart", "keydown", "pointerdown"]) {
    const log: string[] = [];
    const page = fakeView(log);
    const [section, heading] = parts(log, () => 0);
    reveal(section, heading, false, page.view);
    log.splice(0);
    page.fire(takeover);
    page.fire("scrollend");
    page.elapse();
    assert.deepEqual(log, ["clear 7"], takeover);
    assert.equal(page.listening(), 0, takeover);
  }
});

test("a started run under reduced motion is checked the same way", () => {
  const log: string[] = [];
  const page = fakeView(log);
  const [section, heading] = parts(log, () => 30);
  reveal(section, heading, true, page.view);
  assert.equal(log[0], 'section scroll {"block":"start","behavior":"auto"}');
  log.splice(0);
  page.fire("scrollend");
  assert.deepEqual(log, [
    "clear 7",
    'section scroll {"block":"start","behavior":"auto"}',
    `scrollBy 0 ${30 - HEADER_BOTTOM - REVEAL_GAP}`,
  ]);
});

test("the Compare pick and a started run both land through the same reveal", () => {
  for (const file of ["../src/experiments/compare/ComparePanel.tsx", "../src/experiments/ExperimentsPage.tsx"]) {
    const source = readFileSync(new URL(file, import.meta.url), "utf8");
    assert.match(source, /import \{ reveal \} from "\.\.?\/(\.\.\/)?reveal";/, file);
    assert.match(source, /reveal\((section|runPanel)\.current, (heading|runHeading)\.current\);/, file);
  }
});
