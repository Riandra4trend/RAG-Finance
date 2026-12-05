import Link from "next/link";

import { Badge } from "@/components/ui/badge";
import { StatusBadge } from "@/components/ui/status-badge";
import { formatNumber, formatScore, NOT_SET } from "@/lib/format";
import { humanize } from "@/lib/status";
import { cn } from "@/lib/utils";
import type { TraceCandidate, TraceCandidateBrief } from "@/types/api";

/** Ranking features in scoring order (backend/retrieval/ranking.py and context.py). */
const FEATURES: Record<string, string> = {
  relevance: "Relevance",
  authority: "Authority",
  status: "Status",
  metadata: "Metadata",
  recency: "Recency",
  title_match: "Title match",
  chunk_prior: "Chunk prior",
  off_topic: "Off-topic",
  keyword_coverage: "Keyword coverage",
  topic_coverage: "Topic coverage",
  rerank: "Rerank",
};
const FEATURE_ORDER = Object.keys(FEATURES);

type CandidateRow = TraceCandidateBrief | TraceCandidate;

function isFull(row: CandidateRow): row is TraceCandidate {
  return "features" in row;
}

/** Feature keys present in any row: the known ones in scoring order, then any others alphabetically. */
export function featureColumns(rows: CandidateRow[]): string[] {
  const present = new Set(rows.flatMap((row) => (isFull(row) ? Object.keys(row.features ?? {}) : [])));
  return [
    ...FEATURE_ORDER.filter((key) => present.has(key)),
    ...[...present].filter((key) => !FEATURE_ORDER.includes(key)).sort(),
  ];
}

function rank(value: number | null | undefined): string {
  return value == null ? NOT_SET : String(value);
}

const TH = "whitespace-nowrap px-3 py-2 font-medium";
const TH_NUM = cn(TH, "text-right");
const TD_NUM = "whitespace-nowrap px-3 py-2 text-right text-xs tabular-nums";

interface CandidatesTableProps {
  candidates: TraceCandidateBrief[] | TraceCandidate[];
  /** brief: document, location and the two search scores · full: adds ranks, features, score and preview. */
  variant: "brief" | "full";
  selectedChunkIds?: ReadonlySet<string>;
  citedChunkIds?: ReadonlySet<string>;
  caption: string;
}

