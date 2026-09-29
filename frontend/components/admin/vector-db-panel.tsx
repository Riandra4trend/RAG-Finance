"use client";

import { ChevronRight, Database, RefreshCw, RotateCcw, SlidersHorizontal, Sparkles } from "lucide-react";
import { useId, useState, type ReactNode } from "react";

import { ConfirmDialog } from "@/components/admin/confirm-dialog";
import { Notice } from "@/components/admin/notice";
import { useIngestionActions } from "@/components/admin/use-ingestion-actions";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Checkbox } from "@/components/ui/checkbox";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { MetaList } from "@/components/ui/meta-list";
import { Progress } from "@/components/ui/progress";
import { formatDateTime, formatNumber } from "@/lib/format";
import type { AdminStats, IngestionRequest } from "@/types/api";

type Action = "initialize" | "update" | "retry" | "reindex";

/** backend/schemas/api.py IngestionRequest.max_documents_per_source bounds. */
const MAX_DOCUMENTS_LIMIT = 100_000;

interface VectorDbPanelProps {
  stats: AdminStats;
  /** Any ingestion job is pending or running: the API rejects new jobs with 409. */
  jobRunning: boolean;
  /** Receives the id of the job to follow (the new one, or the one already running). */
  onJobStarted: (jobId: string) => void;
}

