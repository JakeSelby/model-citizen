import { type RefObject, useLayoutEffect } from "react";

/** The pinned header's drawn height, which `styles.css` reserves when focus scrolls the page. */
export const HEADER_HEIGHT_PROPERTY = "--studio-header-measured-height";

type Measured = Pick<HTMLElement, "getBoundingClientRect">;

/** The parts of the browser the measuring uses, so a test can pass stand-ins. */
export interface HeaderView {
  root: { style: Pick<CSSStyleDeclaration, "setProperty" | "removeProperty"> };
  position(header: Measured): string;
  /** Calls `changed` whenever the header's border box changes size; returns the disconnect. */
  observe(header: Measured, changed: () => void): () => void;
}

function windowView(): HeaderView {
  return {
    root: document.documentElement,
    position: (header) => window.getComputedStyle(header as HTMLElement).position,
    observe: (header, changed) => {
      const observer = new ResizeObserver(changed);
      observer.observe(header as HTMLElement, { box: "border-box" });
      return () => observer.disconnect();
    },
  };
}

/**
 * Keeps the property equal to the header's height, and at zero while the header scrolls with the
 * page. The header wraps at some widths, so its token is only a minimum. The breakpoint that
 * unpins it also changes its width, so the size observer sees that too. Returns the cleanup.
 */
export function trackHeaderHeight(header: Measured, view: HeaderView = windowView()): () => void {
  const write = () => {
    const position = view.position(header);
    const pinned = position === "sticky" || position === "fixed";
    view.root.style.setProperty(HEADER_HEIGHT_PROPERTY,
      `${pinned ? header.getBoundingClientRect().height : 0}px`);
  };
  write();
  const stop = view.observe(header, write);
  return () => {
    stop();
    view.root.style.removeProperty(HEADER_HEIGHT_PROPERTY);
  };
}

export function useHeaderHeight(header: RefObject<HTMLElement | null>): void {
  useLayoutEffect(() => (header.current ? trackHeaderHeight(header.current) : undefined), [header]);
}
