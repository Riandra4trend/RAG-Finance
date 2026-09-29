"use client";

import { AlertCircle, ArrowLeft, FileX2 } from "lucide-react";
import Link from "next/link";

import { ResourceChunks } from "@/components/resources/resource-chunks";
import { ResourceMetadata } from "@/components/resources/resource-metadata";
import { ResourceRelations } from "@/components/resources/resource-relations";
import { ResourceSection } from "@/components/resources/resource-section";
import { ResourceVersions } from "@/components/resources/resource-versions";
import { PageContainer } from "@/components/shell/page-container";
import { Badge } from "@/components/ui/badge";
import { buttonVariants } from "@/components/ui/button";
import { ExternalLink } from "@/components/ui/external-link";
import { PageHeader } from "@/components/ui/page-header";
import { Skeleton } from "@/components/ui/skeleton";
import { HistoricalBadge, ProcessingBadge, StatusBadge } from "@/components/ui/status-badge";
import { EmptyState, ErrorDetails, ErrorState } from "@/components/ui/states";
import { useResource } from "@/hooks/use-api";
import { toApiError } from "@/lib/api/client";
import { formatDateTime } from "@/lib/format";
import { humanize, regulationStatus } from "@/lib/status";
import { safeExternalUrl } from "@/lib/url";
import type { ImportantArticle, ResourceDetail } from "@/types/api";

const headerLink = buttonVariants({ variant: "outline", size: "sm", className: "hover:no-underline" });

/** The API types these as lists of anything (LLM output), so keep only well-formed entries. */
function keyTopics(value: unknown): string[] {
  return Array.isArray(value) ? value.filter((topic): topic is string => typeof topic === "string" && topic.trim() !== "") : [];
}

function importantArticles(value: unknown): ImportantArticle[] {
  if (!Array.isArray(value)) return [];
  return value.flatMap((item): ImportantArticle[] => {
    if (typeof item !== "object" || item === null) return [];
    const { article, reason } = item as Record<string, unknown>;
    if (typeof article !== "string" || !article.trim()) return [];
    return [{ article, reason: typeof reason === "string" ? reason : "" }];
  });
}

function BackLink() {
  return (
    <Link
      href="/resources"
      className="focus-ring inline-flex items-center gap-1 rounded-sm text-sm text-muted-foreground hover:text-foreground"
    >
      <ArrowLeft className="size-4" aria-hidden="true" />
      All resources
    </Link>
  );
}

function SummarySection({ detail }: { detail: ResourceDetail }) {
  const topics = keyTopics(detail.key_topics);
  const articles = importantArticles(detail.important_articles);
  const empty = !detail.summary && topics.length === 0 && articles.length === 0;
  return (
    <ResourceSection id="resource-summary" title="Summary">
      {empty ? (
        <p className="text-sm text-muted-foreground">No summary has been generated for this document yet.</p>
      ) : (
        <div className="space-y-4">
          {detail.summary ? <p className="whitespace-pre-line text-sm leading-6">{detail.summary}</p> : null}
          {topics.length ? (
            <div>
              <h3 className="mb-1.5 text-sm font-semibold">Key topics</h3>
              <ul className="flex flex-wrap gap-1.5">
                {topics.map((topic, index) => (
                  <li key={`${index}-${topic}`}>
                    <Badge tone="evidence">{topic}</Badge>
                  </li>
                ))}
              </ul>
            </div>
          ) : null}
          {articles.length ? (
            <div>
              <h3 className="mb-1.5 text-sm font-semibold">Important articles</h3>
              <ul className="space-y-1 text-sm">
                {articles.map((item, index) => (
                  <li key={`${index}-${item.article}`}>
                    <span className="font-medium">{item.article}</span>
                    {item.reason ? <span className="text-muted-foreground"> — {item.reason}</span> : null}
                  </li>
                ))}
              </ul>
            </div>
          ) : null}
        </div>
      )}
    </ResourceSection>
  );
}

