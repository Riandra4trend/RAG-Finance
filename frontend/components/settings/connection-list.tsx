"use client";

import { KeyRound, Plus } from "lucide-react";
import { useRef, useState } from "react";

import { ConnectionRow } from "@/components/settings/connection-row";
import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import { EmptyState } from "@/components/ui/states";
import type { LlmConnection, LlmSettings } from "@/types/api";

/** A row added with "Add provider". `created` is set once it is saved, until the settings list it. */
interface DraftRow {
  key: string;
  provider: string;
  priority: number;
  created: LlmConnection | null;
}

/** The API keys: one row per stored key and the unsaved rows. */
export function ConnectionList({ settings }: { settings: LlmSettings }) {
  const [drafts, setDrafts] = useState<DraftRow[]>([]);
  const draftCounter = useRef(0);

  const nextPriority = (provider: string) => {
    const priorities = settings.connections.filter((item) => item.provider === provider).map((item) => item.priority);
    return priorities.length > 0 ? Math.max(...priorities) + 1 : 0;
  };

  const add = () => {
    draftCounter.current += 1;
    const key = `draft-${draftCounter.current}`;
    const used = new Set([...settings.connections.map((item) => item.provider), ...drafts.map((draft) => draft.provider)]);
    const provider = settings.providers.find((item) => !used.has(item.key))?.key ?? "openai";
    setDrafts((current) => [...current, { key, provider, priority: nextPriority(provider), created: null }]);
  };

  const markCreated = (key: string, connection: LlmConnection) =>
    setDrafts((current) => current.map((draft) => (draft.key === key ? { ...draft, created: connection } : draft)));
  const removeDraft = (key: string) => setDrafts((current) => current.filter((draft) => draft.key !== key));

  // A saved draft keeps its React key, so the row (and the models it listed) stays in place when the
  // refreshed settings bring the new connection.
  const savedIds = new Set(settings.connections.map((item) => item.id));
  const draftKeyOf = new Map(drafts.flatMap((draft) => (draft.created ? [[draft.created.id, draft.key] as const] : [])));
  const rows = [
    ...settings.connections.map((connection) => ({
      key: draftKeyOf.get(connection.id) ?? connection.id,
      connection,
      provider: connection.provider,
      priority: connection.priority,
    })),
    ...drafts
      .filter((draft) => !(draft.created && savedIds.has(draft.created.id)))
      .map((draft) => ({ key: draft.key, connection: draft.created, provider: draft.provider, priority: draft.priority })),
  ];

  const addButton = (
    <Button variant="outline" onClick={add}>
      <Plus aria-hidden="true" />
      Add provider
    </Button>
  );

  if (rows.length === 0) {
    return (
      <Card>
        <EmptyState
          icon={<KeyRound />}
          title="No LLM provider configured"
          description="Add an API key for OpenAI, Anthropic, Google Gemini, DeepSeek, Qwen or another provider. The chat offers only the models of providers that have a key."
          action={addButton}
        />
      </Card>
    );
  }

  return (
    <div className="space-y-4">
      {rows.map((row) => (
        <ConnectionRow
          key={row.key}
          connection={row.connection}
          initialProvider={row.provider}
          initialPriority={row.priority}
          providers={settings.providers}
          canStoreKeys={settings.can_store_keys}
          nextPriority={nextPriority}
          onCreated={(connection) => markCreated(row.key, connection)}
          onRemoved={() => removeDraft(row.key)}
        />
      ))}
      <div>{addButton}</div>
    </div>
  );
}
