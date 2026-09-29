import { amendmentNoteLabel } from "@/components/observability/trace-format";
import { Badge } from "@/components/ui/badge";
import { formatNumber } from "@/lib/format";
import type { ContextItem } from "@/types/api";

interface ContextListProps {
  items: ContextItem[];
  citedChunkIds?: ReadonlySet<string>;
}

/** The numbered evidence sent to the model, as `[n] document · location · tokens`. */
export function ContextList({ items, citedChunkIds }: ContextListProps) {
  const list = items ?? [];
  if (list.length === 0) {
    return <p className="text-sm text-muted-foreground">No context was sent to the model.</p>;
  }
  const textLogged = list.some((item) => item.text != null);
  return (
    <div className="space-y-3">
      {textLogged ? null : (
        <p className="text-xs text-muted-foreground">Context text is not logged (LOG_RETRIEVAL_CONTEXT is off).</p>
      )}
      <ol className="space-y-2">
        {list.map((item) => (
          <li key={`${item.number}-${item.chunk_id}`} className="rounded-md border p-3">
            <div className="flex flex-wrap items-center gap-x-2 gap-y-1 text-sm">
              <span className="font-semibold tabular-nums text-accent">[{item.number}]</span>
              <span className="font-medium">{item.document}</span>
              <span className="text-muted-foreground">
                {[item.location, `${formatNumber(item.tokens)} tokens`].filter(Boolean).join(" · ")}
              </span>
              {citedChunkIds?.has(item.chunk_id) ? <Badge tone="evidence">Cited</Badge> : null}
            </div>
            {item.amendments?.length ? (
              <ul className="mt-1.5 space-y-1" aria-label="Amendment links">
                {item.amendments.map((note, index) => (
                  <li key={`${note.role}-${note.article}-${index}`} className="flex flex-wrap items-center gap-2 text-xs">
                    <Badge tone={note.role === "superseded" ? "warning" : "primary"}>
                      {note.role === "superseded" ? "Amended" : note.role === "amending" ? "Amendment" : "Cites amended"}
                    </Badge>
                    <span className="text-muted-foreground">{amendmentNoteLabel(note)}</span>
                  </li>
                ))}
              </ul>
            ) : null}
            {item.text != null ? (
              <p className="mt-2 max-h-64 overflow-y-auto whitespace-pre-wrap rounded-md bg-muted/40 p-2 font-serif text-sm leading-6">
                {item.text}
              </p>
            ) : null}
          </li>
        ))}
      </ol>
    </div>
  );
}
