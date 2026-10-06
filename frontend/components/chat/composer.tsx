"use client";

import { ArrowUp, KeyRound, Square } from "lucide-react";
import Link from "next/link";
import { useEffect, type FormEvent, type KeyboardEvent, type RefObject } from "react";

import { DomainSelector } from "@/components/chat/domain-selector";
import { ModelOptionGroups } from "@/components/chat/model-option-groups";
import { Button } from "@/components/ui/button";
import { Select } from "@/components/ui/select";
import type { DomainInfo, ModelOption } from "@/types/api";

interface ComposerProps {
  value: string;
  onChange: (value: string) => void;
  onSubmit: () => void;
  onStop: () => void;
  isStreaming: boolean;
  textareaRef: RefObject<HTMLTextAreaElement | null>;
  domains: DomainInfo[];
  /** null: "Otomatis" (the server picks the domain from the question). */
  domain: string | null;
  onDomainChange: (domain: string | null) => void;
  /** Models of the providers that have an API key; null while the config loads. */
  modelOptions: ModelOption[] | null;
  /** Qualified id of the selected model. */
  model: string | null;
  onModelChange: (model: string) => void;
  /** Administrators get a link to the settings page when no model is configured. */
  canConfigureModels: boolean;
}

const MAX_HEIGHT_PX = 220;

export function Composer({
  value,
  onChange,
  onSubmit,
  onStop,
  isStreaming,
  textareaRef,
  domains,
  domain,
  onDomainChange,
  modelOptions,
  model,
  onModelChange,
  canConfigureModels,
}: ComposerProps) {
  useEffect(() => {
    const node = textareaRef.current;
    if (!node) return;
    node.style.height = "auto";
    node.style.height = `${Math.min(node.scrollHeight, MAX_HEIGHT_PX)}px`;
  }, [value, textareaRef]);

  const canSend = value.trim().length > 0 && !isStreaming;

  const handleSubmit = (event: FormEvent) => {
    event.preventDefault();
    if (canSend) onSubmit();
  };

  const handleKeyDown = (event: KeyboardEvent<HTMLTextAreaElement>) => {
    if (event.key === "Enter" && !event.shiftKey && !event.nativeEvent.isComposing) {
      event.preventDefault();
      if (canSend) onSubmit();
    }
  };

  return (
    <form
      onSubmit={handleSubmit}
      className="rounded-xl border border-input bg-card shadow-soft transition-shadow focus-within:border-ring focus-within:ring-2 focus-within:ring-ring/40"
    >
      <label htmlFor="chat-input" className="sr-only">
        Ask a question about Indonesian finance or tax regulations
      </label>
      <textarea
        id="chat-input"
        ref={textareaRef}
        value={value}
        onChange={(event) => onChange(event.target.value)}
        onKeyDown={handleKeyDown}
        rows={1}
        maxLength={4000}
        placeholder="Ask about a regulation, article or obligation…"
        aria-describedby="chat-input-hint"
        className="block max-h-[220px] min-h-[52px] w-full resize-none bg-transparent px-4 pt-3.5 text-[0.95rem] leading-6 placeholder:text-muted-foreground focus:outline-none"
      />
      <p id="chat-input-hint" className="sr-only">
        Press Enter to send and Shift+Enter for a new line. Press Escape to stop generating.
      </p>
      <div className="flex flex-wrap items-center justify-between gap-2 px-2.5 pb-2.5 pt-1">
        <div className="flex min-w-0 flex-wrap items-center gap-2">
          {domains.length > 0 ? (
            <DomainSelector allowAuto domains={domains} value={domain} onChange={onDomainChange} />
          ) : null}
          {modelOptions && modelOptions.length > 1 ? (
            <Select
              aria-label="Model"
              value={model ?? ""}
              onChange={(event) => onModelChange(event.target.value)}
              className="w-52 max-w-full"
            >
              <ModelOptionGroups options={modelOptions} />
            </Select>
          ) : modelOptions && modelOptions.length === 0 ? (
            <p className="flex items-center gap-1.5 text-xs text-muted-foreground">
              <KeyRound className="size-3.5 shrink-0" aria-hidden="true" />
              {canConfigureModels ? (
                <span>
                  No chat model configured.{" "}
                  <Link href="/settings" className="focus-ring rounded-sm font-medium text-primary hover:underline">
                    Add an API key
                  </Link>
                </span>
              ) : (
                <span>No chat model configured. Ask an administrator to add an API key.</span>
              )}
            </p>
          ) : null}
        </div>
        {isStreaming ? (
          <Button type="button" variant="outline" size="sm" onClick={onStop} aria-keyshortcuts="Escape">
            <Square className="fill-current" aria-hidden="true" />
            Stop generating
          </Button>
        ) : (
          <Button type="submit" size="icon-sm" disabled={!canSend} aria-label="Send question">
            <ArrowUp aria-hidden="true" />
          </Button>
        )}
      </div>
    </form>
  );
}
