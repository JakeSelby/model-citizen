// Each Harness page's unsent Settings edits, held in memory so opening another page keeps them.
// They end with a send, with Discard, or with the browser tab.
import { withoutSent, type DraftChange, type SettingEdits } from "./model";

export type HeldEdits = {
  edits: SettingEdits;
  /** The draft picked for them, which the page's own nav link does not carry. */
  draft: string;
};

const held = new Map<string, HeldEdits>();

export function heldEdits(surface: string): HeldEdits {
  return held.get(surface) ?? { edits: {}, draft: "" };
}

export function holdEdits(surface: string, edits: SettingEdits, draft: string): void {
  if (Object.keys(edits).length) held.set(surface, { edits, draft });
  else held.delete(surface);
}

/** A send that reached `draft` ("" when each change made its own), from `surface`'s page. */
export type SentEdits = { surface: string; draft: string; changes: DraftChange[] };

const listeners = new Set<(sent: SentEdits) => void>();

/** Hear of finished sends, which can outlive the page that started them. */
export function onSent(listener: (sent: SentEdits) => void): () => void {
  listeners.add(listener);
  return () => { listeners.delete(listener); };
}

/** Drop the sent edits, held or on a page, only where they are still bound for the draft they reached. */
export function settleSent(sent: SentEdits): void {
  const item = held.get(sent.surface);
  if (item && item.draft === sent.draft) holdEdits(sent.surface, withoutSent(item.edits, sent.changes), item.draft);
  for (const listener of listeners) listener(sent);
}

/** A discarded draft can no longer take edits: they stay, waiting for another pick. */
export function releaseDraft(name: string): void {
  for (const [surface, item] of held) if (item.draft === name) held.set(surface, { ...item, draft: "" });
}
