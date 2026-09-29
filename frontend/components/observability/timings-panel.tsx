import { AlertTriangle } from "lucide-react";

import { formatMs } from "@/lib/format";
import { humanize } from "@/lib/status";

/** Pipeline order; other `*_ms` keys follow in the order they were recorded. */
const LABELS: Record<string, string> = {
  understanding_ms: "Understanding",
  embed_query_ms: "Embed query",
  vector_ms: "Vector search",
  keyword_ms: "Keyword search",
  identifier_ms: "Identifier lookup",
  rerank_ms: "Rerank",
  total_ms: "Retrieval total",
  retrieval_ms: "Retrieval",
  generation_ms: "Generation",
  general_generation_ms: "General generation",
};
const ORDER = Object.keys(LABELS);

export interface TimingRow {
  key: string;
  label: string;
  ms: number;
}

/** Millisecond timings in pipeline order; flags such as `vector_unavailable` are not timings. */
export function timingRows(timings: Record<string, number>): TimingRow[] {
  const position = (key: string) => (ORDER.includes(key) ? ORDER.indexOf(key) : ORDER.length);
  return Object.entries(timings)
    .filter(([key, value]) => key.endsWith("_ms") && typeof value === "number" && Number.isFinite(value))
    .map(([key, ms]) => ({ key, label: LABELS[key] ?? humanize(key.slice(0, -3)), ms }))
    .sort((a, b) => position(a.key) - position(b.key));
}

/** Latency breakdown with bars relative to the slowest step. */
export function TimingsPanel({ timings }: { timings: Record<string, number> }) {
  const recorded = timings ?? {};
  const rows = timingRows(recorded);
  const max = Math.max(0, ...rows.map((row) => row.ms));
  return (
    <div className="space-y-3">
      {recorded.vector_unavailable ? (
        <p className="flex gap-2 rounded-md border border-warning/30 bg-warning/10 p-3 text-sm text-warning">
          <AlertTriangle className="mt-0.5 size-4 shrink-0" aria-hidden="true" />
          The query could not be embedded (quota or provider error), so vector search was skipped: only keyword and
          identifier search ran.
        </p>
      ) : null}
      {rows.length === 0 ? (
        <p className="text-sm text-muted-foreground">No timings were recorded.</p>
      ) : (
        <dl className="space-y-1.5 text-sm">
          {rows.map((row) => (
            <div key={row.key} className="grid grid-cols-[minmax(7rem,10rem)_1fr] items-center gap-3">
              <dt className="truncate text-muted-foreground" title={row.key}>
                {row.label}
              </dt>
              <dd className="flex min-w-0 items-center gap-3">
                <span aria-hidden="true" className="h-2 min-w-0 flex-1 overflow-hidden rounded-full bg-muted">
                  <span
                    className="block h-full rounded-full bg-primary/70"
                    style={{ width: `${max > 0 ? (row.ms / max) * 100 : 0}%` }}
                  />
                </span>
                <span className="w-16 shrink-0 text-right tabular-nums">{formatMs(row.ms)}</span>
              </dd>
            </div>
          ))}
        </dl>
      )}
    </div>
  );
}
