"use client";

import { Activity, Bug, Search, X } from "lucide-react";
import Link from "next/link";
import { useId, useState, type FormEvent } from "react";

import { yesNo } from "@/components/observability/trace-format";
import { Button, buttonVariants } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { PageHeader } from "@/components/ui/page-header";
import { Pagination } from "@/components/ui/pagination";
import { Select } from "@/components/ui/select";
import { Skeleton } from "@/components/ui/skeleton";
import { ProcessingBadge } from "@/components/ui/status-badge";
import { EmptyState, ErrorState } from "@/components/ui/states";
import { useConfig, useLogs } from "@/hooks/use-api";
import { useUrlState } from "@/hooks/use-url-state";
import { formatCost, formatDateTime, formatMs, formatNumber, NOT_SET } from "@/lib/format";
import { processingStatus } from "@/lib/status";
import { cn } from "@/lib/utils";

const PAGE_SIZE = 25;
/** `retrieval_logs.status`: one per answer mode (grounded, hybrid, general, no_answer), plus failed and stopped turns. */
const STATUSES = ["success", "hybrid", "general", "no_evidence", "error", "stopped"];

function toInt(value: string): number | undefined {
  const parsed = Number.parseInt(value, 10);
  return Number.isFinite(parsed) ? parsed : undefined;
}

/** Warning count; the warnings themselves show on hover and in the log detail. */
function WarningsCell({ warnings }: { warnings: string[] }) {
  return (
    <td
      className={cn("px-3 py-2.5 text-right text-xs tabular-nums", warnings.length > 0 && "font-medium text-warning")}
      title={warnings.length > 0 ? warnings.join("\n") : undefined}
    >
      {formatNumber(warnings.length)}
    </td>
  );
}

