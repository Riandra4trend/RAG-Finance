"use client";

import { Eye, EyeOff, Loader2, PlugZap, Save, Trash2, X } from "lucide-react";
import { useId, useState } from "react";

import { ConfirmDialog } from "@/components/admin/confirm-dialog";
import { Notice } from "@/components/admin/notice";
import { ConnectionStatusBadge } from "@/components/settings/connection-status";
import { ModelPicker } from "@/components/settings/model-picker";
import {
  useDeleteConnection,
  useDiscoverModels,
  useSaveConnection,
} from "@/components/settings/use-llm-settings-actions";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Checkbox } from "@/components/ui/checkbox";
import { ExternalLink } from "@/components/ui/external-link";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Select } from "@/components/ui/select";
import { toApiError } from "@/lib/api/client";
import { formatDateTime } from "@/lib/format";
import { SETTINGS_MESSAGE } from "@/lib/messages/settings";
import { sameList } from "@/lib/utils";
import type { DiscoveredModel, DiscoverResult, LlmConnection, LlmConnectionUpdate, ProviderInfo } from "@/types/api";

/** backend/schemas LlmConnectionCreate bounds. */
const MAX_PRIORITY = 1000;
const MAX_MODELS = 200;
const URL_PATTERN = /^https?:\/\/\S+$/i;

export function providerInfo(providers: readonly ProviderInfo[], key: string): ProviderInfo {
  return (
    providers.find((provider) => provider.key === key) ?? {
      key,
      label: key,
      protocol: "openai",
      default_base_url: null,
      base_url_required: false,
      base_url_editable: false,
      recommended_models: [],
      key_url: null,
    }
  );
}

/** "…a1B2" → "••••a1B2"; empty without a hint. */
function maskedHint(hint: string | null): string {
  const suffix = (hint ?? "").replace(/^[\s.…•*]+/, "");
  return suffix ? `••••${suffix}` : "";
}

/** Models a successful test offers; the provider's suggestions when it does not list its models. */
function listedModels(result: DiscoverResult | undefined, info: ProviderInfo): DiscoveredModel[] | null {
  if (!result?.ok) return null;
  if (result.models.length > 0) return result.models;
  return info.recommended_models.map((id) => ({ id, recommended: true }));
}

interface ConnectionRowProps {
  /** Null for a new row that has not been saved yet. */
  connection: LlmConnection | null;
  /** Provider and priority of a new row. */
  initialProvider: string;
  initialPriority: number;
  providers: ProviderInfo[];
  canStoreKeys: boolean;
  /** Priority after the existing keys of a provider, for a new row whose provider changes. */
  nextPriority: (provider: string) => number;
  onCreated: (connection: LlmConnection) => void;
  /** The row was deleted, or discarded before it was saved. */
  onRemoved: () => void;
}