/** Retrieval candidates with their scores; "Selected" and "Cited" mark the chunks that reached the answer. */
export function CandidatesTable({ candidates, variant, selectedChunkIds, citedChunkIds, caption }: CandidatesTableProps) {
  const rows: CandidateRow[] = candidates ?? [];
  const full = variant === "full";
  const features = full ? featureColumns(rows) : [];
  // With feature columns the header has two rows: "Ranking features" spans the feature names.
  const span = features.length > 0 ? 2 : undefined;

  return (
    <div className="space-y-2">
      <h3 className="text-sm font-semibold">
        {caption} <span className="font-normal text-muted-foreground">({formatNumber(rows.length)})</span>
      </h3>
      {rows.length === 0 ? (
        <p className="text-sm text-muted-foreground">No candidates.</p>
      ) : (
        <div className="overflow-x-auto rounded-lg border bg-card" role="region" aria-label={caption} tabIndex={0}>
          <table className="w-full text-left text-sm">
            <caption className="sr-only">{caption}</caption>
            <thead className="border-b bg-muted/50 text-xs uppercase tracking-wide text-muted-foreground">
              <tr>
                <th scope="col" rowSpan={span} className={TH_NUM}>#</th>
                <th scope="col" rowSpan={span} className={TH}>Document</th>
                <th scope="col" rowSpan={span} className={TH}>Location</th>
                <th scope="col" rowSpan={span} className={TH}>Source</th>
                <th scope="col" rowSpan={span} className={TH}>Status</th>
                <th scope="col" rowSpan={span} className={TH_NUM}>Vector similarity</th>
                <th scope="col" rowSpan={span} className={TH_NUM}>Keyword score</th>
                {full ? (
                  <>
                    <th scope="col" rowSpan={span} className={TH_NUM}>Vector rank</th>
                    <th scope="col" rowSpan={span} className={TH_NUM}>Keyword rank</th>
                    <th scope="col" rowSpan={span} className={TH}>Identifier match</th>
                    {features.length > 0 ? (
                      <th scope="colgroup" colSpan={features.length} className={cn(TH, "border-x text-center")}>
                        Ranking features
                      </th>
                    ) : null}
                    <th scope="col" rowSpan={span} className={TH_NUM}>Score</th>
                    <th scope="col" rowSpan={span} className={TH_NUM}>Rerank score</th>
                    <th scope="col" rowSpan={span} className={TH_NUM}>Tokens</th>
                    <th scope="col" rowSpan={span} className={TH}>Preview</th>
                  </>
                ) : null}
              </tr>
              {features.length > 0 ? (
                <tr className="border-t">
                  {features.map((key) => (
                    <th key={key} scope="col" className={TH_NUM} title={key}>
                      {FEATURES[key] ?? humanize(key)}
                    </th>
                  ))}
                </tr>
              ) : null}
            </thead>
            <tbody className="divide-y">
              {rows.map((row, index) => {
                const detail = full && isFull(row) ? row : null;
                const selected = selectedChunkIds?.has(row.chunk_id) ?? false;
                const cited = citedChunkIds?.has(row.chunk_id) ?? false;
                return (
                  <tr key={`${row.chunk_id}-${index}`} className={cn("align-top", selected ? "bg-primary/5" : "hover:bg-muted/30")}>
                    <td className={cn(TD_NUM, "text-muted-foreground")}>{index + 1}</td>
                    <td className="min-w-[10rem] max-w-[16rem] px-3 py-2">
                      {row.document_id ? (
                        <Link
                          href={`/resources/${encodeURIComponent(row.document_id)}`}
                          className="focus-ring rounded-sm font-medium hover:text-primary hover:underline"
                        >
                          {row.document}
                        </Link>
                      ) : (
                        <span className="font-medium">{row.document}</span>
                      )}
                      {selected || cited ? (
                        <div className="mt-1 flex flex-wrap gap-1">
                          {selected ? <Badge tone="primary">Selected</Badge> : null}
                          {cited ? <Badge tone="evidence">Cited</Badge> : null}
                        </div>
                      ) : null}
                    </td>
                    <td className="min-w-[8rem] px-3 py-2 text-xs">{row.location || NOT_SET}</td>
                    <td className="whitespace-nowrap px-3 py-2 text-xs">{row.source}</td>
                    <td className="px-3 py-2">
                      <StatusBadge status={row.status} />
                    </td>
                    <td className={TD_NUM}>{formatScore(row.vector_similarity)}</td>
                    <td className={TD_NUM}>{formatScore(row.keyword_score)}</td>
                    {full ? (
                      <>
                        <td className={TD_NUM}>{rank(detail?.vector_rank)}</td>
                        <td className={TD_NUM}>{rank(detail?.keyword_rank)}</td>
                        <td className="px-3 py-2 text-xs">{detail ? (detail.identifier_match ? "Yes" : "No") : NOT_SET}</td>
                        {features.map((key) => (
                          <td key={key} className={TD_NUM}>
                            {formatScore(detail?.features?.[key])}
                          </td>
                        ))}
                        <td className={cn(TD_NUM, "font-medium text-foreground")}>{formatScore(detail?.score)}</td>
                        <td className={TD_NUM}>{formatScore(detail?.rerank_score)}</td>
                        <td className={TD_NUM}>{formatNumber(detail?.tokens)}</td>
                        <td className="min-w-[16rem] max-w-md px-3 py-2 text-xs text-muted-foreground">
                          {detail?.preview ? (
                            <p className="line-clamp-3" title={detail.preview}>
                              {detail.preview}
                            </p>
                          ) : (
                            NOT_SET
                          )}
                        </td>
                      </>
                    ) : null}
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      )}
    </div>
  );
}
