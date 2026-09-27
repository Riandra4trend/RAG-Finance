import { resourceFileUrl } from "@/lib/api/endpoints";

/** Accept only absolute http(s) URLs coming from the API; anything else is not linkable. */
export function safeExternalUrl(value: string | null | undefined): string | null {
  if (!value) return null;
  try {
    const url = new URL(value);
    return url.protocol === "http:" || url.protocol === "https:" ? url.href : null;
  } catch {
    return null;
  }
}

interface LinkableSource {
  open_url?: string | null;
  document_url?: string | null;
  url?: string | null;
  document_id?: string | null;
  source_type?: string | null;
}

/**
 * Best official link for a citation: open_url, then document_url, then url.
 * Uploaded documents without an official URL fall back to the API's stored copy.
 */
export function officialHref(source: LinkableSource): string | null {
  const official =
    safeExternalUrl(source.open_url) ?? safeExternalUrl(source.document_url) ?? safeExternalUrl(source.url);
  if (official) return official;
  if (source.source_type === "upload" && source.document_id) return resourceFileUrl(source.document_id);
  return null;
}

export function hostOf(value: string): string {
  try {
    return new URL(value).hostname.replace(/^www\./, "");
  } catch {
    return "";
  }
}
