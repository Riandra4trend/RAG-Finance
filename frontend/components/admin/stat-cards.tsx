import { ThumbsDown, ThumbsUp } from "lucide-react";
import type { ReactNode } from "react";

import { Badge } from "@/components/ui/badge";
import { Card } from "@/components/ui/card";
import { formatBytes, formatCost, formatMs, formatNumber, formatPercent } from "@/lib/format";
import { humanize, processingStatus, regulationStatus } from "@/lib/status";
import { cn } from "@/lib/utils";
import type { AdminStats, AppConfig } from "@/types/api";

interface StatCardProps {
  label: string;
  value: ReactNode;
  /** Text values (model names) use a smaller face than counts. */
  text?: boolean;
  danger?: boolean;
  className?: string;
  children?: ReactNode;
}

function StatCard({ label, value, text, danger, className, children }: StatCardProps) {
  return (
    <Card className={cn("flex min-w-0 flex-col gap-1 p-4", className)}>
      <h3 className="text-xs font-medium uppercase tracking-wide text-muted-foreground">{label}</h3>
      <p
        className={cn(
          "font-semibold tabular-nums",
          text ? "break-all text-base" : "font-serif text-2xl",
          danger && "text-destructive",
        )}
      >
        {value}
      </p>
      {children ? <div className="space-y-1 text-xs text-muted-foreground">{children}</div> : null}
    </Card>
  );
}

function Breakdown({ title, counts, label }: { title: string; counts: Record<string, number>; label: (key: string) => string }) {
  const entries = Object.entries(counts).sort((a, b) => b[1] - a[1]);
  if (entries.length === 0) return null;
  return (
    <div className="min-w-0">
      <p className="font-medium text-foreground">{title}</p>
      <ul className="mt-1 space-y-0.5">
        {entries.map(([key, value]) => (
          <li key={key} className="flex justify-between gap-2">
            <span className="truncate">{label(key)}</span>
            <span className="tabular-nums text-foreground">{formatNumber(value)}</span>
          </li>
        ))}
      </ul>
    </div>
  );
}

/** Corpus, index, model and usage figures from GET /api/admin/stats. */
export function StatCards({ stats, config }: { stats: AdminStats; config: AppConfig | undefined }) {
  const index = stats.vector_index;
  const domainLabel = (key: string) => config?.domains.find((domain) => domain.key === key)?.label ?? humanize(key);
  return (
    <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-4">
      <StatCard label="Documents" value={formatNumber(stats.documents)} className="sm:col-span-2">
        <div className="grid gap-3 pt-1 sm:grid-cols-3">
          <Breakdown title="By domain" counts={stats.documents_by_domain} label={domainLabel} />
          <Breakdown title="By legal status" counts={stats.documents_by_status} label={(key) => regulationStatus(key).label} />
          <Breakdown
            title="By processing status"
            counts={stats.documents_by_crawl_status}
            label={(key) => processingStatus(key).label}
          />
        </div>
      </StatCard>
      <StatCard label="Chunks" value={formatNumber(stats.chunks)}>
        <p>Searchable passages across all documents</p>
      </StatCard>
      <StatCard label="Failed documents" value={formatNumber(stats.failed_documents)} danger={stats.failed_documents > 0}>
        <p>Retry them from the vector database panel</p>
      </StatCard>
      <StatCard label="Vector index" value={`${formatNumber(index.embedded_chunks)} / ${formatNumber(index.total_chunks)}`}>
        <p className="break-all">
          {index.embedding_model} · {formatNumber(index.embedding_dimension)} dimensions
        </p>
        {index.reindex_required ? <Badge tone="warning">Re-index required</Badge> : <p>All chunks embedded</p>}
      </StatCard>
      <StatCard label="Embedding model" value={config?.embedding_model ?? index.embedding_model} text>
        {config ? <p>OCR {config.ocr_available ? "available" : "not available"}</p> : null}
      </StatCard>
      <StatCard label="LLM" value={stats.llm_model} text>
        <Badge tone={stats.llm_configured ? "success" : "warning"}>
          {stats.llm_configured ? "Configured" : "Not configured"}
        </Badge>
      </StatCard>
      <StatCard label="Reranker" value={stats.reranker === "none" ? "Disabled" : stats.reranker} text />
      <StatCard label="Storage" value={formatBytes(stats.storage_bytes)}>
        <p>Downloaded and uploaded files</p>
      </StatCard>
      <StatCard label="Database" value={formatBytes(stats.database_bytes)}>
        <p>PostgreSQL database size</p>
      </StatCard>
      <StatCard label="Queries" value={formatNumber(stats.queries_total)}>
        <p>{formatNumber(stats.queries_last_7_days)} in the last 7 days</p>
      </StatCard>
      <StatCard label="No-evidence rate" value={formatPercent(stats.no_evidence_rate)}>
        <p>Questions the indexed sources could not answer</p>
      </StatCard>
      <StatCard label="Average latency" value={formatMs(stats.avg_latency_ms)} />
      <StatCard label="Tokens" value={formatNumber(stats.tokens_input + stats.tokens_output)}>
        <p>
          {formatNumber(stats.tokens_input)} in · {formatNumber(stats.tokens_output)} out
        </p>
      </StatCard>
      <StatCard label="Estimated cost" value={formatCost(stats.estimated_cost)} />
      <StatCard
        label="Feedback"
        value={
          <span className="flex items-center gap-4">
            <span className="inline-flex items-center gap-1.5">
              <ThumbsUp className="size-5 text-success" aria-hidden="true" />
              {formatNumber(stats.feedback_positive)}
              <span className="sr-only">helpful</span>
            </span>
            <span className="inline-flex items-center gap-1.5">
              <ThumbsDown className="size-5 text-destructive" aria-hidden="true" />
              {formatNumber(stats.feedback_negative)}
              <span className="sr-only">unhelpful</span>
            </span>
          </span>
        }
      />
    </div>
  );
}
