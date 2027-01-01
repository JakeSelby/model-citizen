import { Anchor, Code, Stack, Tabs, Text, Title } from "@mantine/core";
import { useEffect, useRef, useState, type ReactNode } from "react";
import { Link, useSearchParams } from "react-router-dom";

import { DraftPicker } from "../changes/DraftPicker";
import { restoreFocus } from "../components/focus";
import { EvidenceState } from "../components/StudioKit";
import { usePeriods } from "./api";
import { EfficacyTable } from "./EfficacyTable";
import {
  draftChanges, efficacySummary, metricColumns, parseTab, settingsSummary, tabSearch, withEdit, withoutSent,
  type DraftChange, type HarnessTab, type Loadable, type MetricColumn, type PeriodRow,
  type SettingEdits, type SettingField, type SettingRow,
} from "./model";
import { changesHref, selectedDraft, useDraftId, withDraft } from "./selectedDraft";
import { pendingLabel, SettingsTable } from "./SettingsTable";
import { heldEdits, holdEdits, onSent, reached, settleSent } from "./unsentEdits";

export type PeriodsState = Loadable<{ rows: PeriodRow[]; note?: string }>;
export type SettingsState = Loadable<{ rows: SettingRow[] }>;

type Content = {
  title: string;
  /** The one question the page answers, shown under the title. */
  question: string;
  /** Singular noun for the page's items, used in table headings and states: "Rule", "Hook". */
  itemNoun?: string;
  metrics?: MetricColumn[];
  fields: SettingField[];
  /** Shown above the Efficacy table, such as a summary of the rows. */
  efficacyLead?: ReactNode;
  /** Shown under the Efficacy table: what its figures mean. */
  efficacyNote?: ReactNode;
  /** One line in the Settings footer that holds for every row. */
  settingsNote?: ReactNode;
  /** Orders the Efficacy rows; items appear in the order of their first row. */
  order?: (rows: PeriodRow[]) => PeriodRow[];
  /** A third tab, opened by `?tab=log`. */
  logTab?: { name: string; summary?: string; content: ReactNode };
};

function TabLabel({ name, summary }: { name: string; summary?: string }) {
  return <Stack gap={0} align="flex-start">
    <Text fw={600} size="sm" className="harness-tab-name">{name}</Text>
    {summary && <Text size="xs" c="dimmed">{summary}</Text>}
  </Stack>;
}

function StateView({ state, noun, kind }: { state: Exclude<PeriodsState | SettingsState, { state: "ready" }>; noun: string; kind: string }) {
  return state.state === "loading"
    ? <EvidenceState kind="loading" title={`Reading ${kind}`}>Usually under five seconds.</EvidenceState>
    : <EvidenceState kind="error" title={`${noun} ${kind} could not be read`}>{state.message}</EvidenceState>;
}

/** The Settings tab's draft selection: the picker's value, and the selected draft's read state. */
export type DraftSelection = {
  value: string;
  /** The page creating a draft, recorded as its source in Changes: "stances", "hooks". */
  source: string;
  onChange: (name: string) => void;
  loading?: boolean;
  error?: string;
  /** Saving needs no pick: the page makes its own draft per change then. */
  optional?: boolean;
};

function DraftStatus({ draft }: { draft: DraftSelection }) {
  if (draft.error) return <Text size="sm" c="red" role="alert">{draft.error}</Text>;
  if (draft.loading) return <Text size="sm" c="dimmed" role="status">Reading draft {draft.value}…</Text>;
  return <Text size="sm" c="dimmed">
    {draft.value
      ? <>Edits save into draft <Code>{draft.value}</Code>.</>
      : draft.optional
        ? "Pick a draft, or send with none and each change becomes its own draft."
        : "Pick or create a draft to edit these settings."}
  </Text>;
}

/** After a save: where the draft waits for review. */
export function SavedDraft({ name }: { name: string }) {
  return <Text data-save-result size="sm" role="status" tabIndex={-1}>
    Saved to draft <Code>{name}</Code>. Nothing is live until you apply it.{" "}
    <Anchor component={Link} to={changesHref(name)}>Review {name} in Changes</Anchor>
  </Text>;
}

