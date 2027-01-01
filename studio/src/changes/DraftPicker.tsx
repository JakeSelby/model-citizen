import { Button, Group, Select, Stack, Text, TextInput } from "@mantine/core";
import { useEffect, useRef, useState } from "react";

import { useDrafts } from "./api";
import { latestRequest } from "./draftIdentity";
import { draftExistsMessage, newDraftError, pickerOptions, type ChangesDraft } from "./model";

/**
 * Create `name` through `create`, then select it. Resolves to "" on success, or to the refusal to
 * show; a name the picker can already see as invalid never reaches `create`. Once `wanted` is false
 * another draft has been picked meanwhile, and the new one is only listed.
 */
export async function createAndSelect(
  name: string, drafts: ChangesDraft[], create: (name: string) => Promise<ChangesDraft>,
  onChange: (name: string) => void, wanted: () => boolean = () => true,
): Promise<string> {
  const invalid = newDraftError(name, drafts);
  if (invalid) return invalid;
  try {
    const created = await create(name.trim());
    if (wanted()) onChange(created.name);
    return "";
  } catch (error) {
    if (!(error instanceof Error)) return "The draft could not be created.";
    // A list not yet loaded cannot catch a taken name, so the server's code gets the same sentence.
    return error.message === "draft-exists" ? draftExistsMessage(name) : error.message;
  }
}

type ViewProps = {
  drafts: ChangesDraft[];
  status: "loading" | "error" | "ready";
  error: string;
  value: string;
  onChange: (name: string) => void;
  newName: string;
  onNewName: (name: string) => void;
  creating: boolean;
  createError: string;
  onCreate: () => void;
  label?: string;
};

/** The picker without its data: a list of existing drafts and a field to start a new one. */
export function DraftPickerView({ drafts, status, error, value, onChange, newName, onNewName, creating, createError, onCreate, label = "Draft" }: ViewProps) {
  const options = pickerOptions(drafts);
  return (
    <Stack className="draft-picker" gap="xs">
      <Group align="flex-end" gap="sm" wrap="wrap">
        <Select
          allowDeselect={false}
          data={options}
          description={status === "ready" && !options.length ? "No drafts yet. Start one below." : undefined}
          disabled={status !== "ready" || !options.length}
          error={status === "error" ? error || "Drafts could not be read." : undefined}
          label={label}
          onChange={(next) => { if (next) onChange(next); }}
          placeholder={status === "loading" ? "Reading drafts…" : "Pick a draft"}
          value={value || null}
          w={280}
        />
        <TextInput
          error={createError || undefined}
          label="New draft name"
          onChange={(event) => onNewName(event.currentTarget.value)}
          placeholder="my-experiment"
          value={newName}
          w={220}
        />
        <Button disabled={!newName.trim() || creating} loading={creating} onClick={onCreate} variant="default">
          Create draft
        </Button>
      </Group>
      <Text c="dimmed" size="xs">A draft is a private copy of your harness; nothing in it is live until you apply it in Changes.</Text>
    </Stack>
  );
}

type Props = {
  value: string;
  onChange: (name: string) => void;
  /** The page creating the draft, shown as its source in Changes (for example `stances`). */
  source?: string;
  label?: string;
  /** Says whether a draft being created is still wanted, on a page that can also open one elsewhere. */
  watch?: () => () => boolean;
};

/** Pick an existing draft or create one, for any page that saves its edits as a draft. */
export function DraftPicker({ value, onChange, source = "", label, watch }: Props) {
  const { drafts, status, error, create } = useDrafts();
  const picks = useRef(latestRequest()).current;
  const shown = useRef<string | null>(value);
  useEffect(() => {
    shown.current = value;
    return () => { shown.current = null; };
  }, [value]);
  const [newName, setNewName] = useState("");
  const [creating, setCreating] = useState(false);
  const [createError, setCreateError] = useState("");

  async function onCreate() {
    setCreating(true);
    const still = (watch ?? picks.watch)();
    // With no page to say, another selection or a closed picker means it is not wanted.
    const wanted = () => still() && (Boolean(watch) || shown.current === value);
    const refusal = await createAndSelect(newName, drafts, (name) => create(name, source), onChange, wanted);
    setCreateError(refusal);
    if (!refusal) setNewName("");
    setCreating(false);
  }

  return (
    <DraftPickerView
      createError={createError} creating={creating} drafts={drafts} error={error} label={label}
      newName={newName} onChange={(name) => { picks.ask(); onChange(name); }} onCreate={() => void onCreate()}
      onNewName={(name) => { setNewName(name); setCreateError(""); }} status={status} value={value}
    />
  );
}
