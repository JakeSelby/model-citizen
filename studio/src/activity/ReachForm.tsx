import { Button, Group, Paper, SimpleGrid, TextInput } from "@mantine/core";
import { type FormEvent, useState } from "react";

import { EMPTY_REACH, hasReach, reachError, type ActivityReach } from "./model";

/** The dates and command text that decide how far back the log is read. */
export function ReachForm({ reach, oldest = "", onReach }: {
  reach: ActivityReach; oldest?: string; onReach: (reach: ActivityReach) => void;
}) {
  const [draft, setDraft] = useState<ActivityReach>(reach);
  const error = reachError(draft);

  function update(name: keyof ActivityReach, value: string) {
    setDraft((current) => ({ ...current, [name]: value }));
  }

  function submit(event: FormEvent) {
    event.preventDefault();
    if (!error) onReach({ ...draft });
  }

  return <Paper component="form" aria-label="Find entries" onSubmit={submit}>
    <SimpleGrid cols={{ base: 1, sm: 3 }} spacing="sm">
      <TextInput label="From (UTC)" type="date" value={draft.since} error={error || undefined}
        onChange={(event) => update("since", event.currentTarget.value)} />
      <TextInput label="To (UTC)" type="date" value={draft.until} inputWrapperOrder={["label", "input", "description", "error"]}
        description={oldest ? `The log goes back to ${oldest.slice(0, 10)}.` : undefined}
        onChange={(event) => update("until", event.currentTarget.value)} />
      <TextInput label="Command contains" value={draft.search} placeholder="Any command"
        onChange={(event) => update("search", event.currentTarget.value)} />
    </SimpleGrid>
    <Group mt="md">
      <Button type="submit" disabled={Boolean(error)}>Show entries</Button>
      {hasReach(reach) || hasReach(draft) ? <Button type="button" variant="default" onClick={() => {
        setDraft(EMPTY_REACH);
        onReach(EMPTY_REACH);
      }}>Clear dates and search</Button> : null}
    </Group>
  </Paper>;
}
