import {
  Badge, Button, Group, NumberInput, Paper, ScrollArea, Select, Stack, Table, Text, TextInput, Title,
} from "@mantine/core";
import { useCallback, useEffect, useRef, useState } from "react";
import { NavLink } from "react-router-dom";

import { EvidenceState, StatusBadge } from "../../components/StudioKit";
import { useLiveUpdates } from "../../live/LiveUpdates";
import { loadHistory } from "./api";
import {
  comparable, displayUnknown, emptyFilters, emptyHistory, shortRunId, type HistoryFilters, type HistoryPage, type RunSummary,
} from "./model";

export type UseInCompare = (side: "base" | "candidate", runId: string) => void;

/** The history's rows. With `onUse`, a finished live replay offers itself as either side of
 * the Compare panel. */
export function RunHistoryTable({ items, onUse }: { items: RunSummary[]; onUse?: UseInCompare }) {
  return <Table className="data-table" highlightOnHover>
    <Table.Thead><Table.Tr><Table.Th>Run</Table.Th><Table.Th>Run ID</Table.Th><Table.Th>Status</Table.Th><Table.Th>Target</Table.Th><Table.Th>Cost</Table.Th><Table.Th>Duration</Table.Th><Table.Th>Date</Table.Th>
      {onUse && <Table.Th>Compare</Table.Th>}</Table.Tr></Table.Thead>
    <Table.Tbody>{items.map((run) => <Table.Tr key={run.run_id} data-run-id={run.run_id}>
      <Table.Td><Text component={NavLink} to={`/evals/runs/${run.run_id}`} fw={600}>{run.suite_id}</Text>
        {run.flaky_count > 0 && <Badge color="orange" ml="xs">{run.flaky_count} flaky</Badge>}</Table.Td>
      <Table.Td><code title={run.run_id}><span aria-hidden="true">{shortRunId(run.run_id)}</span><span className="visually-hidden">{run.run_id}</span></code></Table.Td>
      <Table.Td><StatusBadge>{run.status}</StatusBadge></Table.Td>
      <Table.Td>{displayUnknown(run.target.ref ?? run.target.kind)}</Table.Td>
      <Table.Td>{run.cost_usd === null ? "Unknown" : `$${run.cost_usd.toFixed(4)}`}</Table.Td>
      <Table.Td>{displayUnknown(run.duration_ms, " ms")}</Table.Td>
      <Table.Td>{displayUnknown(run.created_at)}</Table.Td>
      {onUse && <Table.Td>{comparable(run) && <Group gap="xs" wrap="nowrap">
        <Button size="xs" variant="default" aria-label={`Use as base: run ${shortRunId(run.run_id)}`}
          onClick={() => onUse("base", run.run_id)}>Use as base</Button>
        <Button size="xs" variant="default" aria-label={`Use as candidate: run ${shortRunId(run.run_id)}`}
          onClick={() => onUse("candidate", run.run_id)}>Use as candidate</Button>
      </Group>}</Table.Td>}
    </Table.Tr>)}</Table.Tbody>
  </Table>;
}