export function VectorDbPanel({ stats, jobRunning, onJobStarted }: VectorDbPanelProps) {
  const index = stats.vector_index;
  const actions = useIngestionActions(onJobStarted);
  const titleId = useId();
  const limitId = useId();
  const limitErrorId = useId();
  const [confirm, setConfirm] = useState<Action | null>(null);
  const [excluded, setExcluded] = useState<string[]>([]);
  const [limitText, setLimitText] = useState("");
  const [fullScan, setFullScan] = useState(false);

  // Upload buckets are not crawlable; the backend drops unknown and upload keys anyway.
  const crawlable = stats.sources.filter((source) => source.enabled && source.source_type !== "upload");
  const selected = crawlable.filter((source) => !excluded.includes(source.key));
  const limit = limitText.trim() === "" ? null : Number(limitText);
  const limitError =
    limit !== null && (!Number.isInteger(limit) || limit < 1 || limit > MAX_DOCUMENTS_LIMIT)
      ? `Enter a whole number from 1 to ${formatNumber(MAX_DOCUMENTS_LIMIT)}, or leave it empty for no limit.`
      : null;
  const optionsError = crawlable.length > 0 && selected.length === 0 ? "Select at least one source." : limitError;
  const primary: "initialize" | "update" = index.initialized ? "update" : "initialize";
  // Documents Update will pick up, e.g. those deferred when the embedding quota ran out.
  const pending = stats.documents_by_crawl_status.pending ?? 0;

  const request = (action: "initialize" | "update"): IngestionRequest => {
    const body: IngestionRequest = {};
    if (selected.length < crawlable.length) body.sources = selected.map((source) => source.key);
    if (limit !== null) body.max_documents_per_source = limit;
    if (action === "update" && fullScan) body.full_scan = true;
    return body;
  };

  const mutations = {
    initialize: actions.initialize,
    update: actions.update,
    retry: actions.retryFailed,
    reindex: actions.reindex,
  };
  const anyPending = Object.values(mutations).some((mutation) => mutation.isPending);
  const close = { onSettled: () => setConfirm(null) };
  const run = (action: Action) => {
    if (action === "initialize" || action === "update") mutations[action].mutate(request(action), close);
    else mutations[action].mutate(undefined, close);
  };

  const optionsSummary = (action: "initialize" | "update"): ReactNode => {
    const body = request(action);
    return (
      <MetaList
        columns={1}
        className="rounded-md bg-muted px-3 py-2"
        items={[
          { label: "Sources", value: selected.map((source) => source.name).join(", ") || "All enabled sources" },
          {
            label: "Limit",
            value: body.max_documents_per_source
              ? `${formatNumber(body.max_documents_per_source)} documents per source`
              : "No limit",
          },
          { label: "Full scan", value: action === "initialize" || body.full_scan ? "Yes" : "No" },
        ]}
      />
    );
  };

  const dialogs: Record<Action, { title: string; description: string; confirmLabel: string; body?: ReactNode }> = {
    initialize: {
      title: "Initialize the vector database?",
      description:
        "Crawls every selected official source, then downloads, parses and embeds all documents. This can take hours and uses the embedding provider's quota.",
      confirmLabel: "Initialize",
      body: optionsSummary("initialize"),
    },
    update: {
      title: "Update the vector database?",
      description: `Discovers new and changed documents on the selected sources and processes only those, together with documents still pending${
        pending > 0 ? ` (${formatNumber(pending)} across all sources)` : ""
      }. Embedding them uses the provider's quota.`,
      confirmLabel: "Update",
      body: optionsSummary("update"),
    },
    retry: {
      title: "Retry failed documents?",
      description: `Reprocesses ${formatNumber(stats.failed_documents)} failed documents; they are downloaded, parsed and embedded again, which uses the embedding quota.`,
      confirmLabel: "Retry failed",
    },
    reindex: {
      title: "Re-index missing embeddings?",
      description: `Embeds ${formatNumber(index.missing_embeddings)} chunks that have no vector for ${index.embedding_model}. This uses the embedding quota.`,
      confirmLabel: "Re-index",
    },
  };
  const dialog = confirm ? dialogs[confirm] : null;

  return (
    <Card role="region" aria-labelledby={titleId}>
      <CardHeader>
        <CardTitle id={titleId} className="flex items-center gap-2">
          <Database className="size-4 text-primary" aria-hidden="true" />
          Vector database
        </CardTitle>
        <p className="text-sm text-muted-foreground">
          Crawl the official sources and keep the embedding index in sync with them.
        </p>
      </CardHeader>
      <CardContent className="space-y-5">
        <div className="grid gap-5 lg:grid-cols-[1fr_18rem]">
          <MetaList
            items={[
              {
                label: "Status",
                value: (
                  <span className="flex flex-wrap gap-1.5">
                    <Badge tone={index.initialized ? "success" : "muted"}>
                      {index.initialized ? "Initialized" : "Not initialized"}
                    </Badge>
                    {index.reindex_required ? <Badge tone="warning">Re-index required</Badge> : null}
                  </span>
                ),
              },
              { label: "Embedding model", value: <code className="break-all font-mono text-xs">{index.embedding_model}</code> },
              { label: "Dimension", value: formatNumber(index.embedding_dimension) },
              { label: "Index type", value: index.index_type ?? "Not built yet" },
              { label: "Missing embeddings", value: formatNumber(index.missing_embeddings) },
              { label: "Pending documents", value: pending > 0 ? formatNumber(pending) : null },
              { label: "Last sync", value: stats.last_sync_at ? formatDateTime(stats.last_sync_at) : "Never" },
              {
                label: "Other models",
                value: index.other_models.length
                  ? index.other_models.map((model) => `${model.model_key} (${formatNumber(model.vectors)} vectors)`).join(", ")
                  : null,
              },
            ]}
          />
          <div className="space-y-1.5">
            <div className="flex items-baseline justify-between gap-2 text-xs text-muted-foreground">
              <span>Chunks embedded</span>
              <span className="tabular-nums">
                {formatNumber(index.embedded_chunks)} / {formatNumber(index.total_chunks)}
              </span>
            </div>
            <Progress value={index.embedded_chunks} max={index.total_chunks || 1} label="Chunks embedded" />
          </div>
        </div>

        <div className="flex flex-wrap gap-2">
          <Button onClick={() => setConfirm(primary)} disabled={jobRunning || anyPending || optionsError !== null}>
            {primary === "initialize" ? <Sparkles aria-hidden="true" /> : <RefreshCw aria-hidden="true" />}
            {primary === "initialize" ? "Initialize Vector DB" : "Update Vector DB"}
          </Button>
          {stats.failed_documents > 0 ? (
            <Button variant="outline" onClick={() => setConfirm("retry")} disabled={jobRunning || anyPending}>
              <RotateCcw aria-hidden="true" />
              Retry failed ({formatNumber(stats.failed_documents)})
            </Button>
          ) : null}
          {index.reindex_required ? (
            <Button variant="outline" onClick={() => setConfirm("reindex")} disabled={jobRunning || anyPending}>
              <Database aria-hidden="true" />
              Re-index ({formatNumber(index.missing_embeddings)} chunks)
            </Button>
          ) : null}
        </div>
        {jobRunning ? (
          <Notice>An ingestion job is running. These actions are available again when it finishes.</Notice>
        ) : optionsError ? (
          <p className="text-sm text-destructive">Check the advanced options: {optionsError}</p>
        ) : null}

        <details className="group rounded-md border">
          <summary className="focus-ring flex cursor-pointer list-none items-center gap-2 rounded-md px-3 py-2 text-sm font-medium [&::-webkit-details-marker]:hidden">
            <ChevronRight className="size-4 text-muted-foreground transition-transform group-open:rotate-90" aria-hidden="true" />
            <SlidersHorizontal className="size-4 text-muted-foreground" aria-hidden="true" />
            Advanced options
            <span className="text-xs font-normal text-muted-foreground">(Initialize and Update)</span>
          </summary>
          <div className="space-y-4 border-t px-3 py-3">
            <fieldset className="space-y-2">
              <legend className="text-sm font-medium">Sources</legend>
              {crawlable.length === 0 ? (
                <p className="text-sm text-muted-foreground">No crawlable source is enabled (SOURCES_ENABLED).</p>
              ) : (
                <div className="grid gap-2 sm:grid-cols-2">
                  {crawlable.map((source) => (
                    <Checkbox
                      key={source.key}
                      label={source.name}
                      description={`${source.key} · ${source.domain}`}
                      checked={!excluded.includes(source.key)}
                      onChange={(event) => {
                        const checked = event.target.checked;
                        setExcluded((current) =>
                          checked ? current.filter((key) => key !== source.key) : [...current, source.key],
                        );
                      }}
                    />
                  ))}
                </div>
              )}
            </fieldset>
            <div className="max-w-xs space-y-1.5">
              <Label htmlFor={limitId}>Max documents per source</Label>
              <Input
                id={limitId}
                type="number"
                inputMode="numeric"
                min={1}
                max={MAX_DOCUMENTS_LIMIT}
                step={1}
                placeholder="No limit"
                value={limitText}
                onChange={(event) => setLimitText(event.target.value)}
                aria-invalid={limitError ? true : undefined}
                aria-describedby={limitError ? limitErrorId : undefined}
              />
              {limitError ? (
                <p id={limitErrorId} className="text-xs text-destructive">
                  {limitError}
                </p>
              ) : (
                <p className="text-xs text-muted-foreground">Useful for a small trial run; empty means no limit.</p>
              )}
            </div>
            <Checkbox
              label="Full scan"
              description={
                index.initialized
                  ? "Update: crawl every listing page instead of stopping at documents already known."
                  : "Initialize always crawls every listing page."
              }
              checked={index.initialized ? fullScan : true}
              disabled={!index.initialized}
              onChange={(event) => setFullScan(event.target.checked)}
            />
          </div>
        </details>

        <ConfirmDialog
          open={dialog !== null}
          onOpenChange={(open) => {
            if (!open) setConfirm(null);
          }}
          title={dialog?.title ?? ""}
          description={dialog?.description ?? ""}
          confirmLabel={anyPending ? "Starting…" : (dialog?.confirmLabel ?? "")}
          pending={anyPending}
          onConfirm={() => {
            if (confirm) run(confirm);
          }}
        >
          {dialog?.body}
        </ConfirmDialog>
      </CardContent>
    </Card>
  );
}
