// The draft a Harness page's Settings tab saves into. It lives in the URL as `?draft=NAME`, so the
// shared frame's picker and the page that reads the draft's contents agree on one selection.
import { useQuery } from "@tanstack/react-query";
import { useEffect, useRef, useState } from "react";
import { useSearchParams } from "react-router-dom";

import { draftsQuery } from "../changes/api";
import { draftNamed, sameDraft, type DraftIdentity } from "../changes/draftIdentity";
import { loadDraftSelection, saveDraftSelection } from "../configure/api";

export const DRAFT_PARAM = "draft";

export function selectedDraft(search: string | URLSearchParams): string {
  const params = typeof search === "string" ? new URLSearchParams(search) : search;
  return params.get(DRAFT_PARAM)?.trim() ?? "";
}

/** The query string with `name` selected, keeping every other parameter; "" clears it. */
export function withDraft(search: string | URLSearchParams, name: string): URLSearchParams {
  const next = new URLSearchParams(search);
  if (name.trim()) next.set(DRAFT_PARAM, name.trim());
  else next.delete(DRAFT_PARAM);
  return next;
}

/** The draft's card in the Changes inbox. */
export function changesHref(name: string): string {
  return `/changes?${DRAFT_PARAM}=${encodeURIComponent(name)}`;
}

export function useSelectedDraft(): string {
  const [params] = useSearchParams();
  return selectedDraft(params);
}

/** Which draft holds `name`, from the list the picker reads; "" until it is read. */
export function useDraftId(name: string): string {
  const read = useQuery({ ...draftsQuery, enabled: Boolean(name) });
  return draftNamed(read.data?.drafts ?? [], name)?.draft_id ?? "";
}

export type LoadedDraftState<T> = {
  draft: T | null;
  loading: boolean;
  error: string;
  /** Read the selected draft again, as after a save. */
  reload: () => Promise<void>;
};

/**
 * The selected draft's contents, read through `read` whenever the selection changes or another
 * draft takes its name. A failed read clears the contents and keeps the refusal to show beside
 * the picker. Only the newest read lands, and a reload for a draft left since reads nothing.
 */
export function useLoadedDraft<T>(read: (name: string) => Promise<T>): LoadedDraftState<T> {
  const name = useSelectedDraft();
  const draftId = useDraftId(name);
  const selected = useRef(name);
  selected.current = name;
  const newest = useRef(0);
  const seen = useRef<DraftIdentity | null>(null);
  const [draft, setDraft] = useState<T | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");

  // A newly selected draft drops the last one's contents at once; a reload keeps them meanwhile.
  async function load(requested: string, fresh = false) {
    if (requested !== selected.current) return;
    const mine = ++newest.current;
    const live = () => mine === newest.current;
    if (fresh || !requested) setDraft(null);
    if (!requested) {
      setError("");
      setLoading(false);
      return;
    }
    setLoading(true);
    setError("");
    try {
      const loaded = await read(requested);
      if (live()) setDraft(loaded);
    } catch (reason) {
      if (!live()) return;
      setDraft(null);
      setError(reason instanceof Error ? reason.message : String(reason));
    } finally {
      if (live()) setLoading(false);
    }
  }

  useEffect(() => {
    const before = seen.current;
    const same = before !== null && sameDraft(before, { name, draft_id: draftId });
    seen.current = { name, draft_id: draftId || (same ? before.draft_id : "") };
    if (!same) void load(name, true);
    // `read` is a module-level function on every page; only the selection triggers a read.
  }, [name, draftId]);
  useEffect(() => () => {
    newest.current += 1;
    seen.current = null;
  }, []);

  return { draft, loading, error, reload: () => load(name) };
}

export type SelectionDraftApi = {
  read: typeof loadDraftSelection;
  save: typeof saveDraftSelection;
};

const SELECTION_API: SelectionDraftApi = { read: loadDraftSelection, save: saveDraftSelection };

/**
 * Checkpoint `<kind>.<unit>` switch changes into `draft` through the selection save route, against
 * the draft's current revision. An unchanged save is success; a refusal throws its message.
 * Resolves to the `draft_id` it reached, "" when there was nothing to save.
 */
export async function saveSelectionToDraft(
  draft: string, changes: Record<string, string>,
  api: SelectionDraftApi = SELECTION_API, key: () => string = () => crypto.randomUUID(),
): Promise<string> {
  if (!Object.keys(changes).length) return "";
  const current = await api.read(draft);
  if (current.status !== "ready") throw new Error(current.message || "The draft is unavailable.");
  const saved = await api.save(draft, current.draft.revision ?? "", key(), changes);
  if (!saved.unchanged && !saved.saved) throw new Error(saved.error || "The draft refused the change.");
  return saved.result?.draft_id ?? current.draft.draft_id ?? "";
}
