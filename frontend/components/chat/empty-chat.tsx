"use client";

import { ArrowUpRight, ShieldCheck } from "lucide-react";

import { Skeleton } from "@/components/ui/skeleton";
import type { DomainInfo } from "@/types/api";

interface EmptyChatProps {
  domain: DomainInfo | undefined;
  loading: boolean;
  onPick: (question: string) => void;
}

export function EmptyChat({ domain, loading, onPick }: EmptyChatProps) {
  return (
    <div className="mx-auto flex w-full max-w-2xl flex-col gap-6 px-4 py-10 sm:py-16">
      <div className="space-y-3">
        <span className="inline-flex items-center gap-1.5 rounded-full border border-primary/30 bg-primary/10 px-2.5 py-1 text-xs font-medium text-primary">
          <ShieldCheck className="size-3.5" aria-hidden="true" />
          Grounded in official documents
        </span>
        <h1 className="font-serif text-2xl font-semibold tracking-tight sm:text-3xl">
          Research Indonesian finance and tax regulations
        </h1>
        <p className="text-sm leading-6 text-muted-foreground">
          Answers cite the official source for every claim (document, article and page) from Bank Indonesia, OJK,
          SIKePO and DJP. Each source shows whether it is still in force.
        </p>
      </div>

      <section aria-labelledby="suggested-heading" className="space-y-2">
        <h2 id="suggested-heading" className="text-xs font-semibold uppercase tracking-wide text-muted-foreground">
          {domain ? `Suggested questions · ${domain.short_label}` : "Suggested questions"}
        </h2>
        {loading ? (
          <div className="grid gap-2 sm:grid-cols-2">
            {Array.from({ length: 4 }, (_, index) => (
              <Skeleton key={index} className="h-16" />
            ))}
          </div>
        ) : domain && domain.suggested_questions.length > 0 ? (
          <ul className="grid gap-2 sm:grid-cols-2">
            {domain.suggested_questions.map((question) => (
              <li key={question}>
                <button
                  type="button"
                  onClick={() => onPick(question)}
                  className="focus-ring group flex h-full w-full items-start justify-between gap-3 rounded-lg border bg-card p-3 text-left text-sm leading-5 transition-colors hover:border-primary/40 hover:bg-muted/50"
                >
                  <span>{question}</span>
                  <ArrowUpRight
                    className="mt-0.5 size-4 shrink-0 text-muted-foreground group-hover:text-primary"
                    aria-hidden="true"
                  />
                </button>
              </li>
            ))}
          </ul>
        ) : (
          <p className="text-sm text-muted-foreground">No suggested questions are configured for this domain.</p>
        )}
      </section>
    </div>
  );
}