/** Every chat answer, newest first, with URL-synced filters. */
export function LogsView() {
  const url = useUrlState();
  const { set } = url;
  const searchId = useId();
  const domainId = useId();
  const statusId = useId();

  const q = url.get("q");
  const domain = url.get("domain");
  const status = url.get("status");
  const page = Math.max(1, toInt(url.get("page")) ?? 1);
  const [searchText, setSearchText] = useState(q);
  const [syncedQ, setSyncedQ] = useState(q);
  if (syncedQ !== q) {
    // The URL changed without a remount (back/forward or the sidebar link): show what it holds.
    setSyncedQ(q);
    setSearchText(q);
  }

  const config = useConfig();
  const logs = useLogs({
    page,
    page_size: PAGE_SIZE,
    domain: domain || undefined,
    status: status || undefined,
    q: q || undefined,
  });

  const domains = config.data?.domains ?? [];
  const domainLabel = (key: string) => domains.find((item) => item.key === key)?.short_label ?? key;
  const filterActive = Boolean(q || domain || status);

  return (
    <>
      <PageHeader
        title="Retrieval logs"
        description="Every chat answer with its query analysis, ranked candidates, selected context, latency and cost. Open a query to see its full retrieval trace."
        actions={
          <Link href="/admin/debug" className={buttonVariants({ variant: "outline", size: "sm" })}>
            <Bug aria-hidden="true" />
            Retrieval debug
          </Link>
        }
      />

      <section aria-label="Filters" className="rounded-lg border bg-card p-4">
        <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-[1fr_12rem_12rem_auto]">
          <form
            role="search"
            className="min-w-0 space-y-1 sm:col-span-2 lg:col-span-1"
            onSubmit={(event: FormEvent) => {
              event.preventDefault();
              set({ q: searchText.trim(), page: null });
            }}
          >
            <Label htmlFor={searchId} className="text-xs text-muted-foreground">
              Search questions (press Enter)
            </Label>
            <div className="relative">
              <Search
                className="pointer-events-none absolute left-3 top-1/2 size-4 -translate-y-1/2 text-muted-foreground"
                aria-hidden="true"
              />
              <Input
                id={searchId}
                type="search"
                value={searchText}
                onChange={(event) => setSearchText(event.target.value)}
                placeholder="e.g. PPh 21, tarif PPN"
                className="pl-9"
                enterKeyHint="search"
                maxLength={200}
              />
            </div>
          </form>
          <div className="min-w-0 space-y-1">
            <Label htmlFor={domainId} className="text-xs text-muted-foreground">
              Domain
            </Label>
            <Select id={domainId} value={domain} onChange={(event) => set({ domain: event.target.value, page: null })}>
              <option value="">All</option>
              {domains.map((item) => (
                <option key={item.key} value={item.key}>
                  {item.label}
                </option>
              ))}
            </Select>
          </div>
          <div className="min-w-0 space-y-1">
            <Label htmlFor={statusId} className="text-xs text-muted-foreground">
              Status
            </Label>
            <Select id={statusId} value={status} onChange={(event) => set({ status: event.target.value, page: null })}>
              <option value="">All</option>
              {STATUSES.map((value) => (
                <option key={value} value={value}>
                  {processingStatus(value).label}
                </option>
              ))}
            </Select>
          </div>
          <div className="flex items-end">
            <Button
              variant="ghost"
              className="w-full sm:w-auto"
              disabled={!filterActive}
              onClick={() => {
                setSearchText("");
                set({ q: null, domain: null, status: null, page: null });
              }}
            >
              <X aria-hidden="true" />
              Clear filters
            </Button>
          </div>
        </div>
      </section>

      {logs.isError ? (
        <ErrorState error={logs.error} onRetry={() => void logs.refetch()} title="Could not load retrieval logs" />
      ) : logs.isLoading ? (
        <div className="space-y-2" aria-label="Loading retrieval logs">
          {Array.from({ length: 8 }, (_, index) => (
            <Skeleton key={index} className="h-12" />
          ))}
        </div>
      ) : logs.data && logs.data.items.length === 0 ? (
        <EmptyState
          icon={<Activity />}
          title={filterActive ? "No logs match these filters" : "No retrieval logs yet"}
          description={
            filterActive
              ? "Try removing a filter or searching for a shorter term."
              : "Logs are written for every chat answer."
          }
        />
      ) : logs.data ? (
        <div className="space-y-3">
          <div
            className="overflow-x-auto rounded-lg border bg-card"
            aria-busy={logs.isFetching}
            role="region"
            aria-label="Retrieval logs table"
            tabIndex={0}
          >
            <table className="w-full min-w-[64rem] text-left text-sm">
              <caption className="sr-only">Retrieval logs, newest first</caption>
              <thead className="border-b bg-muted/50 text-xs uppercase tracking-wide text-muted-foreground">
                <tr>
                  <th scope="col" className="px-3 py-2 font-medium">Time</th>
                  <th scope="col" className="px-3 py-2 font-medium">Query</th>
                  <th scope="col" className="px-3 py-2 font-medium">Domain</th>
                  <th scope="col" className="px-3 py-2 font-medium">Status</th>
                  <th scope="col" className="px-3 py-2 font-medium">Sufficient</th>
                  <th scope="col" className="px-3 py-2 text-right font-medium">Citations</th>
                  <th scope="col" className="px-3 py-2 text-right font-medium">Latency</th>
                  <th scope="col" className="px-3 py-2 font-medium">Model</th>
                  <th scope="col" className="px-3 py-2 text-right font-medium">Cost</th>
                  <th scope="col" className="px-3 py-2 text-right font-medium">Warnings</th>
                </tr>
              </thead>
              <tbody className="divide-y">
                {logs.data.items.map((item) => (
                  <tr key={item.id} className="align-top hover:bg-muted/30">
                    <td className="whitespace-nowrap px-3 py-2.5 text-xs">{formatDateTime(item.created_at)}</td>
                    <td className="min-w-[18rem] max-w-md px-3 py-2.5">
                      <Link
                        href={`/admin/logs/${encodeURIComponent(item.id)}`}
                        className="focus-ring line-clamp-2 rounded-sm font-medium hover:text-primary hover:underline"
                      >
                        {item.query}
                      </Link>
                    </td>
                    <td className="whitespace-nowrap px-3 py-2.5 text-xs">{domainLabel(item.domain)}</td>
                    <td className="whitespace-nowrap px-3 py-2.5">
                      <ProcessingBadge status={item.status} />
                    </td>
                    <td className="px-3 py-2.5 text-xs">{yesNo(item.is_sufficient) ?? NOT_SET}</td>
                    <td className="px-3 py-2.5 text-right text-xs tabular-nums">{formatNumber(item.citation_count)}</td>
                    <td className="whitespace-nowrap px-3 py-2.5 text-right text-xs tabular-nums">{formatMs(item.latency_ms)}</td>
                    <td className="max-w-[12rem] truncate px-3 py-2.5 text-xs" title={item.model ?? undefined}>
                      {item.model ?? NOT_SET}
                    </td>
                    <td className="px-3 py-2.5 text-right text-xs tabular-nums">{formatCost(item.estimated_cost)}</td>
                    <WarningsCell warnings={item.warnings ?? []} />
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          <Pagination
            page={page}
            pageSize={PAGE_SIZE}
            total={logs.data.total}
            onPageChange={(next) => set({ page: next > 1 ? next : null })}
            label="queries"
          />
        </div>
      ) : null}
    </>
  );
}
