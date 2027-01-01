// Which draft a late answer belongs to, and whether it is still wanted. A name can be discarded and
// used again while a request is out, so a draft is known by its `draft_id`.
import type { ChangesDraft } from "./model";
import { savedRevision, type SavedRevision } from "./model";

/** `draft_id` is "" while nothing has said which draft holds the name. */
export type DraftIdentity = { name: string; draft_id: string };

/** The same draft: its name, and its identity wherever both sides know it. */
export function sameDraft(a: DraftIdentity, b: DraftIdentity): boolean {
  return a.name === b.name && (!a.draft_id || !b.draft_id || a.draft_id === b.draft_id);
}

/** The listed draft that holds `name` now. */
export function draftNamed(drafts: ChangesDraft[], name: string): ChangesDraft | null {
  return drafts.find((draft) => draft.name === name) ?? null;
}

/** Numbers what the person asks for, so a slow answer can tell whether it is still the latest. */
export function latestRequest() {
  let count = 0;
  const since = (mine: number) => () => mine === count;
  return {
    /** A new request, which overtakes the ones before it. */
    ask: () => since(++count),
    /** Overtakes nothing until it succeeds, but is overtaken like any other. */
    watch: () => since(count),
  };
}

export type LatestRequest = ReturnType<typeof latestRequest>;

/** The revision to remember after a checkpoint into `draft_id`, which may no longer be the draft open. */
export function revisionSaved(
  open: ChangesDraft | null, draft_id: string, revision: string, prior: SavedRevision | null,
): SavedRevision | null {
  return open && revision && open.draft_id === draft_id ? savedRevision(open, revision, prior) : prior;
}

/** Whether discarding `gone` empties the selection, which a draft made since under its name keeps. */
export function discardCloses(selected: string, drafts: ChangesDraft[], gone: DraftIdentity): boolean {
  if (selected !== gone.name) return false;
  const holder = draftNamed(drafts, selected);
  return !holder || holder.draft_id === gone.draft_id;
}

/** What the settings editor was last asked to hold; `byName` until Changes has opened it. */
export type EditorRequest = DraftIdentity & { byName: boolean };
/** The draft open on Changes, and how often the person has picked one there. */
export type EditorSelection = { selected: DraftIdentity | null; picks: number };

/**
 * What the editor does when the selection on Changes may have moved. `claimed` is the draft whose
 * selection the editor's own load made, which asks for nothing new.
 */
export function editorStep(
  asked: EditorRequest, claimed: string, before: EditorSelection, now: EditorSelection,
): "keep" | "load" | "close" {
  if (!now.selected) return asked.name && !asked.byName ? "close" : "keep";
  const picked = now.picks !== before.picks;
  if (!picked && claimed && now.selected.draft_id === claimed) return "keep";
  if (sameDraft(asked, now.selected)) return "keep";
  // The list changed under the draft still open: the one asked for by name since is on its way.
  if (!picked && asked.byName && before.selected?.name === now.selected.name) return "keep";
  return "load";
}
