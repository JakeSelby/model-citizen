import { useQuery } from "@tanstack/react-query";

import { loadDraftSelection, type SelectionControls } from "../../configure/api";
import { usePeriods } from "../../harness/api";
import { HarnessPage, type SettingsState } from "../../harness/HarnessPage";
import type { DraftChange, PeriodRow } from "../../harness/model";
import { useLoadedDraft } from "../../harness/selectedDraft";
import { selectionQuery } from "../../selection/api";
import type { SelectionReport } from "../../selection/model";
import {
  saveStanceDraft, settingRowsFromControls, settingRowsFromSelection, STANCE_FIELDS, STANCE_METRICS,
  STANCES_SURFACE,
} from "./stancesModel";

export const STANCES_QUESTION = "One variant per stance decides how the agent works for you. Efficacy is always shown against the variant that was in effect.";

type LoadedDraft = { name: string; draft_id?: string; revision: string; controls: SelectionControls };

/**
 * The Settings tab's rows: with no draft loaded, the selection in force, read-only; a loaded draft
 * edits its own. Past periods only date the last change, so the tab does not wait for them.
 */
export function stanceSettings(
  selection: { isPending: boolean; isError: boolean; error?: Error | null; data?: SelectionReport },
  draft: LoadedDraft | null,
  periods: PeriodRow[] = [],
): SettingsState {
  if (draft) return { state: "ready", rows: settingRowsFromControls(draft.controls, periods) };
  if (selection.isError) return { state: "error", message: selection.error?.message ?? "The selection in force could not be read." };
  if (!selection.data) return { state: "loading" };
  return { state: "ready", rows: settingRowsFromSelection(selection.data, periods) };
}

/** The draft's selection controls, which the Settings tab edits. */
export async function readStanceDraft(requested: string): Promise<LoadedDraft> {
  const result = await loadDraftSelection(requested);
  if (result.status !== "ready") throw new Error(result.message || "The draft is unavailable.");
  return { name: result.draft.name ?? requested, draft_id: result.draft.draft_id, revision: result.draft.revision ?? "", controls: result.controls };
}

/** Stances: each stance's variant periods on Efficacy; its selected variant on Settings. */
export function StancesPage() {
  const periods = usePeriods(STANCES_SURFACE);
  const selection = useQuery(selectionQuery);
  const { draft, loading, error, reload } = useLoadedDraft(readStanceDraft);

  async function onDraft(changes: DraftChange[], name: string) {
    if (!draft || draft.name !== name) throw new Error("Wait for the draft to load before saving.");
    await saveStanceDraft(draft.name, draft.revision, changes);
    await reload();
    return draft.draft_id;
  }

  const settings = stanceSettings(selection, draft, periods.data?.rows);

  return <HarnessPage surface={STANCES_SURFACE} title="Stances" question={STANCES_QUESTION} itemNoun="Stance"
    metrics={STANCE_METRICS} fields={STANCE_FIELDS} settings={settings} onDraft={onDraft}
    draftLoading={loading} draftError={error} />;
}
