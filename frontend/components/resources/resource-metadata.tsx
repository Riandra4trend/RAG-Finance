"use client";

import { ResourceSection } from "@/components/resources/resource-section";
import { MetaList, type MetaItem } from "@/components/ui/meta-list";
import { useIsAdmin } from "@/hooks/use-api";
import { formatDate, formatDateTime, formatNumber } from "@/lib/format";
import { humanize } from "@/lib/status";
import type { ResourceDetail } from "@/types/api";

type Primitive = string | number | boolean;

function isPrimitive(value: unknown): value is Primitive {
  return typeof value === "string" || typeof value === "number" || typeof value === "boolean";
}

function primitiveText(value: Primitive): string {
  if (typeof value === "boolean") return value ? "Yes" : "No";
  return String(value);
}

/**
 * Displayable tags: primitive values and lists of primitives (e.g. DJP `jenis_pajak`, SIKePO `objek`).
 * Nested objects and empty values are skipped.
 */
export function tagEntries(tags: Record<string, unknown> | null | undefined): [string, string][] {
  return Object.entries(tags ?? {}).flatMap(([key, value]): [string, string][] => {
    const text = Array.isArray(value)
      ? value.filter(isPrimitive).map(primitiveText).join(", ")
      : isPrimitive(value)
        ? primitiveText(value)
        : "";
    return text.trim() ? [[key, text]] : [];
  });
}

const languageNames = new Intl.DisplayNames(["en"], { type: "language" });

/** "id" → "Indonesian"; an invalid code is shown as stored. */
function languageLabel(code: string): string {
  try {
    return languageNames.of(code) ?? code;
  } catch {
    return code;
  }
}

const date = (value: string | null) => (value ? formatDate(value) : null);
const dateTime = (value: string | null) => (value ? formatDateTime(value) : null);

/** Every metadata field of a document. Raw source metadata is admin-only: uploads record storage paths there. */
export function ResourceMetadata({ resource }: { resource: ResourceDetail }) {
  const isAdmin = useIsAdmin();
  const tags = tagEntries(resource.tags);
  const sourceMetadata = resource.source_metadata ?? {};

  const items: MetaItem[] = [
    { label: "Source", value: `${resource.source_name} (${humanize(resource.source_type)})` },
    { label: "Domain", value: humanize(resource.domain) },
    { label: "Document number", value: resource.document_number },
    { label: "Document type", value: resource.document_type },
    { label: "Regulation type", value: resource.regulation_type },
    { label: "Regulation key", value: resource.regulation_key ? <code className="text-xs">{resource.regulation_key}</code> : null },
    { label: "Issuer", value: resource.issuer },
    { label: "Year", value: resource.year },
    { label: "Subject", value: resource.subject },
    { label: "Published", value: date(resource.publication_date) },
    { label: "Enacted", value: date(resource.enactment_date) },
    { label: "Promulgated", value: date(resource.promulgation_date) },
    { label: "Effective", value: date(resource.effective_date) },
    { label: "Language", value: resource.language ? languageLabel(resource.language) : null },
    { label: "Chunks", value: formatNumber(resource.chunk_count) },
    { label: "Versions", value: formatNumber(resource.version_count) },
    { label: "Last crawled", value: dateTime(resource.last_crawled_at) },
    { label: "Last processed", value: dateTime(resource.last_processed_at) },
    { label: "Updated", value: dateTime(resource.updated_at) },
    {
      label: "Tags",
      value: tags.length ? (
        <ul className="space-y-0.5">
          {tags.map(([key, text]) => (
            <li key={key}>
              <span className="text-muted-foreground">{humanize(key)}:</span> {text}
            </li>
          ))}
        </ul>
      ) : null,
    },
  ];

  return (
    <ResourceSection id="resource-metadata" title="Metadata">
      <div className="space-y-4">
        <MetaList items={items} />
        {isAdmin && Object.keys(sourceMetadata).length > 0 ? (
          <details className="rounded-md border bg-muted/30">
            <summary className="focus-ring cursor-pointer rounded-md px-3 py-2 text-sm font-medium">
              Source metadata <span className="font-normal text-muted-foreground">(administrators only)</span>
            </summary>
            <pre className="max-h-80 overflow-auto border-t px-3 py-2 text-xs leading-5">
              {JSON.stringify(sourceMetadata, null, 2)}
            </pre>
          </details>
        ) : null}
      </div>
    </ResourceSection>
  );
}
