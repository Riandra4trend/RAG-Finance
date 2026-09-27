"use client";

import { Landmark, Receipt } from "lucide-react";

import { cn } from "@/lib/utils";
import type { DomainInfo } from "@/types/api";

interface DomainSelectorProps {
  domains: DomainInfo[];
  value: string;
  onChange: (domain: string) => void;
  disabled?: boolean;
}

/** Finance / Keuangan vs Tax / Perpajakan, as a labelled radio group. */
export function DomainSelector({ domains, value, onChange, disabled }: DomainSelectorProps) {
  return (
    <fieldset className="min-w-0" disabled={disabled}>
      <legend className="sr-only">Regulation domain to search</legend>
      <div className="inline-flex max-w-full rounded-md border bg-muted/60 p-0.5">
        {domains.map((domain) => {
          const Icon = domain.key === "tax" ? Receipt : Landmark;
          const checked = domain.key === value;
          return (
            <label
              key={domain.key}
              title={domain.description}
              className={cn(
                "relative flex min-w-0 cursor-pointer items-center gap-1.5 rounded px-2.5 py-1 text-xs font-medium transition-colors has-[:focus-visible]:ring-2 has-[:focus-visible]:ring-ring",
                checked ? "bg-card text-foreground shadow-sm" : "text-muted-foreground hover:text-foreground",
                disabled && "cursor-not-allowed opacity-60",
              )}
            >
              <input
                type="radio"
                name="chat-domain"
                value={domain.key}
                checked={checked}
                onChange={() => onChange(domain.key)}
                className="sr-only"
              />
              <Icon className="size-3.5 shrink-0" aria-hidden="true" />
              <span className="truncate">{domain.label}</span>
            </label>
          );
        })}
      </div>
    </fieldset>
  );
}
