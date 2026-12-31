/** Unsaved module text kept when the editor switches to another module: the text, and the
 * canonical text, digest and revision it was edited from. */
export type RetainedBuffer = { content: string; saved: string; sourceDigest: string; revision: string };

/** What the editor opens with after a module's canonical load. */
export type OpenedBuffer = RetainedBuffer & { restored: boolean };

export function bufferKey(draft: string, moduleKey: string): string {
  return JSON.stringify([draft, moduleKey]);
}

/**
 * The buffer to open for a module: its retained unsaved text when there is some, else the
 * canonical text. Retained text edited from the canonical text still current is rebased on it;
 * text edited from an older version keeps that base, so saving it is refused as stale and the
 * explicit reload decides, as for any external change.
 */
export function openedBuffer(
  retained: RetainedBuffer | undefined,
  canonical: { content: string; sourceDigest: string; revision: string },
): OpenedBuffer {
  const fresh = { content: canonical.content, saved: canonical.content, sourceDigest: canonical.sourceDigest, revision: canonical.revision };
  if (!retained || retained.content === canonical.content) return { ...fresh, restored: false };
  if (retained.saved === canonical.content) return { ...fresh, content: retained.content, restored: true };
  return { ...retained, restored: true };
}

/**
 * The revision a save that finished after the editor moved to another module still publishes:
 * the checkpoint was made, so the shared revision follows it while the draft is the same and the
 * shared revision is still the one the save was based on. Another draft's save publishes nothing.
 */
export function revisionAfterSwitch(
  saved: { draft: string; base: string; result: string | null },
  live: { draft: string; revision: string },
): string | null {
  if (!saved.result || saved.draft !== live.draft || live.revision !== saved.base) return null;
  return saved.result;
}

/** Whether text typed while a reload was reading must be kept rather than replaced. */
export function keepsNewerBuffer(atStart: string, live: string): boolean {
  return atStart !== live;
}
