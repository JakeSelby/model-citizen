import { Alert, Button, Group, Stack, Text } from "@mantine/core";
import { useEffect, useId, useRef, useState } from "react";

import { discardDraft, type DiscardedDraft } from "./api";
import type { ChangesDraft } from "./model";

/** What the discard takes away, and for a draft that was applied, what it leaves. */
export function discardWarning(draft: ChangesDraft): string {
  const lost = "This deletes the draft's checkout, its branch and its private configuration copy, and cannot be undone.";
  return draft.status === "applied" ? `${lost} What it applied stays live; roll that back from History.` : lost;
}

/** The card already shows the name, and a button never wraps, so only a screen reader hears it. */
function HiddenName({ name }: { name: string }) {
  return <span className="visually-hidden">{` ${name}`}</span>;
}

type Props = {
  draft: ChangesDraft;
  onDiscarded: (result: DiscardedDraft) => void;
};

/** Discard a draft after a confirmation. The CLI's rules decide, and a refusal shows its reason. */
export function DiscardDraft({ draft, onDiscarded }: Props) {
  const [asking, setAsking] = useState(false);
  const [busy, setBusy] = useState(false);
  const [refusal, setRefusal] = useState("");
  const toggle = useRef<HTMLButtonElement>(null);
  const refused = useRef<HTMLDivElement>(null);
  const region = useId();

  useEffect(() => { if (refusal) refused.current?.focus(); }, [refusal]);

  async function confirm() {
    setBusy(true);
    setRefusal("");
    try {
      onDiscarded(await discardDraft(draft.name));
    } catch (error) {
      setRefusal(error instanceof Error ? error.message : "The draft could not be discarded.");
    } finally {
      setBusy(false);
    }
  }

  function keep() {
    setAsking(false);
    setRefusal("");
    toggle.current?.focus();
  }

  return (
    <Stack align="flex-start" gap="xs">
      <Button aria-controls={asking ? region : undefined} aria-expanded={asking} color="red" disabled={busy}
        onClick={() => { setAsking(!asking); setRefusal(""); }} ref={toggle} size="xs" variant="subtle">
        Discard<HiddenName name={draft.name} />…
      </Button>
      {asking && (
        <Stack aria-label={`Discard ${draft.name}`} gap="xs" id={region} role="group">
          <Text size="sm">{discardWarning(draft)}</Text>
          <Group gap="sm">
            <Button color="red" loading={busy} onClick={() => void confirm()} size="xs">Yes, discard<HiddenName name={draft.name} /></Button>
            <Button disabled={busy} onClick={keep} size="xs" variant="default">Keep<HiddenName name={draft.name} /></Button>
          </Group>
          {refusal && <Alert color="red" ref={refused} tabIndex={-1} title="The draft was not discarded">{refusal}</Alert>}
        </Stack>
      )}
    </Stack>
  );
}