function ErrorsSection({ errors }: { errors: ResourceDetail["recent_errors"] }) {
  return (
    <ResourceSection id="resource-errors" title="Recent processing errors" description="The last 10 errors, newest first.">
      {errors.length === 0 ? (
        <p className="text-sm text-muted-foreground">No processing errors recorded.</p>
      ) : (
        <ul className="space-y-2">
          {errors.map((error, index) => (
            <li
              key={`${index}-${error.created_at}`}
              className="space-y-1 rounded-md border border-destructive/30 bg-destructive/5 p-3 text-destructive"
            >
              <ErrorDetails message={error.message} stage={error.stage} suggestedAction={error.suggested_action} />
              <p className="text-xs text-muted-foreground">
                {error.error_type} · {formatDateTime(error.created_at)}
              </p>
            </li>
          ))}
        </ul>
      )}
    </ResourceSection>
  );
}

function DetailSkeleton() {
  return (
    <div className="space-y-6" aria-label="Loading document">
      <div className="space-y-2">
        <Skeleton className="h-8 w-3/4" />
        <Skeleton className="h-4 w-1/3" />
      </div>
      <Skeleton className="h-6 w-64" />
      {Array.from({ length: 3 }, (_, index) => (
        <Skeleton key={index} className="h-40" />
      ))}
    </div>
  );
}

function DetailBody({ detail }: { detail: ResourceDetail }) {
  const officialPage = safeExternalUrl(detail.url);
  const officialFile = safeExternalUrl(detail.document_url);
  return (
    <>
      <PageHeader
        title={detail.title}
        description={[detail.document_number, detail.source_name].filter(Boolean).join(" · ")}
        actions={
          officialPage || officialFile ? (
            <>
              {officialPage ? (
                <ExternalLink href={officialPage} className={headerLink}>
                  Official page
                </ExternalLink>
              ) : null}
              {officialFile && officialFile !== officialPage ? (
                <ExternalLink href={officialFile} className={headerLink}>
                  Official file
                </ExternalLink>
              ) : null}
            </>
          ) : null
        }
      />

      <div className="space-y-2">
        <div className="flex flex-wrap items-center gap-2">
          <StatusBadge status={detail.status} label={detail.status_label} />
          {regulationStatus(detail.status).historical ? <HistoricalBadge /> : null}
          <ProcessingBadge status={detail.crawl_status} />
          <Badge tone="outline">{humanize(detail.domain)}</Badge>
          {detail.document_type ? <Badge tone="outline">{detail.document_type}</Badge> : null}
        </div>
        {detail.status_basis ? <p className="text-sm text-muted-foreground">Status basis: {detail.status_basis}</p> : null}
      </div>

      {detail.processing_error ? (
        <div role="alert" className="flex gap-3 rounded-lg border border-destructive/30 bg-destructive/10 p-4 text-destructive">
          <AlertCircle className="mt-0.5 size-4 shrink-0" aria-hidden="true" />
          <div className="min-w-0 space-y-1">
            <p className="text-sm font-semibold">Last processing error</p>
            <p className="break-words text-sm">{detail.processing_error}</p>
            {detail.crawl_status === "failed" ? (
              <p className="text-xs opacity-90">An administrator can retry failed documents from the Admin dashboard.</p>
            ) : null}
          </div>
        </div>
      ) : null}

      <SummarySection detail={detail} />
      <ResourceMetadata resource={detail} />
      <ResourceRelations relations={detail.relations} />
      <ResourceVersions documentId={detail.id} versions={detail.versions} />
      <ResourceChunks documentId={detail.id} total={detail.chunk_count} />
      <ErrorsSection errors={detail.recent_errors} />
    </>
  );
}

/** Resource detail: metadata, status, summary, relations, versions, chunk preview and recent processing errors. */
export function ResourceDetailView({ id }: { id: string }) {
  const resource = useResource(id);
  const status = resource.isError ? toApiError(resource.error).status : null;

  return (
    <PageContainer>
      <BackLink />
      {resource.isError ? (
        // 422: the id in the URL is not a UUID.
        status === 404 || status === 422 ? (
          <EmptyState
            icon={<FileX2 />}
            title="Document not found"
            description="It may have been removed, or the link is incorrect."
            action={
              <Link href="/resources" className={buttonVariants({ variant: "outline" })}>
                Browse resources
              </Link>
            }
          />
        ) : (
          <ErrorState error={resource.error} onRetry={() => void resource.refetch()} title="Could not load this document" />
        )
      ) : resource.data ? (
        <DetailBody detail={resource.data} />
      ) : (
        <DetailSkeleton />
      )}
    </PageContainer>
  );
}