export function RunHistoryPanel({ onUse }: { onUse?: UseInCompare } = {}) {
  const [filters, setFilters] = useState<HistoryFilters>(emptyFilters);
  const [pages, setPages] = useState<HistoryPage[] | null>(null);
  const [error, setError] = useState("");
  const request = useRef(0);
  const pagesRef = useRef<HistoryPage[] | null>(null);
  const filtersRef = useRef(filters);
  const refreshing = useRef(false);
  const refreshPending = useRef(false);

  const replacePages = useCallback((value: HistoryPage[] | null) => {
    pagesRef.current = value;
    setPages(value);
  }, []);

  const refreshLoaded = useCallback(async () => {
    if (refreshing.current) {
      refreshPending.current = true;
      return;
    }
    refreshing.current = true;
    const serial = ++request.current;
    try {
      const count = Math.max(1, pagesRef.current?.length ?? 1);
      const loaded: HistoryPage[] = [];
      let cursor: string | null = null;
      for (let index = 0; index < count; index += 1) {
        const page = await loadHistory(filtersRef.current, cursor);
        loaded.push(page);
        cursor = page.next_cursor;
        if (!cursor) break;
      }
      if (serial !== request.current) return;
      replacePages(loaded);
      setError("");
    } catch (caught) {
      if (serial === request.current) setError(caught instanceof Error ? caught.message : "History unavailable.");
    } finally {
      refreshing.current = false;
      if (refreshPending.current) {
        refreshPending.current = false;
        void refreshLoaded();
      }
    }
  }, [replacePages]);

  const loadMore = useCallback(async () => {
    const current = pagesRef.current;
    const cursor = current?.at(-1)?.next_cursor;
    if (!current || !cursor) return;
    const serial = request.current;
    try {
      const loaded = await loadHistory(filtersRef.current, cursor);
      if (serial !== request.current) return;
      replacePages([...current, loaded]);
      setError("");
    } catch (caught) {
      if (serial === request.current) setError(caught instanceof Error ? caught.message : "History unavailable.");
    }
  }, [replacePages]);

  useEffect(() => {
    filtersRef.current = filters;
    request.current += 1;
    replacePages(null);
    void refreshLoaded();
  }, [filters, refreshLoaded, replacePages]);

  useLiveUpdates(["runs"], () => { void refreshLoaded(); });

  const page = pages && {
    items: pages.flatMap((item) => item.items),
    next_cursor: pages.at(-1)?.next_cursor ?? null,
  };

  function text(name: keyof HistoryFilters, value: string) {
    setFilters((current) => ({ ...current, [name]: value || null }));
  }

  function number(name: keyof HistoryFilters, value: string | number) {
    setFilters((current) => ({ ...current, [name]: typeof value === "number" ? value : null }));
  }

  return <Paper className="run-history">
    <Stack gap="md">
      <Group justify="space-between"><div><Text className="eyebrow">Every recorded run</Text><Title order={2}>Run history</Title></div>
        <Button variant="default" onClick={() => void refreshLoaded()}>Refresh</Button></Group>
      <div className="run-history-filters">
        <TextInput label="Suite" value={filters.suite_id ?? ""} onChange={(event) => text("suite_id", event.currentTarget.value)} />
        <TextInput label="Target" value={filters.target ?? ""} onChange={(event) => text("target", event.currentTarget.value)} />
        <Select clearable label="Status" value={filters.status} onChange={(value) => text("status", value ?? "")}
          data={["queued", "admitted", "starting", "running", "cancel_requested", "succeeded", "failed", "cancelled", "timed_out", "orphaned", "capped", "limited", "unknown"]} />
        <TextInput label="From" type="date" value={filters.created_from ?? ""} onChange={(event) => text("created_from", event.currentTarget.value)} />
        <TextInput label="To" type="date" value={filters.created_to ?? ""} onChange={(event) => text("created_to", event.currentTarget.value)} />
        <NumberInput label="Minimum cost ($)" min={0} value={filters.min_cost_usd ?? ""} onChange={(value) => number("min_cost_usd", value)} />
        <NumberInput label="Maximum cost ($)" min={0} value={filters.max_cost_usd ?? ""} onChange={(value) => number("max_cost_usd", value)} />
        <NumberInput label="Minimum duration (ms)" min={0} value={filters.min_duration_ms ?? ""} onChange={(value) => number("min_duration_ms", value)} />
        <NumberInput label="Maximum duration (ms)" min={0} value={filters.max_duration_ms ?? ""} onChange={(value) => number("max_duration_ms", value)} />
      </div>
      {error && <EvidenceState kind="error" title="History unavailable">{error}</EvidenceState>}
      {!page && !error && <EvidenceState kind="loading" title="Loading history">Reading the rebuildable index.</EvidenceState>}
      {page && !page.items.length && <EvidenceState kind="empty" title={emptyHistory(filters).title}>{emptyHistory(filters).detail}</EvidenceState>}
      {page && page.items.length > 0 && <ScrollArea type="auto" viewportProps={{ role: "region", "aria-label": "Run history", tabIndex: 0 }}>
        <RunHistoryTable items={page.items} onUse={onUse} /></ScrollArea>}
      {page?.next_cursor && <Button variant="default" onClick={() => void loadMore()}>Load more</Button>}
    </Stack>
  </Paper>;
}
