import type { Citation } from "@/types/api";

export type AnswerSegment = { type: "text"; value: string } | { type: "citation"; number: number };

const MARKER = /\[(\d{1,3})\]/g;

/** Split a text run into plain text and `[n]` citation markers. */
export function splitCitationMarkers(text: string): AnswerSegment[] {
  const segments: AnswerSegment[] = [];
  let last = 0;
  for (const match of text.matchAll(MARKER)) {
    const index = match.index ?? 0;
    if (index > last) segments.push({ type: "text", value: text.slice(last, index) });
    segments.push({ type: "citation", number: Number(match[1]) });
    last = index + match[0].length;
  }
  if (last < text.length) segments.push({ type: "text", value: text.slice(last) });
  return segments;
}

/** Cited sources first (by number), then the other retrieved sources. */
export function partitionCitations(citations: Citation[]): { cited: Citation[]; other: Citation[] } {
  const sorted = [...citations].sort((a, b) => a.number - b.number);
  return { cited: sorted.filter((c) => c.cited), other: sorted.filter((c) => !c.cited) };
}

export function pageLabel(start: number | null, end: number | null): string | null {
  if (start == null && end == null) return null;
  if (start != null && end != null && end !== start) return `pp. ${start}–${end}`;
  return `p. ${start ?? end}`;
}

export function documentLabel(citation: Pick<Citation, "document_number" | "title">): string {
  return citation.document_number || citation.title;
}

/** One-line summary used in chip tooltips and accessible names. */
export function citationSummary(citation: Citation): string {
  return [documentLabel(citation), citation.location, pageLabel(citation.page_start, citation.page_end)]
    .filter(Boolean)
    .join(" · ");
}
