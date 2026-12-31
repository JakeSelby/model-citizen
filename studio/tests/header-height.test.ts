import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";

import { HEADER_HEIGHT_PROPERTY, trackHeaderHeight, type HeaderView } from "../src/shell/headerHeight.ts";

/** A header and page stand-in: the test sets the height and position, and fires the resize. */
function fakePage(height: number, position = "sticky") {
  const written = new Map<string, string>();
  const watching = new Set<() => void>();
  const page = { height, position };
  const header = { getBoundingClientRect: () => ({ height: page.height }) as DOMRect };
  const view: HeaderView = {
    root: { style: {
      setProperty: (name, value) => { written.set(name, String(value)); },
      removeProperty: (name) => { const old = written.get(name) ?? ""; written.delete(name); return old; },
    } },
    position: () => page.position,
    observe: (_header, changed) => { watching.add(changed); return () => { watching.delete(changed); }; },
  };
  return {
    page, header, view,
    reserved: () => written.get(HEADER_HEIGHT_PROPERTY),
    resize: () => { for (const changed of watching) changed(); },
    observing: () => watching.size,
  };
}

test("the reserved height is the header's own, and follows it when the header wraps", () => {
  const { page, header, view, reserved, resize } = fakePage(52);
  trackHeaderHeight(header, view);
  assert.equal(reserved(), "52px");
  page.height = 64.5;
  resize();
  assert.equal(reserved(), "64.5px");
});

test("a fixed header is reserved for, and one that scrolls with the page is not", () => {
  const { page, header, view, reserved, resize } = fakePage(72.5, "static");
  trackHeaderHeight(header, view);
  assert.equal(reserved(), "0px");
  page.position = "fixed";
  resize();
  assert.equal(reserved(), "72.5px");
  page.position = "static";
  resize();
  assert.equal(reserved(), "0px");
});

test("unmounting stops the observer and leaves the token as the reserved height", () => {
  const { header, view, reserved, observing } = fakePage(52);
  const stop = trackHeaderHeight(header, view);
  assert.equal(observing(), 1);
  stop();
  assert.equal(observing(), 0);
  assert.equal(reserved(), undefined);
});

test("in the browser, a ResizeObserver watches the border box and is disconnected", () => {
  const calls: string[] = [];
  const globals: Record<string, unknown> = {
    document: { documentElement: { style: {
      setProperty: (name: string, value: string) => { calls.push(`${name}: ${value}`); },
      removeProperty: () => "",
    } } },
    window: { getComputedStyle: () => ({ position: "sticky" }) },
    ResizeObserver: class {
      observe(_node: unknown, options: ResizeObserverOptions) { calls.push(`observe ${options.box}`); }
      disconnect() { calls.push("disconnect"); }
    },
  };
  const before = Object.keys(globals).map((name) => [name, Object.getOwnPropertyDescriptor(globalThis, name)] as const);
  for (const [name, value] of Object.entries(globals)) Object.defineProperty(globalThis, name, { value, configurable: true });
  try {
    trackHeaderHeight({ getBoundingClientRect: () => ({ height: 52 }) as DOMRect })();
  } finally {
    for (const [name, old] of before) {
      if (old) Object.defineProperty(globalThis, name, old);
      else Reflect.deleteProperty(globalThis, name);
    }
  }
  assert.deepEqual(calls, [`${HEADER_HEIGHT_PROPERTY}: 52px`, "observe border-box", "disconnect"]);
});

test("the shell measures its header, and the page reserves that height with the token before it", () => {
  const app = readFileSync(new URL("../src/StudioApp.tsx", import.meta.url), "utf8");
  assert.match(app, /useHeaderHeight\(header\);/);
  assert.match(app, /<AppShell\.Header className="studio-header" ref=\{header\}>/);
  const css = readFileSync(new URL("../src/styles.css", import.meta.url), "utf8");
  assert.ok(css.includes(`html { scroll-padding-top: var(${HEADER_HEIGHT_PROPERTY}, var(--studio-header-height)); }`));
});
