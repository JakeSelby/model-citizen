// Each Harness page's unsent Settings edits, held in memory so opening another page keeps them.
// They end with a send, with Discard, or with the browser tab.
import type { SettingEdits } from "./model";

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

/** A discarded draft can no longer take edits: they stay, waiting for another pick. */
export function releaseDraft(name: string): void {
  for (const [surface, item] of held) if (item.draft === name) held.set(surface, { ...item, draft: "" });
}