// Kept free of hooks so tests can call it directly and reach its handlers.
export function HarnessFrame({ title, question, itemNoun = "Item", metrics, fields, efficacyLead, efficacyNote, settingsNote, logTab, order, tab: requested, onTabChange, periods, settings, edits, onEdit, onDiscard, onDraft, saving, saveError, draft, savedDraft }: Content & {
  tab: HarnessTab;
  onTabChange: (tab: HarnessTab) => void;
  periods: PeriodsState;
  settings: SettingsState;
  edits: SettingEdits;
  onEdit: (itemId: string, field: string, value: string) => void;
  onDiscard: () => void;
  onDraft: (changes: DraftChange[]) => void;
  saving?: boolean;
  saveError?: string | null;
  /** Shows the draft picker in the settings footer; a page without one saves some other way. */
  draft?: DraftSelection;
  /** The draft the last save went into, linked to its card in Changes. */
  savedDraft?: string | null;
}) {
  const noun = itemNoun.toLowerCase();
  const tab = requested === "log" && !logTab ? "efficacy" : requested;
  const draftChosen = !draft || Boolean(draft.value);
  const pending = settings.state === "ready" ? draftChanges(settings.rows, edits).length : 0;
  const summary = [
    settings.state === "ready" ? settingsSummary(settings.rows) : "", pending ? pendingLabel(pending, draftChosen) : "",
  ].filter(Boolean).join(" · ");
  const draftControls = draft && <Stack gap="xs" component="section" aria-label={`${title}: draft to save into`}>
    <DraftPicker value={draft.value} onChange={draft.onChange} source={draft.source} label="Save into draft" />
    <DraftStatus draft={draft} />
  </Stack>;
  return <Stack gap="lg">
    <div>
      <Title order={1}>{title}</Title>
      <Text c="dimmed">{question}</Text>
    </div>
    <Tabs value={tab} onChange={(value) => onTabChange(value === "settings" ? "settings" : value === "log" && logTab ? "log" : "efficacy")} keepMounted={false} className="harness-tabs">
      <Tabs.List aria-label={`${title} views`}>
        <Tabs.Tab value="efficacy">
          <TabLabel name="Efficacy" summary={periods.state === "ready" ? efficacySummary(periods.rows) : undefined} />
        </Tabs.Tab>
        <Tabs.Tab value="settings">
          <TabLabel name="Settings" summary={summary || undefined} />
        </Tabs.Tab>
        {logTab && <Tabs.Tab value="log"><TabLabel name={logTab.name} summary={logTab.summary} /></Tabs.Tab>}
      </Tabs.List>
      <Tabs.Panel value="efficacy" pt="lg">
        <Stack gap="md">
          {efficacyLead}
          {periods.state !== "ready"
            ? <StateView state={periods} noun={itemNoun} kind="measurement periods" />
            : periods.rows.length === 0
              ? <div className="harness-panel harness-empty">
                <EvidenceState kind="empty" title="No measurement periods yet">
                  Each {noun} gets a row once a session has run under its setting.
                </EvidenceState>
              </div>
              : <EfficacyTable caption={`${title}: efficacy by setting period`} rows={order ? order(periods.rows) : periods.rows}
                columns={metrics ?? metricColumns(periods.rows)} itemHeading={itemNoun} />}
          {periods.state === "ready" && periods.rows.length > 0 && <Stack gap="xs" maw="80ch">
            {periods.note && <Text size="sm" c="dimmed">{periods.note}</Text>}
            <Text size="sm" c="dimmed">
              One row per {noun} per setting period. A change splits the {noun} into a before row and
              a row that measures for seven days; the comparison is in Evals.
            </Text>
            {efficacyNote}
          </Stack>}
        </Stack>
      </Tabs.Panel>
      <Tabs.Panel value="settings" pt="lg">
        <Stack gap="md">
          {settings.state !== "ready"
            ? <StateView state={settings} noun={itemNoun} kind="settings" />
            : settings.rows.length === 0
              ? <div className="harness-empty">
                <EvidenceState kind="empty" title="Nothing to configure yet">
                  No {noun} is installed for this harness.
                </EvidenceState>
              </div>
              : <SettingsTable caption={`${title}: settings`} rows={settings.rows} fields={fields} edits={edits}
                onEdit={onEdit} onDiscard={onDiscard} onDraft={onDraft} saving={saving} saveError={saveError}
                itemHeading={itemNoun} draftControls={draftControls} draftOnChange={Boolean(draft?.optional && !draft.value)}
                draftChosen={draftChosen}
                footerNote={settingsNote} />}
          {savedDraft && <SavedDraft name={savedDraft} />}
        </Stack>
      </Tabs.Panel>
      {logTab && <Tabs.Panel value="log" pt="lg">{logTab.content}</Tabs.Panel>}
    </Tabs>
  </Stack>;
}

