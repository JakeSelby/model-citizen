/** The parts of an element `reveal` uses, so a test can pass a stand-in. */
export type Revealable = Pick<HTMLElement, "focus"> & Partial<Pick<HTMLElement, "scrollIntoView">>;

export function prefersReducedMotion(): boolean {
  return typeof window !== "undefined" && typeof window.matchMedia === "function"
    && window.matchMedia("(prefers-reduced-motion: reduce)").matches;
}

/**
 * Brings a section the person just asked for into view and moves focus to its heading. The
 * scroll is smooth unless reduced motion is asked for; focus never scrolls on its own, so the
 * one scroll decides where the page lands. Call it only for the person's own action, never for
 * a page load or a live update.
 */
export function reveal(section: Revealable | null, heading: Revealable | null,
  reducedMotion: boolean = prefersReducedMotion()): void {
  if (!section || !heading) return;
  section.scrollIntoView?.({ block: "start", behavior: reducedMotion ? "auto" : "smooth" });
  heading.focus({ preventScroll: true });
}
