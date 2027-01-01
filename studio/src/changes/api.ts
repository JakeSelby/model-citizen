import { type QueryClient, useQuery, useQueryClient } from "@tanstack/react-query";

import { useLiveUpdates } from "../live/LiveUpdates";

import { selectionQuery } from "../selection/api";
import type { ChangesDraft, DraftsResponse, HistoryResponse } from "./model";

async function json<T>(response: Response): Promise<T> {
  let body: (T & { error?: string; reason?: string }) | null = null;
  try {
    body = await response.json() as T & { error?: string; reason?: string };
  } catch { /* A non-JSON body is reported by status below. */ }
  if (!response.ok || body === null) throw new Error(body?.reason ?? body?.error ?? `Request failed (${response.status}).`);
  return body;
}

/** Every managed draft with its status; `citizen draft list --json` prints the same. */
export async function loadDrafts(signal?: AbortSignal): Promise<DraftsResponse> {
  return json<DraftsResponse>(await fetch("/api/changes/drafts", { credentials: "same-origin", signal }));
}

/** Every apply and rollback, newest first; `citizen draft history --json` prints the same. */
export async function loadHistory(signal?: AbortSignal): Promise<HistoryResponse> {
  return json<HistoryResponse>(await fetch("/api/changes/history", { credentials: "same-origin", signal }));
}

async function post<T>(path: string, body: Record<string, unknown>): Promise<T> {
  const session = await json<{ csrf_token: string }>(await fetch("/api/session", { credentials: "same-origin" }));
  return json<T>(await fetch(path, {
    method: "POST",
    credentials: "same-origin",
    headers: { "Content-Type": "application/json", "X-Studio-CSRF": session.csrf_token },
    body: JSON.stringify(body),
  }));
}

/** `citizen draft create NAME --source PAGE`: a new managed draft from the installed version. */
export async function createDraft(name: string, source = ""): Promise<ChangesDraft> {
  return post<ChangesDraft>("/api/changes/drafts/create", { draft: name.trim(), source });
}

export type DiscardedDraft = {
  discarded: string;
  draft_id: string;
  branch: string;
  /** Files that appeared during the removal, left on disk. */
  kept: string[];
};

/** `citizen draft discard NAME`; a refusal rejects with the CLI's own reason. */
export async function discardDraft(name: string): Promise<DiscardedDraft> {
  return post<DiscardedDraft>("/api/changes/drafts/discard", { draft: name });
}

export const draftsQuery = {
  queryKey: ["changes-drafts"] as const,
  queryFn: ({ signal }: { signal?: AbortSignal }) => loadDrafts(signal),
  staleTime: 10_000,
};

export const historyQuery = {
  queryKey: ["changes-history"] as const,
  queryFn: ({ signal }: { signal?: AbortSignal }) => loadHistory(signal),
  staleTime: 10_000,
};

/**
 * The live-update topic an apply or a rollback raises, from the Studio or the CLI alike: both
 * rewrite the live configuration. The watcher sees no draft worktree, so a page that makes or
 * saves a draft calls `refreshChanges` itself.
 */
export const CHANGES_LIVE_TOPICS = ["configure"];

/** Mark the drafts, the history and the selection in force stale: a mounted list reads again, any other on its next mount. */
export async function refreshChanges(queries: QueryClient): Promise<void> {
  await Promise.all([
    queries.invalidateQueries({ queryKey: draftsQuery.queryKey }),
    queries.invalidateQueries({ queryKey: historyQuery.queryKey }),
    queries.invalidateQueries({ queryKey: selectionQuery.queryKey }),
  ]);
}

/** Keep the Changes reads current on the Studio's live updates; mounted once, in the frame. */
export function useChangesLiveRefresh(): void {
  const queries = useQueryClient();
  useLiveUpdates(CHANGES_LIVE_TOPICS, () => { void refreshChanges(queries); });
}

export type DraftsState = {
  drafts: ChangesDraft[];
  status: "loading" | "error" | "ready";
  error: string;
  /** Read the list again, as after an apply, test or rollback elsewhere. */
  refresh: () => Promise<void>;
  /** Create a draft and refresh the list; resolves to the new draft, rejects with the refusal. */
  create: (name: string, source?: string) => Promise<ChangesDraft>;
};

/**
 * The managed drafts, for the Changes inbox and for any page that picks or creates a draft
 * (`DraftPicker`). One cached read is shared by every caller on the page.
 */
export function useDrafts(): DraftsState {
  const queries = useQueryClient();
  const read = useQuery(draftsQuery);
  const refresh = () => refreshChanges(queries);
  return {
    drafts: read.data?.drafts ?? [],
    status: read.isError ? "error" : read.isPending ? "loading" : "ready",
    error: read.error instanceof Error ? read.error.message : "",
    refresh,
    create: async (name, source = "") => {
      const created = await createDraft(name, source);
      await refresh();
      return created;
    },
  };
}

export function useHistory() {
  return useQuery(historyQuery);
}
