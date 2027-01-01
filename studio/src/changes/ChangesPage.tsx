import { Alert, Button, Group, Paper, Stack, Text, Title } from "@mantine/core";
import { useQueryClient } from "@tanstack/react-query";
import { useEffect, useRef, useState } from "react";
import { useLocation, useSearchParams } from "react-router-dom";

import { CommandChip, DataTable, EvidenceState, StatusBadge } from "../components/StudioKit";
import { ConfigurePage } from "../configure/ConfigurePage";
import { DraftApply } from "../configure/DraftApply";
import { DraftTest } from "../configure/DraftTest";
import { RollbackPanel, RollbackResultRegion } from "../activity/Rollback";
import type { RollbackNotice } from "../activity/rollbackModel";
import { releaseDraft } from "../harness/unsentEdits";
import { useDrafts, useHistory, type DiscardedDraft } from "./api";
import "./changes.css";
import { DiscardDraft } from "./DiscardDraft";
import { discardCloses, draftNamed, latestRequest, revisionSaved, type DraftIdentity } from "./draftIdentity";
import { DraftPicker } from "./DraftPicker";
import {
  canUndo, currentRevision, draftSteps, entryLabel, inboxGroups, rollbackTarget, shortTime,
  statusLabel, statusTone, stepsLabel,
  type ChangeEntry, type ChangesDraft, type SavedRevision,
} from "./model";

/** Where a draft stands: each step it has reached, the current one marked for assistive tech. */
export function DraftSteps({ draft }: { draft: ChangesDraft }) {
  return (
    <ol aria-label={stepsLabel(draft)} className="change-steps">
      {draftSteps(draft).map((step) => (
        <li aria-current={step.current ? "step" : undefined} data-reached={step.reached || undefined} key={step.label}>
          {step.label}
        </li>
      ))}
    </ol>
  );
}

type InboxProps = {
  drafts: ChangesDraft[];
  status: "loading" | "error" | "ready";
  error: string;
  selected: string;
  onSelect: (name: string) => void;
  onDiscarded: (result: DiscardedDraft, heldFocus: boolean) => void;
};

type CardProps = Pick<InboxProps, "onSelect" | "onDiscarded"> & { draft: ChangesDraft; selected: boolean };

function DraftCard({ draft, selected, onSelect, onDiscarded }: CardProps) {
  return (
    <Paper className="change-card" data-draft={draft.name} data-status={draft.status} p="md" radius="md">
      <Group align="flex-start" justify="space-between" wrap="wrap">
        <div>
          <Title order={3} size="h4">{draft.name}</Title>
          <Text c="dimmed" size="sm">
            {draft.source ? `From ${draft.source}` : "From you"} · started {shortTime(draft.created_at)}
            {draft.tests ? ` · ${draft.tests} test${draft.tests === 1 ? "" : "s"}` : ""}
            {draft.behind_installed ? ` · ${draft.behind_by ?? "some"} commits behind the installed version` : ""}
          </Text>
        </div>
        <StatusBadge tone={statusTone(draft.status)}>{statusLabel(draft.status)}</StatusBadge>
      </Group>
      <DraftSteps draft={draft} />
      <Group align="flex-start" gap="sm">
        <Button aria-pressed={selected} onClick={() => onSelect(draft.name)} size="xs" variant={selected ? "filled" : "default"}>
          {selected ? `Showing ${draft.name}` : `Open ${draft.name}`}
        </Button>
        <DiscardDraft draft={draft} onDiscarded={onDiscarded} />
      </Group>
    </Paper>
  );
}

