/** The parts of an element `reveal` uses, so a test can pass a stand-in. */
export type Revealable = Pick<HTMLElement, "focus">
  & Partial<Pick<HTMLElement, "scrollIntoView" | "getBoundingClientRect" | "isConnected">>;

/** The parts of the window `reveal` uses to check where the page landed. */
export interface RevealView {
  addEventListener(type: string, listener: () => void, options?: AddEventListenerOptions): void;
  removeEventListener(type: string, listener: () => void): void;
  setTimeout(handler: () => void, ms: number): unknown;
  clearTimeout(id: unknown): void;
  scrollBy(left: number, top: number): void;
  /** The bottom edge, in viewport pixels, of whatever stays pinned over the top of the page. */
  coveredTop(): number;
}

/** Room left between the pinned header and a revealed heading, matching `--studio-space-4`. */
export const REVEAL_GAP = 16;
/** How long to wait for `scrollend` before checking the landing anyway. */
export const SETTLE_MS = 1000;
/** A person's own scrolling or typing; after one, the page is theirs and is not corrected. */
const TAKEOVER = ["wheel", "touchstart", "keydown", "pointerdown"] as const;

export function prefersReducedMotion(): boolean {
  return typeof window !== "undefined" && typeof window.matchMedia === "function"
    && window.matchMedia("(prefers-reduced-motion: reduce)").matches;
}

function windowView(): RevealView | null {
  if (typeof window === "undefined" || typeof document === "undefined") return null;
  return {
    addEventListener: (type, listener, options) => window.addEventListener(type, listener, options),
    removeEventListener: (type, listener) => window.removeEventListener(type, listener),
    setTimeout: (handler, ms) => window.setTimeout(handler, ms),
    clearTimeout: (id) => window.clearTimeout(id as number),
    scrollBy: (left, top) => window.scrollBy({ left, top, behavior: "auto" }),
    coveredTop: () => {
      const header = document.querySelector<HTMLElement>(".studio-header");
      if (!header) return 0;
      const position = window.getComputedStyle(header).position;
      return position === "fixed" || position === "sticky" ? header.getBoundingClientRect().bottom : 0;
    },
  };
}

/**
 * Brings a section the person just asked for into view and moves focus to its heading. The
 * scroll is smooth unless reduced motion is asked for; focus never scrolls on its own, so the
 * one scroll decides where the page lands. Call it only for the person's own action, never for
 * a page load or a live update.
 *
 * A smooth scroll fixes its destination when it starts, so content above the section that grows
 * or shrinks while it runs (the render the same action triggers, slower on a loaded machine)
 * leaves the heading short of its place or under the pinned header. Once the scroll ends the
 * landing is therefore checked and corrected with one instant jump, unless the person has
 * scrolled, touched or typed in the meantime, a later reveal has started, or the section has
 * left the page (a detached heading measures as the top of the viewport).
 */
export function reveal(section: Revealable | null, heading: Revealable | null,
  reducedMotion: boolean = prefersReducedMotion(), view: RevealView | null = windowView()): void {
  if (!section || !heading) return;
  section.scrollIntoView?.({ block: "start", behavior: reducedMotion ? "auto" : "smooth" });
  heading.focus({ preventScroll: true });
  if (view) settleAfterScroll(section, heading, view);
}

/** Drops the correction still waiting from the reveal before this one. */
let dropPending: (() => void) | null = null;

function settleAfterScroll(section: Revealable, heading: Revealable, view: RevealView): void {
  dropPending?.();
  let timer: unknown = null;
  const stop = () => {
    if (dropPending === stop) dropPending = null;
    view.removeEventListener("scrollend", settle);
    for (const type of TAKEOVER) view.removeEventListener(type, stop);
    if (timer !== null) view.clearTimeout(timer);
    timer = null;
  };
  function settle() {
    stop();
    if (section.isConnected === false || heading.isConnected === false) return;
    section.scrollIntoView?.({ block: "start", behavior: "auto" });
    const top = heading.getBoundingClientRect?.().top;
    if (top === undefined) return;
    const floor = view.coveredTop() + REVEAL_GAP;
    if (top < floor) view.scrollBy(0, top - floor);
  }
  view.addEventListener("scrollend", settle, { once: true });
  for (const type of TAKEOVER) view.addEventListener(type, stop, { once: true, passive: true });
  timer = view.setTimeout(() => { timer = null; settle(); }, SETTLE_MS);
  dropPending = stop;
}
