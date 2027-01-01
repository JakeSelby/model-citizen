import type { EvidenceTone } from "../components/evidence";

/** One journalled apply or rollback, as `GET /api/changes/history` and `citizen draft history` print it. */
export type ChangeEntry = {
  apply_id: string;
  kind: "apply" | "rollback";
  status: "completed" | "failed" | "recovered" | "abandoned" | "open";
  draft: string;
  draft_id: string;
  revision: string;
  ts: string;
  actor: string;
  reverses: string;
};

export type DraftStatus = "open" | "tested" | "applied" | "rolled back";

/** One draft in the inbox, as `GET /api/changes/drafts` and `citizen draft list` print it. */
export type ChangesDraft = {
  draft_id: string;
  name: string;
  path: string;
  branch: string;
  base: string;
  revision: string;
  behind_by: number | null;
  behind_installed: boolean;
  created_at: string;
  source: string;
  status: DraftStatus;
  /** A test run of the current revision succeeded, whatever the status. */
  tested: boolean;
  tests: number;
  applied: ChangeEntry | null;
  rolled_back: ChangeEntry | null;
};

export type DraftsResponse = { schema_version: number; drafts: ChangesDraft[] };
export type HistoryResponse = { schema_version: number; entries: ChangeEntry[] };

// The steps a draft passes through, in order; a rolled-back draft has passed Applied and come back.
export const STEPS: ReadonlyArray<{ status: DraftStatus; label: string }> = [
  { status: "open", label: "Drafted" },
  { status: "tested", label: "Tested" },
  { status: "applied", label: "Applied" },
  { status: "rolled back", label: "Rolled back" },
];

/** A checkpoint saved from this page, and the revisions the draft had before it. */
export type SavedRevision = { draft_id: string; revision: string; before: string[] };

/** `draft` was just saved at `revision`; an earlier save the list has not shown yet is kept in mind. */
export function savedRevision(draft: ChangesDraft, revision: string, prior: SavedRevision | null): SavedRevision {
  const earlier = prior?.draft_id === draft.draft_id ? [...prior.before, prior.revision] : [];
  return { draft_id: draft.draft_id, revision, before: [...earlier, draft.revision].filter((item) => item !== revision) };
}

/** The draft's revision now: the one just saved until the list has caught up with it, then the list's. */
export function currentRevision(draft: ChangesDraft, saved: SavedRevision | null): string {
  return saved?.draft_id === draft.draft_id && saved.before.includes(draft.revision) ? saved.revision : draft.revision;
}

export type DraftStep = { label: string; reached: boolean; current: boolean };

/** The draft's steps so far. A test is optional, so a draft past it says when none ran. */
export function draftSteps(draft: ChangesDraft): DraftStep[] {
  const at = STEPS.findIndex((step) => step.status === draft.status);
  return (draft.status === "rolled back" ? STEPS : STEPS.slice(0, 3)).map((step, index) => {
    const skipped = step.status === "tested" && index < at && !draft.tested;
    return { label: skipped ? "Not tested" : step.label, reached: index <= at && !skipped, current: index === at };
  });
}

/** The steps' accessible name: the status, and that nothing tested a draft that went past it. */
export function stepsLabel(draft: ChangesDraft): string {
  const untested = draftSteps(draft).some((step) => step.label === "Not tested");
  return `${draft.name}: ${statusLabel(draft.status)}${untested ? ", not tested" : ""}`;
}

const TONES: Record<DraftStatus, EvidenceTone> = {
  open: "neutral", tested: "info", applied: "success", "rolled back": "warning",
};

export function statusTone(status: DraftStatus): EvidenceTone {
  return TONES[status] ?? "neutral";
}

export function statusLabel(status: DraftStatus): string {
  return STEPS.find((step) => step.status === status)?.label ?? status;
}

/** Drafts still waiting on you (open or tested) first, then those applied or rolled back. */
export function inboxGroups(drafts: ChangesDraft[]): { waiting: ChangesDraft[]; settled: ChangesDraft[] } {
  const newest = [...drafts].sort((a, b) => b.created_at.localeCompare(a.created_at) || a.name.localeCompare(b.name));
  return {
    waiting: newest.filter((draft) => draft.status === "open" || draft.status === "tested"),
    settled: newest.filter((draft) => draft.status === "applied" || draft.status === "rolled back"),
  };
}

/** The apply a rollback from the inbox would reverse: the draft's latest apply, while it is in effect. */
export function rollbackTarget(draft: ChangesDraft): string {
  return draft.status === "applied" && draft.applied ? draft.applied.apply_id : "";
}

/** Whether a history row can be rolled back from the Studio: a completed apply or rollback. */
export function canUndo(entry: ChangeEntry): boolean {
  return entry.status === "completed";
}

export function entryLabel(entry: ChangeEntry): string {
  if (entry.kind === "rollback") return `Rolled back ${entry.reverses.slice(0, 12)} of ${entry.draft || "a draft"}`;
  return `Applied ${entry.draft || "a draft"}`;
}

export function shortTime(value: string): string {
  const parsed = Date.parse(value);
  if (Number.isNaN(parsed)) return value || "unknown time";
  return new Date(parsed).toISOString().slice(0, 16).replace("T", " ") + " UTC";
}

// The rule `citizen draft create` applies to a name (`drafts.NAME`).
const NAME = /^[A-Za-z0-9][A-Za-z0-9._-]*$/;

/** Why a new draft name cannot be created, or "" when it can. */
export function newDraftError(name: string, drafts: ChangesDraft[]): string {
  const trimmed = name.trim();
  if (!trimmed) return "Name the new draft.";
  if (!NAME.test(trimmed)) return "Use letters, numbers, dots, underscores and hyphens, starting with a letter or number.";
  if (drafts.some((draft) => draft.name === trimmed)) return draftExistsMessage(trimmed);
  return "";
}

/** The sentence for a taken name, whether the list showed it or the server refused it (`draft-exists`). */
export function draftExistsMessage(name: string): string {
  return `A draft named ${name.trim()} already exists; pick it instead.`;
}

/** The picker's options: every draft, newest first, labelled with its status. */
export function pickerOptions(drafts: ChangesDraft[]): { value: string; label: string }[] {
  const { waiting, settled } = inboxGroups(drafts);
  return [...waiting, ...settled].map((draft) => ({ value: draft.name, label: `${draft.name} (${statusLabel(draft.status).toLowerCase()})` }));
}