/** Every draft: those waiting on you first, then those applied or rolled back. */
export function ChangesInbox({ drafts, status, error, selected, onSelect, onDiscarded }: InboxProps) {
  if (status === "loading") return <EvidenceState kind="loading" title="Reading drafts" />;
  if (status === "error") return <EvidenceState kind="error" title="Drafts could not be read">{error}</EvidenceState>;
  const { waiting, settled } = inboxGroups(drafts);
  return (
    <Stack gap="lg">
      <section aria-labelledby="changes-waiting">
        <Title id="changes-waiting" mb="sm" order={2} size="h3">Waiting for you ({waiting.length})</Title>
        {waiting.length ? <Stack gap="sm">{waiting.map((draft) =>
          <DraftCard draft={draft} key={draft.draft_id} onDiscarded={onDiscarded} onSelect={onSelect} selected={draft.name === selected} />)}</Stack>
          : <EvidenceState kind="empty" title="Nothing waiting">Start a draft above, or save a change from a Harness page's Settings tab.</EvidenceState>}
      </section>
      {settled.length > 0 && (
        <section aria-labelledby="changes-settled">
          <Title id="changes-settled" mb="sm" order={2} size="h3">Applied or rolled back ({settled.length})</Title>
          <Stack gap="sm">{settled.map((draft) =>
            <DraftCard draft={draft} key={draft.draft_id} onDiscarded={onDiscarded} onSelect={onSelect} selected={draft.name === selected} />)}</Stack>
        </section>
      )}
    </Stack>
  );
}

type HistoryProps = {
  entries: ChangeEntry[];
  status: "loading" | "error" | "ready";
  error: string;
  undo: string;
  onUndo: (applyId: string) => void;
};

/** Past applies and rollbacks, newest first, each completed one with its rollback preview. */
export function ChangeHistory({ entries, status, error, undo, onUndo }: HistoryProps) {
  if (status === "loading") return <EvidenceState kind="loading" title="Reading the apply journal" />;
  if (status === "error") return <EvidenceState kind="error" title="History could not be read">{error}</EvidenceState>;
  return (
    <DataTable<ChangeEntry>
      caption="Applies and rollbacks, newest first"
      empty="Nothing has been applied yet"
      rowKey={(entry) => entry.apply_id}
      rows={entries}
      columns={[
        { key: "when", heading: "When", cell: (entry) => shortTime(entry.ts) },
        { key: "change", heading: "Change", cell: (entry) => entryLabel(entry) },
        { key: "by", heading: "By", cell: (entry) => entry.actor || "unknown" },
        { key: "state", heading: "State", cell: (entry) => <StatusBadge tone={entry.status === "completed" ? "success" : entry.status === "open" ? "warning" : "neutral"}>{entry.status}</StatusBadge> },
        { key: "undo", heading: "Undo", cell: (entry) => canUndo(entry)
          ? <Button aria-pressed={undo === entry.apply_id} onClick={() => onUndo(undo === entry.apply_id ? "" : entry.apply_id)} size="compact-xs" variant="default">
              {undo === entry.apply_id ? "Hide" : "Roll back…"}
            </Button>
          : <Text c="dimmed" size="xs">None</Text> },
      ]}
    />
  );
}

/** The selected draft: its diff and checks (review), its tests, apply and recover, and rollback. */
function DraftDetail({ draft, revision, onChanged, onRollback }: {
  draft: ChangesDraft;
  revision: string;
  onChanged: () => void;
  onRollback: (notice: RollbackNotice) => void;
}) {
  const target = rollbackTarget(draft);
  return (
    <Paper aria-labelledby="change-detail-title" className="settings-section" component="section" p="lg" radius="md">
      <Group justify="space-between" wrap="wrap">
        <Title id="change-detail-title" order={2} size="h3">{draft.name}</Title>
        <StatusBadge tone={statusTone(draft.status)}>{statusLabel(draft.status)}</StatusBadge>
      </Group>
      <Group gap="xs" mt="xs">
        <CommandChip command={`citizen draft diff ${draft.name}`} label="Diff from the CLI" />
      </Group>
      <Stack gap="lg" mt="md">
        <DraftTest draft={draft.name} revision={revision} />
        <DraftApply draft={draft.name} onApplied={onChanged} revision={revision} />
        {target && (
          <section aria-labelledby="change-rollback-title">
            <Title id="change-rollback-title" order={3} size="h4">Roll back this apply</Title>
            <RollbackPanel applyId={target} key={target} onChanged={onChanged} onResult={onRollback} />
          </section>
        )}
      </Stack>
    </Paper>
  );
}

export function ChangesPage() {
  const [params, setParams] = useSearchParams();
  const selected = params.get("draft") ?? "";
  const drafts = useDrafts();
  const history = useHistory();
  const [undo, setUndo] = useState("");
  const [notice, setNotice] = useState<RollbackNotice | null>(null);
  const [discarded, setDiscarded] = useState<DiscardedDraft | null>(null);
  const discardedNotice = useRef<HTMLDivElement>(null);
  const noticeFocus = useRef(false);
  // A discard or a load can finish long after the render that started it: it reads the selection
  // here, and selects nothing once the page is gone.
  const latest = useRef(params);
  latest.current = params;
  const mounted = useRef(false);
  useEffect(() => {
    mounted.current = true;
    return () => { mounted.current = false; };
  }, []);
  const [saved, setSaved] = useState<SavedRevision | null>(null);
  const queries = useQueryClient();
  const current = draftNamed(drafts.drafts, selected);
  const listed = useRef(drafts.drafts);
  listed.current = drafts.drafts;
  // Every way to ask for a draft here counts as one request, so only the latest decides what opens.
  const requests = useRef(latestRequest()).current;
  const [picks, setPicks] = useState(0);
  const location = useLocation();
  useEffect(() => {
    // A link to `/changes#governed-sync` (Home's drift item) lands on that section.
    if (location.hash) document.getElementById(location.hash.slice(1))?.scrollIntoView({ block: "start" });
  }, [location.hash]);

  // The discard took its card and buttons away; its notice takes the focus they held.
  useEffect(() => { if (discarded && noticeFocus.current) discardedNotice.current?.focus(); }, [discarded]);

  function select(name: string) {
    if (!mounted.current) return;
    const next = new URLSearchParams(latest.current);
    if (name) next.set("draft", name); else next.delete("draft");
    setParams(next, { replace: true });
  }

  /** The person picked a draft, which counts even when it is the one open: another may be loading. */
  function pick(name: string) {
    requests.ask();
    setPicks((count) => count + 1);
    select(name);
  }

  function changed() {
    void drafts.refresh();
    void queries.invalidateQueries({ queryKey: ["overview"] });
  }

  function afterDiscard(result: DiscardedDraft, heldFocus: boolean) {
    const gone = { name: result.discarded, draft_id: result.draft_id };
    releaseDraft(gone);
    noticeFocus.current = heldFocus;
    setDiscarded(result);
    setSaved((prior) => prior?.draft_id === result.draft_id ? null : prior);
    if (discardCloses(latest.current.get("draft") ?? "", listed.current, gone)) select("");
    changed();
  }

  async function editorLoaded(loaded: DraftIdentity, claim: () => boolean) {
    if (draftNamed(listed.current, loaded.name)?.draft_id !== loaded.draft_id) await drafts.refresh();
    if (claim()) select(loaded.name);
  }

  function editorSaved(draftId: string, revision: string) {
    setSaved((prior) => revisionSaved(current, draftId, revision, prior));
    void drafts.refresh();
  }

  function rolledBack(result: RollbackNotice) {
    setNotice(result);
    setUndo((open) => open === result.applyId ? "" : open);
    changed();
  }

  return (
    <Stack gap="xl">
      <Group align="flex-end" className="page-heading" justify="space-between" wrap="wrap">
        <div>
          <Title order={1}>Changes</Title>
          <Text c="dimmed" mt="xs">Every draft change to your harness. Nothing applies until you approve it, and anything applied can be rolled back.</Text>
        </div>
        <CommandChip command="citizen draft list --json" label="List from the CLI" />
      </Group>

      <Paper aria-labelledby="changes-new-title" component="section" p="md" radius="md">
        <Title id="changes-new-title" mb="xs" order={2} size="h4">Open or start a draft</Title>
        <DraftPicker onChange={pick} value={selected} watch={requests.watch} />
      </Paper>

      <RollbackResultRegion notice={notice} onDismiss={() => setNotice(null)} />

      {discarded && (
        <Alert closeButtonLabel="Dismiss" onClose={() => setDiscarded(null)} ref={discardedNotice} role="status"
          tabIndex={-1} title={`Discarded ${discarded.discarded}`} withCloseButton>
          {discarded.kept.length
            ? `Files that appeared during the removal were left on disk: ${discarded.kept.join(", ")}.`
            : "Its checkout and branch are gone. Nothing live changed."}
        </Alert>
      )}

      <ChangesInbox drafts={drafts.drafts} error={drafts.error} onDiscarded={afterDiscard} onSelect={pick} selected={selected} status={drafts.status} />

      {current && <DraftDetail draft={current} key={current.draft_id} onChanged={changed} onRollback={rolledBack}
        revision={currentRevision(current, saved)} />}
      {selected && !current && drafts.status === "ready" && (
        <EvidenceState kind="empty" title={`No draft named ${selected}`}>It may have been discarded. Pick another draft above.</EvidenceState>
      )}

      <section aria-labelledby="changes-history-title">
        <Group justify="space-between" mb="sm" wrap="wrap">
          <Title id="changes-history-title" order={2} size="h3">History</Title>
          <CommandChip command="citizen draft history --json" label="History from the CLI" />
        </Group>
        <ChangeHistory
          entries={history.data?.entries ?? []}
          error={history.error instanceof Error ? history.error.message : ""}
          onUndo={setUndo}
          status={history.isError ? "error" : history.isPending ? "loading" : "ready"}
          undo={undo}
        />
        {undo && <RollbackPanel applyId={undo} key={undo} onChanged={changed} onResult={rolledBack} />}
      </section>

      <section aria-labelledby="configure-embedded-title" id="drafts">
        <ConfigurePage onAsk={requests.ask} onLoaded={(loaded, claim) => void editorLoaded(loaded, claim)}
          onSaved={editorSaved} picks={picks} selected={current} />
      </section>
    </Stack>
  );
}
