import { useLayoutEffect, useRef } from "react";
import { type Location, type NavigationType, useLocation, useNavigationType } from "react-router-dom";

import { showsFirstRun } from "../baseline/model";

export type Place = Pick<Location, "pathname" | "search" | "hash">;

/** Where a navigation leaves the page: at its top, at the section the link names, or untouched. */
export type Arrival = "top" | "section" | "stay";

/** How long a section is held in view while the page above it is still loading. */
export const HOLD_MS = 30_000;
/** A person's own scrolling or typing; after one, the page is theirs and is not moved again. */
const TAKEOVER = ["wheel", "touchstart", "keydown", "pointerdown"] as const;

/** The guided first run shares Baseline's path but is a page of its own. */
function page({ pathname, search }: Place): string {
  return showsFirstRun(search) ? `${pathname}#guide` : pathname;
}

/**
 * `previous` is null for the first page of the tab. Back and forward (`POP`) stay, because the
 * browser restores the position it kept for that entry.
 */
export function arrivalFor(previous: Place | null, next: Place, type: `${NavigationType}`): Arrival {
  if (previous && type === "POP") return "stay";
  if (next.hash.length > 1) return "section";
  return previous && page(previous) !== page(next) ? "top" : "stay";
}

function heading(within: Element | null): HTMLElement | null {
  return within?.querySelector<HTMLElement>("h1, h2, h3") ?? null;
}

/**
 * Holds the named section at the top of the view while the content above it loads, and gives
 * keyboard focus a place on the new page when the link that was followed went with the old one.
 * It ends at the person's first scroll, touch or key, or after `HOLD_MS`; returns the cleanup.
 */
function settle(main: HTMLElement, section: string | null, takeFocus: boolean): () => void {
  function place() {
    const target = section === null ? null : document.getElementById(section);
    target?.scrollIntoView({ block: "start", behavior: "auto" });
    if (!takeFocus) return;
    const active = document.activeElement;
    if (active && active !== document.body && active !== main) return;
    const title = section === null ? main.querySelector<HTMLElement>("h1") : heading(target);
    if (title && !title.hasAttribute("tabindex")) title.tabIndex = -1;
    (title ?? main).focus({ preventScroll: true });
  }
  const added = new MutationObserver(place);
  const resized = new ResizeObserver(place);
  const stop = () => {
    added.disconnect();
    resized.disconnect();
    window.clearTimeout(timer);
    for (const type of TAKEOVER) window.removeEventListener(type, stop, true);
  };
  const timer = window.setTimeout(stop, HOLD_MS);
  for (const type of TAKEOVER) window.addEventListener(type, stop, { capture: true, passive: true });
  place();
  added.observe(main, { childList: true, subtree: true });
  resized.observe(main);
  return stop;
}

/** Mounted once, in the frame. A layout effect, so a page's own scroll or focus comes after it. */
export function usePageArrival(): void {
  const location = useLocation();
  const type = useNavigationType();
  const previous = useRef<Place | null>(null);
  useLayoutEffect(() => {
    const from = previous.current;
    previous.current = location;
    const main = document.getElementById("main-content");
    const arrival = arrivalFor(from, location, type);
    if (!main || arrival === "stay") return undefined;
    // A redirect or the tab's first page followed no link, so no focus was lost; one already
    // moved to the page keeps moving with it.
    const followed = from !== null && (type === "PUSH" || document.activeElement === main);
    if (arrival === "top") {
      window.scrollTo({ left: 0, top: 0, behavior: "auto" });
      if (!followed) return undefined;
    }
    return settle(main, arrival === "section" ? location.hash.slice(1) : null, followed);
  // The key alone marks a navigation: the same link followed twice is two arrivals.
  // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [location.key]);
}
