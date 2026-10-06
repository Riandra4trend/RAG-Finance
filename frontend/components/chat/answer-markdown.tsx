"use client";

import { memo, useMemo, type ReactNode } from "react";
import ReactMarkdown, { type Components } from "react-markdown";
import rehypeHighlight from "rehype-highlight";
import remarkGfm from "remark-gfm";

import { CitationChip } from "@/components/chat/citation-chip";
import { normalizeMath } from "@/lib/math-text";
import { CITATION_HREF_PREFIX, remarkCitations } from "@/lib/remark-citations";
import { safeExternalUrl } from "@/lib/url";
import type { Citation } from "@/types/api";

interface AnswerMarkdownProps {
  content: string;
  citations: Citation[];
  itemKey: string;
  /**
   * Must be referentially stable: it feeds the memoized `components`, and a new `components.a`
   * would remount every chip and link (dropping a text selection) on each render.
   */
  onSelectCitation: (itemKey: string, number: number) => void;
}

function ExternalAnchor({ href, children }: { href?: string; children?: ReactNode }) {
  const safe = safeExternalUrl(href);
  if (!safe) return <span>{children}</span>;
  return (
    <a href={safe} target="_blank" rel="noopener noreferrer">
      {children}
    </a>
  );
}

/** Markdown answer with `[n]` markers rendered as citation chips. No raw HTML or image is ever rendered. */
export const AnswerMarkdown = memo(function AnswerMarkdown({
  content,
  citations,
  itemKey,
  onSelectCitation,
}: AnswerMarkdownProps) {
  const byNumber = useMemo(() => new Map(citations.map((citation) => [citation.number, citation])), [citations]);
  const numbers = useMemo(() => new Set(byNumber.keys()), [byNumber]);
  // LaTeX math is not typeset: show it as readable text ("5% × Rp60.000.000").
  const markdown = useMemo(() => normalizeMath(content), [content]);

  const components = useMemo<Components>(
    () => ({
      a: ({ href, children }) => {
        if (href?.startsWith(CITATION_HREF_PREFIX)) {
          const citation = byNumber.get(Number(href.slice(CITATION_HREF_PREFIX.length)));
          if (citation) {
            return <CitationChip citation={citation} onSelect={(number) => onSelectCitation(itemKey, number)} />;
          }
        }
        return <ExternalAnchor href={href}>{children}</ExternalAnchor>;
      },
      // An image would load with no click: a model-written URL could track the reader or carry
      // their data to a third party. Only its alt text is shown.
      img: ({ alt }) => (alt ? <span>{alt}</span> : null),
    }),
    [byNumber, itemKey, onSelectCitation],
  );

  return (
    <div className="prose-answer">
      <ReactMarkdown
        remarkPlugins={[remarkGfm, [remarkCitations, { numbers }]]}
        rehypePlugins={[rehypeHighlight]}
        components={components}
      >
        {markdown}
      </ReactMarkdown>
    </div>
  );
});
