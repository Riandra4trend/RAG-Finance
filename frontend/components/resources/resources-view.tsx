"use client";

import { keepPreviousData, useQuery } from "@tanstack/react-query";
import { FileX2, Search, X } from "lucide-react";
import Link from "next/link";
import { useId, useState, type FormEvent } from "react";

import { FacetSelect } from "@/components/resources/facet-select";
import { PageContainer } from "@/components/shell/page-container";
import { Button } from "@/components/ui/button";
import { ExternalLink } from "@/components/ui/external-link";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { PageHeader } from "@/components/ui/page-header";
import { Pagination } from "@/components/ui/pagination";
import { Select } from "@/components/ui/select";
import { Skeleton } from "@/components/ui/skeleton";
import { ProcessingBadge, StatusBadge } from "@/components/ui/status-badge";
import { EmptyState, ErrorState } from "@/components/ui/states";
import { queryKeys } from "@/hooks/use-api";
import { useUrlState } from "@/hooks/use-url-state";
import { getFacets, listResources, type ResourceQuery } from "@/lib/api/endpoints";
import { formatDate, formatNumber, NOT_SET } from "@/lib/format";
import { safeExternalUrl } from "@/lib/url";

const PAGE_SIZE = 25;
const SORTS = [
  { value: "updated", label: "Last updated" },
  { value: "newest", label: "Newest issued" },
  { value: "oldest", label: "Oldest issued" },
  { value: "effective", label: "Latest effective" },
  { value: "title", label: "Title (A–Z)" },
];

function toInt(value: string): number | undefined {
  const parsed = Number.parseInt(value, 10);
  return Number.isFinite(parsed) ? parsed : undefined;
}

