import {
  Alert, Badge, Button, Code, Group, Paper, Select, SimpleGrid, Stack, Table, Text, TextInput, Title,
} from "@mantine/core";
import { useEffect, useRef, useState } from "react";

import "../experiments.css";
import { analysisLines, engineLeaves } from "../replay/model";
import { reveal } from "../reveal";
import { compareRuns } from "./api";
import {
  compareErrorMessage, directionsFor, measureHeadlines, sideLine, validateCompare, withPick,
  type CompareInput, type ComparePick, type Direction, type CompareResult, type CompareSide,
} from "./model";

const EMPTY: CompareInput = { base: { run_id: "", target: 1 }, candidate: { run_id: "", target: 2 } };

/** Better, worse and undirected readings differ in fill, border and text, never in colour alone. */
function verdictStyle(direction: Direction): { color: string; variant: "filled" | "outline" | "light" } {
  if (direction === "better") return { color: "teal", variant: "filled" };
  if (direction === "worse") return { color: "red", variant: "outline" };
  return { color: "gray", variant: "light" };
}

function SideColumn({ title, side }: { title: string; side: CompareSide }) {
  return (
    <Paper>
      <Stack gap="xs">
        <Text fw={600}>{title}</Text>
        <Text size="sm">{sideLine(side)}</Text>
        {side.analysis
          ? <Table className="leaf-table"><Table.Caption>This target against its own bare arm (cost_bench.py summarise)</Table.Caption>
              <Table.Tbody>{analysisLines(side.analysis).map(([label, value]) => <Table.Tr key={label}>
                <Table.Th scope="row">{label}</Table.Th><Table.Td><Code>{value}</Code></Table.Td></Table.Tr>)}</Table.Tbody></Table>
          : <Text c="dimmed" size="sm">No engine analysis was recorded for this target.</Text>}
      </Stack>
    </Paper>
  );
}

/** The comparison as the engine reported it: refusals, readings with their intervals and trial
 * counts, both sides' identities and recorded analyses, and every field of the engine's output. */
export function CompareReport({ result }: { result: CompareResult }) {
  const headlines = measureHeadlines(result.result, directionsFor(result));
  const exploratory = (result.result?.arms ?? []).filter((arm) => arm.exploratory);
  return (
    <Stack gap="md">
      {!result.comparable && <Alert color="red" title="Not compared">
        <ul>{result.refusals.map((reason) => <li key={reason}>{reason}</li>)}</ul>
      </Alert>}
      {result.stale.length > 0 && <Alert color="yellow" title="Stale">
        <ul>{result.stale.map((item) => <li key={item}>Stale: {item}. The comparison describes the revision that ran.</li>)}</ul>
      </Alert>}
      {exploratory.map((arm) => <Alert color="yellow" key={arm.arm} title="Exploratory">
        The engine marks {arm.arm} exploratory: {arm.exploratory_reasons.join("; ")}.
      </Alert>)}
      {result.notes.length > 0 && <Alert color="yellow" title="Note">
        <ul>{result.notes.map((item) => <li key={item}>{item}</li>)}</ul>
      </Alert>}
      {result.comparable && result.direction_withheld.length > 0 && <Text c="dimmed" size="sm">
        {`No reading is labelled better or worse: ${result.direction_withheld.join("; ")}.`}
      </Text>}
      {result.error !== null && <Alert color="yellow" title="Engine refused">{result.error}</Alert>}
      {headlines.length > 0 && <Table.ScrollContainer minWidth={720} type="native" role="region" aria-label="Comparison readings" tabIndex={0}>
        <Table striped>
          <Table.Caption>{`${headlines[0].arm} against ${result.control}, paired by task (${result.engine}). Each reading is the engine's; an interval spanning no effect reads inconclusive.`}</Table.Caption>
          <Table.Tbody>{headlines.map((item) => <Table.Tr key={`${item.arm}:${item.key}`}>
            <Table.Td className="compare-verdict"><Badge {...verdictStyle(item.direction)}>{item.verdict}</Badge></Table.Td>
            <Table.Td><Text size="sm">{item.line}</Text></Table.Td>
          </Table.Tr>)}</Table.Tbody>
        </Table>
      </Table.ScrollContainer>}
      <SimpleGrid cols={{ base: 1, md: 2 }}>
        <SideColumn title="Base" side={result.base} />
        <SideColumn title="Candidate" side={result.candidate} />
      </SimpleGrid>
      {result.result !== null && <Paper>
        <Text fw={600}>Engine output ({result.engine})</Text>
        <Table className="leaf-table"><Table.Tbody>{engineLeaves(result.result).map(([label, value]) => <Table.Tr key={label}>
          <Table.Th scope="row">{label}</Table.Th><Table.Td><Code>{value}</Code></Table.Td></Table.Tr>)}</Table.Tbody></Table>
      </Paper>}
    </Stack>
  );
}