/** Saves into `draft`; may resolve to the `draft_id` it reached. */
export type DraftSave = (changes: DraftChange[], draft: string) => void | Promise<string | void>;

/**
 * Hand `changes` to `onDraft` with the selected draft. Resolves to the draft saved into, or ""
 * when a page that accepts no selection saved some other way; throws when one is required.
 */
export async function saveToDraft(changes: DraftChange[], draft: string, onDraft: DraftSave, draftOptional = false): Promise<string> {
  if (!draft && !draftOptional) throw new Error("Pick or create a draft above before saving.");
  await onDraft(changes, draft);
  return draft;
}

/**
 * A Harness page: Efficacy (the default) reads the surface's setting periods; Settings shows the
 * page's configuration, a picker for the draft to save into (`?draft=`), and hands edits to
 * `onDraft` with that draft, which records them for review in Changes.
 */
export function HarnessPage({ surface, settings, onDraft, draftOptional = false, draftLoading, draftError, openLog = false, ...content }: Content & {
  surface: string;
  settings: SettingsState;
  onDraft: DraftSave;
  /** The page can save with no draft selected (Rules makes one per rule then). */
  draftOptional?: boolean;
  draftLoading?: boolean;
  draftError?: string;
  /** Opens the log tab when the URL names no tab, as an `?apply=` link into the log does. */
  openLog?: boolean;
}) {
  const [searchParams, setSearchParams] = useSearchParams();
  const query = usePeriods(surface);
  const restored = useRef(heldEdits(surface)).current;
  const [edits, setEdits] = useState<SettingEdits>(restored.edits);
  const [saving, setSaving] = useState(false);
  const [saveError, setSaveError] = useState<string | null>(null);
  const [savedDraft, setSavedDraft] = useState<string | null>(null);
  const [settled, setSettled] = useState(0);
  const draft = selectedDraft(searchParams);
  const draftId = useDraftId(draft);

  // The nav link back carries no `?draft=`: put back the draft the unsent edits were for.
  useEffect(() => {
    if (!draft && restored.draft) setSearchParams(withDraft(searchParams, restored.draft), { replace: true });
  }, []);
  useEffect(() => { holdEdits(surface, edits, draft, draftId); }, [surface, edits, draft, draftId]);
  // The controls stay live while saving: an edit made since, or now bound for another draft, stays.
  useEffect(() => onSent((sent) => {
    if (sent.surface === surface && reached(sent, draft, draftId)) setEdits((current) => withoutSent(current, sent.changes));
  }), [surface, draft, draftId]);
  useEffect(() => {
    // A finished save takes away the button that sent it, so its outcome takes the keyboard focus.
    if (settled) restoreFocus("[data-save-result]");
  }, [settled]);

  const periods: PeriodsState = query.isPending
    ? { state: "loading" }
    : query.isError
      ? { state: "error", message: query.error.message }
      : { state: "ready", rows: query.data.rows, note: query.data.note };

  async function saveDraft(changes: DraftChange[]) {
    if (!changes.length) return;
    setSaving(true);
    setSaveError(null);
    setSavedDraft(null);
    try {
      let sentTo = draftId;
      const save: DraftSave = async (sent, name) => { sentTo = await onDraft(sent, name) || draftId; };
      setSavedDraft(await saveToDraft(changes, draft, save, draftOptional) || null);
      settleSent({ surface, draft, draft_id: sentTo, changes });
    } catch (error) {
      setSaveError(error instanceof Error ? error.message : String(error));
    } finally {
      setSaving(false);
      setSettled((count) => count + 1);
    }
  }

  return <HarnessFrame {...content}
    tab={!searchParams.get("tab") && openLog ? "log" : parseTab(searchParams)}
    onTabChange={(tab) => setSearchParams(tabSearch(searchParams, tab))}
    periods={periods}
    settings={settings}
    edits={edits}
    onEdit={(itemId, field, value) => setEdits((current) => withEdit(current, itemId, field, value))}
    onDiscard={() => setEdits({})}
    onDraft={(changes) => void saveDraft(changes)}
    saving={saving}
    saveError={saveError}
    draft={{
      value: draft, source: surface, loading: draftLoading, error: draftError, optional: draftOptional,
      onChange: (name) => setSearchParams(withDraft(searchParams, name), { replace: true }),
    }}
    savedDraft={savedDraft} />;
}
