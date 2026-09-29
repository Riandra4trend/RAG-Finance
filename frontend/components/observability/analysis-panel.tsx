import { yesNo } from "@/components/observability/trace-format";
import { Badge } from "@/components/ui/badge";
import { MetaList } from "@/components/ui/meta-list";
import { humanize } from "@/lib/status";
import type { QueryAnalysisTrace } from "@/types/api";

/**
 * Query understanding result: intent, time frame, rewrite and the extracted references.
 * Every key may be missing (`{}` for turns that failed before the analysis).
 */
export function AnalysisPanel({ analysis }: { analysis: Partial<QueryAnalysisTrace> }) {
  const recorded = analysis ?? {};
  if (Object.keys(recorded).length === 0) {
    return <p className="text-sm text-muted-foreground">No query analysis was recorded for this question.</p>;
  }

  const intents = [
    ...new Set([recorded.intent, ...(recorded.intents ?? [])].filter((intent): intent is string => Boolean(intent))),
  ];
  const groups = [
    { label: "Regulations", values: (recorded.regulation_refs ?? []).map((ref) => ref.label || ref.key) },
    { label: "Articles", values: recorded.article_refs ?? [] },
    { label: "Institutions", values: recorded.institutions ?? [] },
    { label: "Document types", values: recorded.document_types ?? [] },
    { label: "Tax types", values: recorded.tax_types ?? [] },
    { label: "Topics", values: recorded.topics ?? [] },
    { label: "Keywords", values: recorded.keywords ?? [] },
    { label: "Expansions", values: recorded.expansions ?? [] },
  ].filter((group) => group.values.length > 0);

  return (
    <div className="space-y-4">
      {recorded.retrieval_query ? (
        <div className="space-y-1">
          <p className="flex flex-wrap items-center gap-2 text-xs text-muted-foreground">
            Retrieval query
            {recorded.rewritten ? <Badge tone="primary">Rewritten</Badge> : null}
          </p>
          <p className="whitespace-pre-wrap break-words text-sm">{recorded.retrieval_query}</p>
        </div>
      ) : null}

      <MetaList
        items={[
          { label: "Intent", value: intents.length ? intents.map(humanize).join(", ") : null },
          { label: "Temporal mode", value: recorded.temporal_mode ? humanize(recorded.temporal_mode) : null },
          { label: "Reference year", value: recorded.reference_year },
          { label: "Wants latest", value: yesNo(recorded.wants_latest) },
          { label: "Follow-up", value: yesNo(recorded.is_followup) },
          { label: "Suggested domain", value: recorded.suggested_domain },
        ]}
      />

      {groups.length > 0 ? (
        <dl className="space-y-2 text-sm">
          {groups.map((group) => (
            <div key={group.label} className="grid gap-1 sm:grid-cols-[8rem_1fr] sm:gap-3">
              <dt className="text-muted-foreground">{group.label}</dt>
              <dd className="min-w-0">
                <ul className="flex flex-wrap gap-1.5">
                  {group.values.map((value, index) => (
                    <li key={`${index}-${value}`} className="min-w-0">
                      <Badge tone="outline" className="font-normal">
                        <span className="break-words">{value}</span>
                      </Badge>
                    </li>
                  ))}
                </ul>
              </dd>
            </div>
          ))}
        </dl>
      ) : null}
    </div>
  );
}