/** `pick` is a run chosen in the run history: it fills its side, then the panel comes into view
 * with focus on its heading, and `onPicked` lets the page forget it so a remount never replays it. */
export function ComparePanel({ initial = null, pick = null, onPicked }: {
  initial?: CompareInput | null; pick?: ComparePick | null; onPicked?: () => void;
}) {
  const [input, setInput] = useState<CompareInput>(initial ?? EMPTY);
  const [result, setResult] = useState<CompareResult | null>(null);
  const [message, setMessage] = useState("Choose two finished replay targets that ran the same tasks, model and trials.");
  const [busy, setBusy] = useState(false);
  const [touched, setTouched] = useState(initial !== null);
  const errors = validateCompare(input);
  const section = useRef<HTMLDivElement>(null);
  const heading = useRef<HTMLHeadingElement>(null);

  useEffect(() => {
    if (!pick) return;
    setInput((current) => withPick(current, pick));
    setTouched(true);
    setResult(null);
    setMessage(`${pick.side === "base" ? "Base" : "Candidate"} set to run ${pick.run_id.slice(0, 8)} from the run history.`);
    reveal(section.current, heading.current);
    onPicked?.();
  }, [pick?.serial]);

  function side(name: "base" | "candidate", field: "run_id" | "target", value: string) {
    const next = { ...input[name], [field]: field === "target" ? (value === "2" ? 2 : 1) : value };
    setInput({ ...input, [name]: next });
    setTouched(true);
    setResult(null);
  }

  async function run() {
    if (errors.length) return;
    setBusy(true);
    try {
      const value = await compareRuns(input);
      setResult(value);
      setMessage(value.comparable ? "Compared by the engine." : "Not compared; the differences are named below.");
    } catch (error) {
      setResult(null);
      setMessage(error instanceof Error ? compareErrorMessage(error.message) : "The comparison failed.");
    } finally {
      setBusy(false);
    }
  }

  return (
    <Stack gap="md" className="reveal-target" ref={section}>
      <div>
        <Text className="eyebrow">Experiments / Compare</Text>
        <Title order={2} ref={heading} tabIndex={-1}>Compare two runs, paired by task.</Title>
      </div>
      <Paper>
        <Stack>
          {(["base", "candidate"] as const).map((name) => (
            <Group align="flex-end" grow key={name}>
              <TextInput label={`${name === "base" ? "Base" : "Candidate"} run id`} value={input[name].run_id}
                error={touched ? errors.find((error) => error.startsWith(`The ${name} `)) : undefined}
                disabled={busy} onChange={(event) => side(name, "run_id", event.currentTarget.value)} />
              <Select label={`${name === "base" ? "Base" : "Candidate"} target`} data={["1", "2"]}
                value={String(input[name].target)} allowDeselect={false} disabled={busy}
                onChange={(value) => side(name, "target", value ?? "1")} />
            </Group>
          ))}
          <Text aria-live="polite" c="dimmed" size="sm">{message}</Text>
          <Group justify="flex-end">
            <Button disabled={busy || errors.length > 0} title={errors.join(" ") || undefined} loading={busy} onClick={run}>Compare</Button>
          </Group>
        </Stack>
      </Paper>
      {result && <CompareReport result={result} />}
    </Stack>
  );
}
