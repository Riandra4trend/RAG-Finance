"use client";

import { Landmark, Receipt, Sparkles } from "lucide-react";

import { cn } from "@/lib/utils";
import type { DomainInfo } from "@/types/api";

interface CommonProps {
  domains: DomainInfo[];
  disabled?: boolean;
}

/** A domain is always chosen (e.g. the resource search). */
interface FixedDomainProps extends CommonProps {
  allowAuto?: false;
  value: string;
  onChange: (domain: string) => void;
}

/** "Otomatis" (null) first: the server picks the domain from the question's words. */
interface AutoDomainProps extends CommonProps {
  allowAuto: true;
  value: string | null;
  onChange: (domain: string | null) => void;
}

type DomainSelectorProps = FixedDomainProps | AutoDomainProps;

export const AUTO_DOMAIN_LABEL = "Otomatis";

interface Choice {
  key: string | null;
  label: string;
  description: string;
  Icon: typeof Landmark;
}

/** Finance / Keuangan vs Tax / Perpajakan (optionally "Otomatis"), as a labelled radio group. */
export function DomainSelector(props: DomainSelectorProps) {
  const { domains, value, disabled } = props;
  const choices: Choice[] = [
    ...(props.allowAuto
      ? [
          {
            key: null,
            label: AUTO_DOMAIN_LABEL,
            description: "Domain dipilih otomatis dari kata-kata pertanyaan; domain yang dipakai ditampilkan pada jawaban.",
            Icon: Sparkles,
          },
        ]
      : []),
    ...domains.map((domain) => ({
      key: domain.key,
      label: domain.label,
      description: domain.description,
      Icon: domain.key === "tax" ? Receipt : Landmark,
    })),
  ];
  const select = (key: string | null) => {
    if (props.allowAuto) props.onChange(key);
    else if (key !== null) props.onChange(key);
  };

  return (
    <fieldset className="min-w-0" disabled={disabled}>
      <legend className="sr-only">Regulation domain to search</legend>
      <div className="inline-flex max-w-full rounded-md border bg-muted/60 p-0.5">
        {choices.map(({ key, label, description, Icon }) => {
          const checked = key === value;
          return (
            <label
              key={key ?? "auto"}
              title={description}
              className={cn(
                "relative flex min-w-0 cursor-pointer items-center gap-1.5 rounded px-2.5 py-1 text-xs font-medium transition-colors has-[:focus-visible]:ring-2 has-[:focus-visible]:ring-ring",
                checked ? "bg-card text-foreground shadow-sm" : "text-muted-foreground hover:text-foreground",
                disabled && "cursor-not-allowed opacity-60",
              )}
            >
              <input
                type="radio"
                name="chat-domain"
                value={key ?? ""}
                checked={checked}
                onChange={() => select(key)}
                className="sr-only"
              />
              <Icon className="size-3.5 shrink-0" aria-hidden="true" />
              <span className="truncate">{label}</span>
            </label>
          );
        })}
      </div>
    </fieldset>
  );
}
