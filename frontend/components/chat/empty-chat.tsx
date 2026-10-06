"use client";

import { ArrowUpRight, ShieldCheck } from "lucide-react";

import { Skeleton } from "@/components/ui/skeleton";
import type { DomainInfo } from "@/types/api";

interface EmptyChatProps {
  /** The chosen domain; undefined with "Otomatis". */
  domain: DomainInfo | undefined;
  domains: DomainInfo[];
  loading: boolean;
  onPick: (question: string) => void;
}

const MIXED_SUGGESTIONS = 4;

/** Suggestions of every domain, taken in turns (for "Otomatis"). */
function mixedSuggestions(domains: DomainInfo[]): string[] {
  const questions: string[] = [];
  const longest = Math.max(0, ...domains.map((item) => item.suggested_questions.length));
  for (let index = 0; index < longest && questions.length < MIXED_SUGGESTIONS; index += 1) {
    for (const item of domains) {
      const question = item.suggested_questions[index];
      if (question && questions.length < MIXED_SUGGESTIONS) questions.push(question);
    }
  }
  return questions;
}

export function EmptyChat({ domain, domains, loading, onPick }: EmptyChatProps) {
  const suggestions = domain ? domain.suggested_questions : mixedSuggestions(domains);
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
        ) : suggestions.length > 0 ? (
          <ul className="grid gap-2 sm:grid-cols-2">
            {suggestions.map((question) => (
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
          <p className="text-sm text-muted-foreground">
            {domain ? "No suggested questions are configured for this domain." : "No suggested questions are configured."}
          </p>
        )}
      </section>
    </div>
  );
}
