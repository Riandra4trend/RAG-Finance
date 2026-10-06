"use client";

import { Plus, X } from "lucide-react";
import { useId, useState, type KeyboardEvent } from "react";

import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Checkbox } from "@/components/ui/checkbox";
import { Input } from "@/components/ui/input";
import type { DiscoveredModel } from "@/types/api";

interface ModelPickerProps {
  /** Models the provider listed on the last successful test; null before a test. */
  available: DiscoveredModel[] | null;
  selected: string[];
  onChange: (models: string[]) => void;
  /** Example model id for the manual input. */
  example?: string;
  error?: string | null;
}

/** Models of one API key: checkbox list of the listed models with a filter, a manual id input and removable chips. */
export function ModelPicker({ available, selected, onChange, example, error }: ModelPickerProps) {
  const id = useId();
  const errorId = `${id}-error`;
  const [filter, setFilter] = useState("");
  const [manual, setManual] = useState("");

  const needle = filter.trim().toLowerCase();
  const visible = available?.filter((model) => model.id.toLowerCase().includes(needle)) ?? [];

  const toggle = (model: string, checked: boolean) =>
    onChange(checked ? [...selected.filter((item) => item !== model), model] : selected.filter((item) => item !== model));

  const addManual = () => {
    const model = manual.trim();
    if (!model) return;
    if (!selected.includes(model)) onChange([...selected, model]);
    setManual("");
  };

  const onManualKeyDown = (event: KeyboardEvent<HTMLInputElement>) => {
    if (event.key === "Enter") {
      event.preventDefault();
      addManual();
    }
  };

  return (
    <fieldset className="min-w-0 space-y-2" aria-describedby={error ? errorId : undefined}>
      <legend className="text-sm font-medium">
        Models
      </legend>
      <p className="text-xs text-muted-foreground">The selected models are offered in the chat.</p>

      {selected.length > 0 ? (
        <ul className="flex flex-wrap gap-1.5" aria-label="Selected models">
          {selected.map((model) => (
            <li key={model}>
              <Badge tone="primary" className="py-0.5 pr-1 font-mono">
                <span className="truncate">{model}</span>
                <button
                  type="button"
                  onClick={() => toggle(model, false)}
                  aria-label={`Remove ${model}`}
                  className="focus-ring rounded-full p-0.5 hover:bg-primary/15"
                >
                  <X aria-hidden="true" />
                </button>
              </Badge>
            </li>
          ))}
        </ul>
      ) : (
        <p className="text-sm text-muted-foreground">No model selected.</p>
      )}

      {available === null ? (
        <p className="text-xs text-muted-foreground">
          Use “Test &amp; load models” to list the models this key can use, or add a model id below.
        </p>
      ) : available.length === 0 ? (
        <p className="text-xs text-muted-foreground">
          The provider did not list its models. Add the model ids you want to use below.
        </p>
      ) : (
        <div className="space-y-2 rounded-md border p-2">
          <Input
            type="search"
            value={filter}
            onChange={(event) => setFilter(event.target.value)}
            placeholder={`Filter ${available.length} models…`}
            aria-label="Filter models"
            className="h-8"
          />
          {visible.length > 0 ? (
            <div role="group" aria-label="Available models" className="max-h-60 space-y-1.5 overflow-y-auto px-1 py-1">
              {visible.map((model) => (
                <Checkbox
                  key={model.id}
                  checked={selected.includes(model.id)}
                  onChange={(event) => toggle(model.id, event.target.checked)}
                  label={
                    <span className="inline-flex flex-wrap items-center gap-1.5">
                      <span className="break-all font-mono text-xs">{model.id}</span>
                      {model.recommended ? (
                        <>
                          {" "}
                          <Badge tone="evidence">Recommended</Badge>
                        </>
                      ) : null}
                    </span>
                  }
                />
              ))}
            </div>
          ) : (
            <p className="px-1 py-2 text-sm text-muted-foreground">No model matches “{filter.trim()}”.</p>
          )}
        </div>
      )}

      <div className="flex gap-2">
        <Input
          value={manual}
          onChange={(event) => setManual(event.target.value)}
          onKeyDown={onManualKeyDown}
          placeholder={example ? `Model id, e.g. ${example}` : "Model id"}
          aria-label="Add a model id manually"
          spellCheck={false}
          autoComplete="off"
          className="font-mono text-xs"
        />
        <Button variant="outline" onClick={addManual} disabled={!manual.trim()}>
          <Plus aria-hidden="true" />
          Add
        </Button>
      </div>

      {error ? (
        <p id={errorId} className="text-xs text-destructive">
          {error}
        </p>
      ) : null}
    </fieldset>
  );
}