/** One API key: provider, key, base URL, test & model discovery, models, enabled flag and priority. */
export function ConnectionRow({
  connection,
  initialProvider,
  initialPriority,
  providers,
  canStoreKeys,
  nextPriority,
  onCreated,
  onRemoved,
}: ConnectionRowProps) {
  const id = useId();
  const ids = {
    title: `${id}-title`,
    provider: `${id}-provider`,
    label: `${id}-label`,
    key: `${id}-key`,
    keyHelp: `${id}-key-help`,
    keyError: `${id}-key-error`,
    baseUrl: `${id}-base-url`,
    baseUrlError: `${id}-base-url-error`,
    priority: `${id}-priority`,
    priorityHelp: `${id}-priority-help`,
    priorityError: `${id}-priority-error`,
    saveHint: `${id}-save-hint`,
  };
  const [provider, setProvider] = useState(connection?.provider ?? initialProvider);
  const [label, setLabel] = useState(connection?.label ?? "");
  const [apiKey, setApiKey] = useState("");
  const [showKey, setShowKey] = useState(false);
  const [baseUrl, setBaseUrl] = useState(connection?.base_url ?? "");
  const [models, setModels] = useState<string[]>(connection?.models ?? []);
  const [enabled, setEnabled] = useState(connection?.enabled ?? true);
  const [priorityText, setPriorityText] = useState(String(connection?.priority ?? initialPriority));
  /** "test": the key (and a required base URL) must be filled; "save": every field is checked. */
  const [attempted, setAttempted] = useState<"test" | "save" | null>(null);
  const [confirmDelete, setConfirmDelete] = useState(false);
  const save = useSaveConnection();
  const remove = useDeleteConnection();
  const discover = useDiscoverModels();

  const info = providerInfo(providers, provider);
  const showBaseUrl = info.base_url_required || info.base_url_editable;
  const key = apiKey.trim();
  const url = baseUrl.trim();
  const priority = Number(priorityText);

  const keyMissing = !connection && !key;
  const baseUrlMissing = showBaseUrl && info.base_url_required && !url;
  const baseUrlMalformed = showBaseUrl && url !== "" && !URL_PATTERN.test(url);
  const keyError = keyMissing && attempted ? "Enter the API key." : null;
  const baseUrlError = baseUrlMalformed
    ? "The base URL must start with http:// or https://."
    : baseUrlMissing && attempted
      ? "Enter the base URL of the provider's API."
      : null;
  const modelsError =
    models.length > MAX_MODELS
      ? `Select at most ${MAX_MODELS} models.`
      : models.length === 0 && attempted === "save"
        ? "Select at least one model, or add a model id."
        : null;
  const priorityError =
    priorityText.trim() === "" || !Number.isInteger(priority) || priority < 0 || priority > MAX_PRIORITY
      ? `Enter a whole number from 0 to ${MAX_PRIORITY}.`
      : null;

  const dirty =
    !connection ||
    key !== "" ||
    label.trim() !== (connection.label ?? "") ||
    (showBaseUrl && url !== (connection.base_url ?? "")) ||
    !sameList(models, connection.models) ||
    enabled !== connection.enabled ||
    priorityText.trim() !== String(connection.priority);

  const available = listedModels(discover.data, info);
  // A failed test explains itself in a notice below the test button.
  const check = discover.data
    ? { status: discover.data.status, message: null, checkedAt: null }
    : connection
      ? { status: connection.status, message: connection.status_message, checkedAt: connection.last_checked_at }
      : null;

  const resetTest = () => {
    if (discover.data || discover.error || discover.isPending) discover.reset();
  };

  const changeProvider = (value: string) => {
    setProvider(value);
    setModels([]);
    setBaseUrl("");
    setPriorityText(String(nextPriority(value)));
    resetTest();
  };

  const test = () => {
    if (keyMissing || baseUrlMissing || baseUrlMalformed) {
      setAttempted((current) => current ?? "test");
      return;
    }
    discover.mutate(
      {
        provider,
        api_key: key || null,
        base_url: showBaseUrl ? url || null : null,
        // Without a new key the server tests the stored one (and records its status).
        connection_id: key ? null : (connection?.id ?? null),
      },
      {
        onSuccess: (result) => {
          const listed = listedModels(result, info);
          if (!listed) return;
          // The first time, start from the recommended models.
          const recommended = listed.filter((model) => model.recommended).map((model) => model.id);
          setModels((current) => (current.length > 0 ? current : recommended));
        },
      },
    );
  };

  const submit = () => {
    setAttempted("save");
    if (!canStoreKeys) return;
    const modelsInvalid = models.length === 0 || models.length > MAX_MODELS;
    if (keyMissing || baseUrlMissing || baseUrlMalformed || modelsInvalid || priorityError) return;

    const fields = { label: label.trim() || null, models, enabled, priority };
    const base = showBaseUrl ? { base_url: url || null } : {};
    const saved = () => {
      setApiKey("");
      setShowKey(false);
      setAttempted(null);
    };
    if (connection) {
      const body: LlmConnectionUpdate = { ...fields, ...base };
      // An empty key field keeps the stored key.
      if (key) body.api_key = key;
      save.mutate({ id: connection.id, body }, { onSuccess: saved });
    } else {
      save.mutate(
        { id: null, body: { provider, api_key: key, ...fields, ...base } },
        {
          onSuccess: (created) => {
            saved();
            onCreated(created);
          },
        },
      );
    }
  };

  const title = connection
    ? `${info.label}${connection.label ? ` · ${connection.label}` : ""}`
    : `New ${info.label} key`;
  const savedKey = connection ? `Saved key ${maskedHint(connection.key_hint)}`.trim() : "Paste the API key";
  const saveBlocked = !canStoreKeys ? SETTINGS_MESSAGE.SAVE_BLOCKED : null;

  return (
    <Card role="region" aria-labelledby={ids.title}>
      <CardHeader className="flex-row flex-wrap items-center justify-between gap-2">
        <div className="flex min-w-0 flex-wrap items-center gap-2">
          <CardTitle id={ids.title} className="truncate">
            {title}
          </CardTitle>
          {!connection ? <Badge tone="warning">Not saved</Badge> : null}
          {connection && !connection.enabled ? <Badge>Disabled</Badge> : null}
          {check ? <ConnectionStatusBadge status={check.status} /> : null}
        </div>
        {info.key_url ? (
          <ExternalLink href={info.key_url} className="text-xs">
            Get an API key
          </ExternalLink>
        ) : null}
      </CardHeader>
      <CardContent className="space-y-5">
        {check?.message || check?.checkedAt ? (
          <p className="text-xs text-muted-foreground">
            {check.message ? <span className="text-foreground">{check.message}</span> : null}
            {check.message && check.checkedAt ? <span aria-hidden="true"> · </span> : null}
            {check.checkedAt ? <span>Last checked {formatDateTime(check.checkedAt)}</span> : null}
          </p>
        ) : null}

        <div className="grid gap-4 sm:grid-cols-2">
          <div className="space-y-1.5">
            <Label htmlFor={ids.provider}>Provider</Label>
            <Select
              id={ids.provider}
              value={provider}
              onChange={(event) => changeProvider(event.target.value)}
              disabled={connection !== null}
              title={connection ? "Delete this key and add a new one to change the provider." : undefined}
            >
              {providers.some((item) => item.key === provider) ? null : <option value={provider}>{info.label}</option>}
              {providers.map((item) => (
                <option key={item.key} value={item.key}>
                  {item.label}
                </option>
              ))}
            </Select>
          </div>
          <div className="space-y-1.5">
            <Label htmlFor={ids.label}>
              Label <span className="font-normal text-muted-foreground">(optional)</span>
            </Label>
            <Input
              id={ids.label}
              value={label}
              onChange={(event) => setLabel(event.target.value)}
              placeholder="e.g. Team key, backup key"
              maxLength={120}
            />
          </div>

          <div className="space-y-1.5">
            <Label htmlFor={ids.key}>API key</Label>
            <div className="relative">
              <Input
                id={ids.key}
                type={showKey ? "text" : "password"}
                value={apiKey}
                onChange={(event) => {
                  setApiKey(event.target.value);
                  resetTest();
                }}
                placeholder={savedKey}
                maxLength={1000}
                autoComplete="new-password"
                spellCheck={false}
                aria-invalid={keyError ? true : undefined}
                aria-describedby={[ids.keyHelp, keyError ? ids.keyError : null].filter(Boolean).join(" ")}
                className="pr-10 font-mono"
              />
              <button
                type="button"
                onClick={() => setShowKey((current) => !current)}
                aria-label={showKey ? "Hide API key" : "Show API key"}
                aria-pressed={showKey}
                className="focus-ring absolute right-1 top-1/2 -translate-y-1/2 rounded p-1.5 text-muted-foreground hover:text-foreground"
              >
                {showKey ? <EyeOff className="size-4" aria-hidden="true" /> : <Eye className="size-4" aria-hidden="true" />}
              </button>
            </div>
            <p id={ids.keyHelp} className="text-xs text-muted-foreground">
              {connection
                ? "Leave empty to keep the saved key. Enter a new key to replace it, e.g. when it runs out of quota."
                : "Stored encrypted on the server and never shown again."}
            </p>
            {keyError ? (
              <p id={ids.keyError} className="text-xs text-destructive">
                {keyError}
              </p>
            ) : null}
          </div>

          {showBaseUrl ? (
            <div className="space-y-1.5">
              <Label htmlFor={ids.baseUrl}>
                Base URL{" "}
                {info.base_url_required ? null : <span className="font-normal text-muted-foreground">(optional)</span>}
              </Label>
              <Input
                id={ids.baseUrl}
                type="url"
                inputMode="url"
                value={baseUrl}
                onChange={(event) => {
                  setBaseUrl(event.target.value);
                  resetTest();
                }}
                placeholder={info.default_base_url ?? "https://…/v1"}
                maxLength={512}
                spellCheck={false}
                aria-invalid={baseUrlError ? true : undefined}
                aria-describedby={baseUrlError ? ids.baseUrlError : undefined}
                className="font-mono text-xs"
              />
              {baseUrlError ? (
                <p id={ids.baseUrlError} className="text-xs text-destructive">
                  {baseUrlError}
                </p>
              ) : info.default_base_url ? (
                <p className="text-xs text-muted-foreground">Leave empty to use the provider&apos;s default.</p>
              ) : null}
            </div>
          ) : null}
        </div>

        <div className="space-y-2">
          <div className="flex flex-wrap items-center gap-3">
            <Button variant="outline" onClick={test} disabled={discover.isPending}>
              {discover.isPending ? <Loader2 className="animate-spin" aria-hidden="true" /> : <PlugZap aria-hidden="true" />}
              {discover.isPending ? "Testing…" : "Test & load models"}
            </Button>
            <p role="status" className="text-xs text-muted-foreground">
              {discover.isPending
                ? "Testing the key and loading its models. This can take up to 20 seconds."
                : discover.data?.ok
                  ? discover.data.models.length > 0
                    ? `The key works. ${discover.data.models.length} models listed.`
                    : "The key works. The provider does not list its models: add the model ids below."
                  : ""}
            </p>
          </div>
          {discover.data && !discover.data.ok ? (
            <Notice tone="danger" title="The key test failed">
              {discover.data.error ?? "The provider rejected the request."}
            </Notice>
          ) : discover.error ? (
            <Notice tone="danger" title="The key could not be tested">
              {toApiError(discover.error).message}
            </Notice>
          ) : null}
        </div>

        <ModelPicker
          available={available}
          selected={models}
          onChange={setModels}
          example={info.recommended_models[0]}
          error={modelsError}
        />

        <div className="grid gap-4 sm:grid-cols-2">
          <Checkbox
            checked={enabled}
            onChange={(event) => setEnabled(event.target.checked)}
            label="Enabled"
            description="Disabled keys are never used and their models leave the chat."
          />
          <div className="space-y-1.5">
            <Label htmlFor={ids.priority}>Priority</Label>
            <Input
              id={ids.priority}
              type="number"
              inputMode="numeric"
              min={0}
              max={MAX_PRIORITY}
              step={1}
              value={priorityText}
              onChange={(event) => setPriorityText(event.target.value)}
              aria-invalid={priorityError ? true : undefined}
              aria-describedby={[ids.priorityHelp, priorityError ? ids.priorityError : null].filter(Boolean).join(" ")}
              className="w-28"
            />
            <p id={ids.priorityHelp} className="text-xs text-muted-foreground">
              Keys of the same provider are tried in this order (lowest first) when one runs out of quota.
            </p>
            {priorityError ? (
              <p id={ids.priorityError} className="text-xs text-destructive">
                {priorityError}
              </p>
            ) : null}
          </div>
        </div>

        <div className="flex flex-wrap items-center justify-end gap-2 border-t pt-4">
          {saveBlocked ? (
            <p id={ids.saveHint} className="mr-auto text-xs text-warning">
              {saveBlocked}
            </p>
          ) : connection && dirty ? (
            <p className="mr-auto text-xs text-muted-foreground">Unsaved changes</p>
          ) : null}
          {connection ? (
            <Button variant="ghost" onClick={() => setConfirmDelete(true)} disabled={remove.isPending}>
              <Trash2 aria-hidden="true" />
              Delete
            </Button>
          ) : (
            <Button variant="ghost" onClick={onRemoved}>
              <X aria-hidden="true" />
              Discard
            </Button>
          )}
          <Button
            onClick={submit}
            disabled={saveBlocked !== null || !dirty || save.isPending}
            aria-describedby={saveBlocked ? ids.saveHint : undefined}
          >
            {save.isPending ? <Loader2 className="animate-spin" aria-hidden="true" /> : <Save aria-hidden="true" />}
            {save.isPending ? "Saving…" : "Save"}
          </Button>
        </div>
      </CardContent>

      {connection ? (
        <ConfirmDialog
          open={confirmDelete}
          onOpenChange={setConfirmDelete}
          title="Delete this API key?"
          description={`The ${[info.label, "key", maskedHint(connection.key_hint), connection.label ? `(${connection.label})` : ""]
            .filter(Boolean)
            .join(" ")} is removed from the server. Its models leave the chat unless another key of ${info.label} provides them.`}
          confirmLabel="Delete"
          destructive
          pending={remove.isPending}
          onConfirm={() =>
            remove.mutate(connection.id, {
              onSuccess: onRemoved,
              onSettled: () => setConfirmDelete(false),
            })
          }
        />
      ) : null}
    </Card>
  );
}
