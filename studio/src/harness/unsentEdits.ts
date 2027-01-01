// Each Harness page's unsent Settings edits, held in memory so opening another page keeps them.
// They end with a send, with Discard, or with the browser tab.
import { sameDraft, type DraftIdentity } from "../changes/draftIdentity";
import { withoutSent, type DraftChange, type SettingEdits } from "./model";

export type HeldEdits = {
  edits: SettingEdits;
  /** The draft picked for them, which the page's own nav link does not carry. */
  draft: string;
  /** Which draft held that name; "" until the draft list is read. */
  draft_id: string;
};

const held = new Map<string, HeldEdits>();

export function heldEdits(surface: string): HeldEdits {
  return held.get(surface) ?? { edits: {}, draft: "", draft_id: "" };
}

export function holdEdits(surface: string, edits: SettingEdits, draft: string, draft_id: string): void {
  if (Object.keys(edits).length) held.set(surface, { edits, draft, draft_id });
  else held.delete(surface);
}

/** A send that reached `draft` ("" when each change made its own), from `surface`'s page. */
export type SentEdits = { surface: string; draft: string; draft_id: string; changes: DraftChange[] };

const listeners = new Set<(sent: SentEdits) => void>();

/** Hear of finished sends, which can outlive the page that started them. */
export function onSent(listener: (sent: SentEdits) => void): () => void {
  listeners.add(listener);
  return () => { listeners.delete(listener); };
}

/** Whether edits bound for `draft` are the ones this send took there, and not to an earlier draft of that name. */
export function reached(sent: SentEdits, draft: string, draft_id: string): boolean {
  return sameDraft({ name: sent.draft, draft_id: sent.draft_id }, { name: draft, draft_id });
}

/** Drop the sent edits, held or on a page, only where they are still bound for the draft they reached. */
export function settleSent(sent: SentEdits): void {
  const item = held.get(sent.surface);
  if (item && reached(sent, item.draft, item.draft_id)) {
    holdEdits(sent.surface, withoutSent(item.edits, sent.changes), item.draft, item.draft_id);
  }
  for (const listener of listeners) listener(sent);
  // A send can settle with nothing on screen to show it; the timeline does.
  performance.mark("studio-send-settled");
}

/** A discarded draft can no longer take edits: they stay, waiting for another pick. */
export function releaseDraft(gone: DraftIdentity): void {
  for (const [surface, item] of held) {
    if (sameDraft({ name: item.draft, draft_id: item.draft_id }, gone)) held.set(surface, { ...item, draft: "", draft_id: "" });
  }
}