export function ResourcesView() {
  const url = useUrlState();
  const searchId = useId();
  const sortId = useId();

  const q = url.get("q");
  const [searchText, setSearchText] = useState(q);
  const [syncedQ, setSyncedQ] = useState(q);
  if (syncedQ !== q) {
    // The URL changed without a remount (back/forward or the sidebar link): show what it holds.
    setSyncedQ(q);
    setSearchText(q);
  }
  const { set } = url;

  const domain = url.get("domain");
  const source = url.get("source");
  const documentType = url.get("document_type");
  const status = url.get("status");
  const crawlStatus = url.get("crawl_status");
  const yearFrom = url.get("year_from");
  const yearTo = url.get("year_to");
  const sort = url.get("sort") || "updated";
  const page = Math.max(1, toInt(url.get("page")) ?? 1);

  const query: ResourceQuery = {
    q: q || undefined,
    domain: domain || undefined,
    source: source ? [source] : undefined,
    document_type: documentType ? [documentType] : undefined,
    status: status ? [status] : undefined,
    crawl_status: crawlStatus ? [crawlStatus] : undefined,
    year_from: toInt(yearFrom),
    year_to: toInt(yearTo),
    page,
    page_size: PAGE_SIZE,
    sort,
  };

  const facets = useQuery({ queryKey: queryKeys.facets(domain || undefined), queryFn: () => getFacets(domain || undefined) });
  const resources = useQuery({
    queryKey: queryKeys.resources(query),
    queryFn: ({ signal }) => listResources(query, signal),
    placeholderData: keepPreviousData,
  });

  const filterActive = Boolean(q || domain || source || documentType || status || crawlStatus || yearFrom || yearTo);
  const years = facets.data?.years ?? [];
  const setFilter = (key: string, value: string) => set({ [key]: value, page: null });

  return (
    <PageContainer>
      <PageHeader
        title="Resources"
        description="Every official document indexed from Bank Indonesia, OJK, SIKePO and DJP, with its legal status and processing state."
      />

      <section aria-label="Filters" className="space-y-3 rounded-lg border bg-card p-4">
        <div className="grid gap-3 sm:grid-cols-[1fr_auto]">
          <form
            role="search"
            className="min-w-0 space-y-1"
            onSubmit={(event: FormEvent) => {
              event.preventDefault();
              set({ q: searchText.trim(), page: null });
            }}
          >
            <Label htmlFor={searchId} className="text-xs text-muted-foreground">
              Search title or number (press Enter)
            </Label>
            <div className="relative">
              <Search className="pointer-events-none absolute left-3 top-1/2 size-4 -translate-y-1/2 text-muted-foreground" aria-hidden="true" />
              <Input
                id={searchId}
                type="search"
                value={searchText}
                onChange={(event) => setSearchText(event.target.value)}
                placeholder="e.g. POJK 11 Tahun 2026, manajemen risiko"
                className="pl-9"
                enterKeyHint="search"
                maxLength={200}
              />
            </div>
          </form>
          <div className="min-w-0 space-y-1 sm:w-48">
            <Label htmlFor={sortId} className="text-xs text-muted-foreground">
              Sort by
            </Label>
            <Select id={sortId} value={sort} onChange={(event) => set({ sort: event.target.value, page: null })}>
              {SORTS.map((option) => (
                <option key={option.value} value={option.value}>
                  {option.label}
                </option>
              ))}
            </Select>
          </div>
        </div>

        {facets.isError ? (
          <ErrorState error={facets.error} onRetry={() => void facets.refetch()} title="Could not load filters" compact />
        ) : (
          <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-4">
            <FacetSelect label="Domain" value={domain} onChange={(v) => setFilter("domain", v)} options={facets.data?.domains ?? []} />
            <FacetSelect label="Source" value={source} onChange={(v) => setFilter("source", v)} options={facets.data?.sources ?? []} />
            <FacetSelect
              label="Document type"
              value={documentType}
              onChange={(v) => setFilter("document_type", v)}
              options={facets.data?.document_types ?? []}
            />
            <FacetSelect label="Status" value={status} onChange={(v) => setFilter("status", v)} options={facets.data?.statuses ?? []} />
            <FacetSelect
              label="Processing status"
              value={crawlStatus}
              onChange={(v) => setFilter("crawl_status", v)}
              options={facets.data?.crawl_statuses ?? []}
            />
            <FacetSelect label="Year from" value={yearFrom} onChange={(v) => setFilter("year_from", v)} options={years} allLabel="Any" />
            <FacetSelect label="Year to" value={yearTo} onChange={(v) => setFilter("year_to", v)} options={years} allLabel="Any" />
            <div className="flex items-end">
              <Button
                variant="ghost"
                className="w-full sm:w-auto"
                disabled={!filterActive}
                onClick={() => {
                  setSearchText("");
                  set({
                    q: null,
                    domain: null,
                    source: null,
                    document_type: null,
                    status: null,
                    crawl_status: null,
                    year_from: null,
                    year_to: null,
                    page: null,
                  });
                }}
              >
                <X aria-hidden="true" />
                Clear filters
              </Button>
            </div>
          </div>
        )}
      </section>

      {resources.isError ? (
        <ErrorState error={resources.error} onRetry={() => void resources.refetch()} title="Could not load resources" />
      ) : resources.isLoading ? (
        <div className="space-y-2" aria-label="Loading resources">
          {Array.from({ length: 8 }, (_, index) => (
            <Skeleton key={index} className="h-12" />
          ))}
        </div>
      ) : resources.data && resources.data.items.length === 0 ? (
        <EmptyState
          icon={<FileX2 />}
          title={filterActive ? "No documents match these filters" : "No documents indexed yet"}
          description={
            filterActive
              ? "Try removing a filter or searching for a shorter term."
              : "An administrator can initialize the vector database from the Admin dashboard to crawl official sources."
          }
        />
      ) : resources.data ? (
        <div className="space-y-3">
          <div
            className="overflow-x-auto rounded-lg border bg-card"
            aria-busy={resources.isFetching}
            role="region"
            aria-label="Resources table"
            tabIndex={0}
          >
            <table className="w-full min-w-[68rem] text-left text-sm">
              <caption className="sr-only">Indexed documents</caption>
              <thead className="border-b bg-muted/50 text-xs uppercase tracking-wide text-muted-foreground">
                <tr>
                  <th scope="col" className="px-3 py-2 font-medium">Title</th>
                  <th scope="col" className="px-3 py-2 font-medium">Source</th>
                  <th scope="col" className="px-3 py-2 font-medium">Type</th>
                  <th scope="col" className="px-3 py-2 font-medium">Domain</th>
                  <th scope="col" className="px-3 py-2 font-medium">Status</th>
                  <th scope="col" className="px-3 py-2 font-medium">Issued</th>
                  <th scope="col" className="px-3 py-2 font-medium">Effective</th>
                  <th scope="col" className="px-3 py-2 font-medium">Updated</th>
                  <th scope="col" className="px-3 py-2 text-right font-medium">Chunks</th>
                  <th scope="col" className="px-3 py-2 font-medium">Processing</th>
                  <th scope="col" className="px-3 py-2 font-medium">Official URL</th>
                </tr>
              </thead>
              <tbody className="divide-y">
                {resources.data.items.map((item) => (
                  <tr key={item.id} className="align-top hover:bg-muted/30">
                    <td className="max-w-xs px-3 py-2.5">
                      <Link href={`/resources/${item.id}`} className="focus-ring rounded-sm font-medium hover:text-primary hover:underline">
                        {item.title}
                      </Link>
                      {item.document_number ? <p className="text-xs text-muted-foreground">{item.document_number}</p> : null}
                    </td>
                    <td className="px-3 py-2.5 text-xs">{item.source_name}</td>
                    <td className="px-3 py-2.5 text-xs">{item.document_type ?? NOT_SET}</td>
                    <td className="px-3 py-2.5 text-xs capitalize">{item.domain}</td>
                    <td className="px-3 py-2.5">
                      <StatusBadge status={item.status} label={item.status_label} />
                    </td>
                    <td className="whitespace-nowrap px-3 py-2.5 text-xs">{formatDate(item.enactment_date ?? item.publication_date)}</td>
                    <td className="whitespace-nowrap px-3 py-2.5 text-xs">{formatDate(item.effective_date)}</td>
                    <td className="whitespace-nowrap px-3 py-2.5 text-xs">{formatDate(item.updated_at)}</td>
                    <td className="px-3 py-2.5 text-right text-xs tabular-nums">{formatNumber(item.chunk_count)}</td>
                    <td className="px-3 py-2.5">
                      <ProcessingBadge status={item.crawl_status} />
                    </td>
                    <td className="px-3 py-2.5 text-xs">
                      {safeExternalUrl(item.url) ? <ExternalLink href={item.url}>Open</ExternalLink> : NOT_SET}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          <Pagination
            page={page}
            pageSize={PAGE_SIZE}
            total={resources.data.total}
            onPageChange={(next) => set({ page: next > 1 ? next : null })}
            label="documents"
          />
        </div>
      ) : null}
    </PageContainer>
  );
}
