import { Download } from "lucide-react";

import { ResourceSection } from "@/components/resources/resource-section";
import { Badge } from "@/components/ui/badge";
import { ExternalLink } from "@/components/ui/external-link";
import { ProcessingBadge } from "@/components/ui/status-badge";
import { resourceFileUrl } from "@/lib/api/endpoints";
import { formatBytes, formatDateTime, formatNumber, NOT_SET } from "@/lib/format";
import { safeExternalUrl } from "@/lib/url";
import { cn } from "@/lib/utils";
import type { ResourceVersion, VersionFile } from "@/types/api";

const COLUMNS = [
  "Version",
  "Processing",
  "Extraction",
  "Pages",
  "OCR pages",
  "Characters",
  "Chunks",
  "Embedding model",
  "File hash",
  "Content hash",
  "Created",
  "Processed",
];
const NUMERIC = new Set(["Pages", "OCR pages", "Characters", "Chunks"]);

function Hash({ value }: { value: string | null }) {
  if (!value) return <>{NOT_SET}</>;
  return (
    <code className="text-xs" title={value}>
      {value.slice(0, 12)}
    </code>
  );
}

interface FileRowProps {
  documentId: string;
  file: VersionFile;
  position: number;
  /** The API serves stored copies of the latest version only. */
  isLatest: boolean;
}

function FileRow({ documentId, file, position, isLatest }: FileRowProps) {
  const details = [file.kind, file.role, file.size != null ? formatBytes(file.size) : null].filter(Boolean).join(" · ");
  return (
    <li className="flex flex-wrap items-baseline gap-x-3 gap-y-0.5 text-xs">
      <span className="min-w-0 break-all font-medium">{file.filename || `File ${position + 1}`}</span>
      {details ? <span className="text-muted-foreground">{details}</span> : null}
      {safeExternalUrl(file.url) ? <ExternalLink href={file.url}>Source URL</ExternalLink> : null}
      {isLatest && file.path ? (
        <a
          href={resourceFileUrl(documentId, file.index ?? 0)}
          target="_blank"
          rel="noopener noreferrer"
          className="focus-ring inline-flex items-center gap-1 rounded-sm text-primary hover:underline"
        >
          <Download className="size-3.5 shrink-0" aria-hidden="true" />
          Stored copy
          <span className="sr-only select-none">(opens in a new tab)</span>
        </a>
      ) : null}
    </li>
  );
}

/** Every stored version with its hashes, extraction method, OCR pages and files. */
export function ResourceVersions({ documentId, versions }: { documentId: string; versions: ResourceVersion[] }) {
  return (
    <ResourceSection
      id="resource-versions"
      title="Versions"
      description="Newest first. A new version is stored whenever the official file changes."
    >
      {versions.length === 0 ? (
        <p className="text-sm text-muted-foreground">No version has been downloaded yet.</p>
      ) : (
        <div className="overflow-x-auto rounded-md border" role="region" aria-label="Versions table" tabIndex={0}>
          <table className="w-full min-w-[72rem] text-left text-sm">
            <caption className="sr-only">Document versions</caption>
            <thead className="border-b bg-muted/50 text-xs uppercase tracking-wide text-muted-foreground">
              <tr>
                {COLUMNS.map((column) => (
                  <th key={column} scope="col" className={cn("px-3 py-2 font-medium", NUMERIC.has(column) && "text-right")}>
                    {column}
                  </th>
                ))}
              </tr>
            </thead>
            {versions.map((version) => (
              <tbody key={version.id} className="border-b last:border-b-0">
                <tr className="align-top">
                  <th scope="row" className="whitespace-nowrap px-3 py-2.5 text-left font-medium">
                    <span className="tabular-nums">#{version.version_number}</span>
                    {version.is_latest ? (
                      <Badge tone="primary" className="ml-2">
                        Latest
                      </Badge>
                    ) : null}
                  </th>
                  <td className="px-3 py-2.5">
                    <ProcessingBadge status={version.processing_status} />
                  </td>
                  <td className="px-3 py-2.5 text-xs">{version.extraction_method ?? NOT_SET}</td>
                  <td className="px-3 py-2.5 text-right text-xs tabular-nums">{formatNumber(version.page_count)}</td>
                  <td className="px-3 py-2.5 text-right text-xs tabular-nums">{formatNumber(version.ocr_page_count)}</td>
                  <td className="px-3 py-2.5 text-right text-xs tabular-nums">{formatNumber(version.text_char_count)}</td>
                  <td className="px-3 py-2.5 text-right text-xs tabular-nums">{formatNumber(version.chunk_count)}</td>
                  <td className="px-3 py-2.5 text-xs">{version.embedding_model ?? NOT_SET}</td>
                  <td className="px-3 py-2.5">
                    <Hash value={version.file_hash} />
                  </td>
                  <td className="px-3 py-2.5">
                    <Hash value={version.content_hash} />
                  </td>
                  <td className="whitespace-nowrap px-3 py-2.5 text-xs">{formatDateTime(version.created_at)}</td>
                  <td className="whitespace-nowrap px-3 py-2.5 text-xs">{formatDateTime(version.processed_at)}</td>
                </tr>
                {version.files.length > 0 ? (
                  <tr>
                    <td colSpan={COLUMNS.length} className="px-3 pb-3 pt-0">
                      <p className="sr-only select-none">Files of version {version.version_number}</p>
                      <ul className="space-y-1 rounded-md bg-muted/40 px-3 py-2">
                        {version.files.map((file, position) => (
                          <FileRow
                            key={`${position}-${file.sha256 ?? ""}`}
                            documentId={documentId}
                            file={file}
                            position={position}
                            isLatest={version.is_latest}
                          />
                        ))}
                      </ul>
                    </td>
                  </tr>
                ) : null}
              </tbody>
            ))}
          </table>
        </div>
      )}
    </ResourceSection>
  );
}
