"use client";

import { ArrowDown, ArrowUp, Loader2, Save, X } from "lucide-react";
import { useId, useState } from "react";

import { ModelOptionGroups } from "@/components/chat/model-option-groups";
import { useSavePreferences } from "@/components/settings/use-llm-settings-actions";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent } from "@/components/ui/card";
import { Label } from "@/components/ui/label";
import { Select } from "@/components/ui/select";
import { splitModelId } from "@/lib/models";
import { sameList } from "@/lib/utils";
import type { LlmPreferences, LlmSettings } from "@/types/api";

/** backend/schemas LlmPreferencesIn bound. */
const MAX_FALLBACKS = 20;

/**
 * Default chat model and the ordered fallback models. Starts from the saved preferences; the
 * parent remounts it (key) when the saved preferences change.
 */
export function ModelPreferences({ settings }: { settings: LlmSettings }) {
  const id = useId();
  const ids = { default: `${id}-default`, defaultHelp: `${id}-default-help`, fallbacks: `${id}-fallbacks` };
  const [defaultModel, setDefaultModel] = useState(settings.default_model ?? "");
  const [fallbacks, setFallbacks] = useState<string[]>(settings.fallback_models);
  const save = useSavePreferences();

  const options = settings.model_options;
  if (options.length === 0) {
    return (
      <Card>
        <CardContent>
          <p className="text-sm text-muted-foreground">
            Add a provider with at least one model first. The default model and the fallbacks are chosen from the models
            of configured providers.
          </p>
        </CardContent>
      </Card>
    );
  }

  const byId = new Map(options.map((option) => [option.id, option]));
  const defaultValue = byId.has(defaultModel) ? defaultModel : "";
  const staleDefault = defaultModel && !byId.has(defaultModel) ? defaultModel : null;
  // Models whose key was removed cannot be saved (the server rejects unknown ids).
  const body: LlmPreferences = {
    default_model: defaultValue || null,
    fallback_models: fallbacks.filter((model) => byId.has(model)),
  };
  const dirty = body.default_model !== settings.default_model || !sameList(body.fallback_models, settings.fallback_models);
  const chosen = new Set(fallbacks);
  const remaining = options.filter((option) => !chosen.has(option.id)).length;
  const full = fallbacks.length >= MAX_FALLBACKS;

  const describe = (modelId: string) => {
    const option = byId.get(modelId);
    if (option) return { name: option.model, provider: option.provider_label, available: true };
    const parts = splitModelId(modelId);
    return { name: parts.model, provider: parts.provider, available: false };
  };

  const move = (index: number, offset: -1 | 1) =>
    setFallbacks((current) => {
      const next = [...current];
      const [item] = next.splice(index, 1);
      next.splice(index + offset, 0, item);
      return next;
    });

  return (
    <Card>
      <CardContent className="space-y-6">
        <div className="max-w-md space-y-1.5">
          <Label htmlFor={ids.default}>Default chat model</Label>
          <Select
            id={ids.default}
            value={defaultValue}
            onChange={(event) => setDefaultModel(event.target.value)}
            aria-describedby={ids.defaultHelp}
          >
            <option value="">Automatic (first available model)</option>
            <ModelOptionGroups options={options} />
          </Select>
          <p id={ids.defaultHelp} className="text-xs text-muted-foreground">
            Preselected in the chat; users can pick any other configured model.
          </p>
          {staleDefault ? (
            <p className="text-xs text-warning">
              The saved default <code className="font-mono">{staleDefault}</code> is no longer available.
            </p>
          ) : null}
        </div>

        <div className="space-y-2">
          <div className="space-y-0.5">
            <p id={ids.fallbacks} className="text-sm font-medium">
              Fallback models
            </p>
            <p className="text-xs text-muted-foreground">
              Tried in this order when the selected model is overloaded, out of quota or does not answer.
            </p>
          </div>
          {fallbacks.length > 0 ? (
            <ol aria-labelledby={ids.fallbacks} className="divide-y rounded-md border">
              {fallbacks.map((modelId, index) => {
                const item = describe(modelId);
                const name = item.provider ? `${item.name} (${item.provider})` : item.name;
                return (
                  <li key={modelId} className="flex flex-wrap items-center gap-2 px-3 py-2 text-sm">
                    <span className="w-5 shrink-0 tabular-nums text-muted-foreground">{index + 1}.</span>
                    <span className="min-w-0 flex-1 break-all">
                      <span className="font-mono text-xs font-medium">{item.name}</span>
                      {item.provider ? <span className="text-muted-foreground"> · {item.provider}</span> : null}
                    </span>
                    {item.available ? null : <Badge tone="warning">Not available, removed on save</Badge>}
                    <span className="flex shrink-0 items-center">
                      <Button
                        variant="ghost"
                        size="icon-sm"
                        onClick={() => move(index, -1)}
                        disabled={index === 0}
                        aria-label={`Move ${name} up`}
                      >
                        <ArrowUp aria-hidden="true" />
                      </Button>
                      <Button
                        variant="ghost"
                        size="icon-sm"
                        onClick={() => move(index, 1)}
                        disabled={index === fallbacks.length - 1}
                        aria-label={`Move ${name} down`}
                      >
                        <ArrowDown aria-hidden="true" />
                      </Button>
                      <Button
                        variant="ghost"
                        size="icon-sm"
                        onClick={() => setFallbacks((current) => current.filter((model) => model !== modelId))}
                        aria-label={`Remove ${name}`}
                      >
                        <X aria-hidden="true" />
                      </Button>
                    </span>
                  </li>
                );
              })}
            </ol>
          ) : (
            <p className="text-sm text-muted-foreground">No fallback models.</p>
          )}
          <Select
            aria-label="Add a fallback model"
            value=""
            onChange={(event) => {
              const model = event.target.value;
              if (model) setFallbacks((current) => (current.includes(model) ? current : [...current, model]));
            }}
            disabled={remaining === 0 || full}
            className="max-w-md"
          >
            <option value="">
              {full
                ? `At most ${MAX_FALLBACKS} fallback models`
                : remaining > 0
                  ? "Add a fallback model…"
                  : "Every model is in the list"}
            </option>
            <ModelOptionGroups options={options} exclude={chosen} />
          </Select>
        </div>

        <div className="flex flex-wrap items-center justify-end gap-2 border-t pt-4">
          {dirty ? <p className="mr-auto text-xs text-muted-foreground">Unsaved changes</p> : null}
          <Button onClick={() => save.mutate(body)} disabled={!dirty || save.isPending}>
            {save.isPending ? <Loader2 className="animate-spin" aria-hidden="true" /> : <Save aria-hidden="true" />}
            {save.isPending ? "Saving…" : "Save preferences"}
          </Button>
        </div>
      </CardContent>
    </Card>
  );
}
