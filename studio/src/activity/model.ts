export type ActivityEntry = {
  id: string;
  timestamp: string;
  source: "decision-log" | "studio-action";
  kind: string;
  title: string;
  outcome: string;
  reason: string;
  actor: string;
  session: string;
  repository: string;
  hook: string;
  grade: string;
  command: string;
  draft: string;
  files: string[];
  evidence_href: string;
  evidence_label: string;
  /** The journal id of a Studio apply or rollback, or "". */
  apply_id: string;
  /** The id `citizen draft rollback` takes when this entry can be rolled back, or "". */
  rollback_target: string;
};

/** Where a decision's module evidence opens: the Sources page's module browser. */
const SOURCES_MODULES = "/harness/sources/modules";

/**
 * The text of an entry's evidence link. A module link names the page it opens, Sources, whatever
 * older page name the engine's label still carries.
 */
export function evidenceLabel(entry: Pick<ActivityEntry, "evidence_href" | "evidence_label" | "hook">): string {
  const href = entry.evidence_href;
  if (entry.hook && (href === SOURCES_MODULES || href.startsWith(SOURCES_MODULES + "?"))) {
    return `Open ${entry.hook} in Sources`;
  }
  return entry.evidence_label || "Open source evidence";
}

export type ActivitySource = {
  id: "decision-log" | "ownership-journal";
  status: "current" | "partial" | "empty" | "failed";
  message: string;
};

/** How far back to look: whole UTC days as YYYY-MM-DD, both included, and text in the command. */
export type ActivityReach = { since: string; until: string; search: string };

export const EMPTY_REACH: ActivityReach = { since: "", until: "", search: "" };

export function hasReach({ since, until, search }: ActivityReach): boolean {
  return Boolean(since || until || search.trim());
}

/** Why a reach cannot be asked for, or "". */
export function reachError({ since, until }: ActivityReach): string {
  return since && until && since > until ? "From must not be after To." : "";
}

export type ActivityFilters = {
  session: string;
  repository: string;
  hook: string;
  outcome: string;
} & ActivityReach;

export type ScanEnd = "since" | "oldest" | "";

export type ActivityPage = {
  schema_version: number;
  entries: ActivityEntry[];
  next_cursor: string;
  /** When the oldest decision kept in the log was recorded, or "". */
  oldest: string;
  /** What the decision scan read back to: the first day asked for, the oldest decision kept, or ""
   * while older ones remain or some could not be read. */
  end: ScanEnd;
  next_command: string;
  sources: ActivitySource[];
  filters: ActivityFilters;
  command: string;
};

export const EMPTY_FILTERS: ActivityFilters = {
  session: "",
  repository: "",
  hook: "",
  outcome: "",
  ...EMPTY_REACH,
};

/** The grade beside an outcome, or "" for a row recorded without one. */
export function gradeLabel(grade: string): string {
  return /^\d$/.test(grade) ? `grade ${grade}` : "";
}

/** What the end of the list means, once nothing older is left to load. */
export function endOfList(page: Pick<ActivityPage, "next_cursor" | "oldest" | "end" | "filters">): string {
  return page.next_cursor ? "" : scanEnd(page.end, page.oldest, page.filters.since);
}

/** One sentence for where a finished scan stopped, or "" when it did not finish. */
export function scanEnd(end: ScanEnd, oldest: string, since: string): string {
  if (end === "since") return `Read back to ${since}, the first day asked for.`;
  return end === "oldest" ? `Reached the oldest decision kept in the log, from ${oldest.slice(0, 10)}.` : "";
}

export function mergeEntries(current: ActivityEntry[], next: ActivityEntry[]): ActivityEntry[] {
  const seen = new Set(current.map(({ id }) => id));
  return [...current, ...next.filter(({ id }) => !seen.has(id))];
}

const SOURCE_SEVERITY: Record<ActivitySource["status"], number> = {
  current: 0,
  empty: 1,
  partial: 2,
  failed: 3,
};

export function mergeSources(
  current: ActivitySource[],
  next: ActivitySource[],
): ActivitySource[] {
  const prior = new Map(current.map((source) => [source.id, source]));
  return next.map((source) => {
    const existing = prior.get(source.id);
    if (!existing) return source;
    // A healthy source speaks for the newest page; a problem on any page stays in view.
    return existing.status !== "current" && SOURCE_SEVERITY[existing.status] >= SOURCE_SEVERITY[source.status]
      ? existing
      : source;
  });
}

export function continuationLabel(entries: ActivityEntry[]): string {
  return entries.length ? "Load older entries" : "Search older activity";
}

export function activityTone(outcome: string): "success" | "warning" | "danger" | "neutral" {
  if (outcome === "refused" || outcome === "failed") return "danger";
  if (outcome === "confirmation-required" || outcome === "partial") return "warning";
  if (outcome === "allowed" || outcome === "completed") return "success";
  return "neutral";
}

export type ActivityRequest = { generation: number; signal: AbortSignal };

export class ActivityRequestGate {
  private current = 0;
  private controller: AbortController | null = null;

  next(): ActivityRequest {
    this.controller?.abort();
    this.current += 1;
    this.controller = new AbortController();
    return { generation: this.current, signal: this.controller.signal };
  }

  accepts(generation: number): boolean {
    return generation === this.current;
  }

  cancel(generation: number): void {
    if (!this.accepts(generation)) return;
    this.invalidate();
  }

  invalidate(): void {
    this.controller?.abort();
    this.current += 1;
  }
}
