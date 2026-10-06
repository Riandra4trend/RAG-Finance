import { documentLabel, splitCitationMarkers } from "@/lib/citations";
import type { AssistantItem, ThreadItem } from "@/lib/chat-thread";
import { normalizeMath } from "@/lib/math-text";
import { regulationStatus } from "@/lib/status";
import { officialHref } from "@/lib/url";
import type { Citation } from "@/types/api";

/*
 * Plain-text copies of answers and conversations. Markdown is kept as the model wrote it, and
 * the `[n]` markers are resolved by a numbered source list. The answers are Indonesian, so the
 * labels written into the copied text are too ("Pertanyaan", "Jawaban", "Sumber").
 */

function markerNumbers(content: string): Set<number> {
  const numbers = new Set<number>();
  for (const segment of splitCitationMarkers(content)) {
    if (segment.type === "citation") numbers.add(segment.number);
  }
  return numbers;
}

function pageText(start: number | null, end: number | null): string | null {
  if (start == null && end == null) return null;
  if (start != null && end != null && end !== start) return `hlm. ${start}–${end}`;
  return `hlm. ${start ?? end}`;
}

/** "[1] UU 36 Tahun 2008 · Pasal 17 ayat (1) · hlm. 12 · Berlaku", then the official link on its own line. */
export function formatSourceLine(citation: Citation): string {
  const detail = [
    documentLabel(citation),
    citation.location,
    pageText(citation.page_start, citation.page_end),
    regulationStatus(citation.status, citation.status_label).label,
  ]
    .filter(Boolean)
    .join(" · ");
  const href = officialHref(citation);
  return href ? `[${citation.number}] ${detail}\n    ${href}` : `[${citation.number}] ${detail}`;
}

/**
 * The answer as written, followed by the sources its markers point to. `cited` is false on
 * live or stopped turns (and on some stored answers), so the markers themselves are scanned too.
 */
export function formatAnswerForCopy(item: Pick<AssistantItem, "content" | "citations">): string {
  const body = normalizeMath(item.content.trim());
  const markers = markerNumbers(body);
  const cited = item.citations
    .filter((citation) => citation.cited || markers.has(citation.number))
    .sort((a, b) => a.number - b.number);
  return cited.length ? `${body}\n\nSumber:\n${cited.map(formatSourceLine).join("\n")}` : body;
}

/** The whole conversation: the title, then Pertanyaan/Jawaban blocks separated by `---`. */
export function formatConversationForCopy(
  title: string | null | undefined,
  thread: ThreadItem[],
  domainLabel: (key: string | null) => string | null,
): string {
  const blocks: string[] = [];
  for (const item of thread) {
    if (item.kind === "user") {
      blocks.push(`Pertanyaan:\n${item.content.trim()}`);
      continue;
    }
    // An answer still streaming is incomplete and would be copied half-way through.
    if (item.status === "streaming") continue;
    const meta = [domainLabel(item.domain), item.model].filter(Boolean).join(" · ");
    const state =
      item.status === "stopped" ? " [dihentikan, jawaban sebagian]" : item.status === "error" ? " [gagal]" : "";
    const text = item.content.trim() ? formatAnswerForCopy(item) : (item.error?.message ?? "");
    blocks.push(`Jawaban${meta ? ` (${meta})` : ""}${state}:\n${text}`);
  }
  const header = title?.trim() ? `${title.trim()}\n\n` : "";
  return header + blocks.join("\n\n---\n\n");
}
