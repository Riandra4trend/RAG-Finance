import { Link2 } from "lucide-react";
import Link from "next/link";

import { ResourceSection } from "@/components/resources/resource-section";
import { Badge } from "@/components/ui/badge";
import { humanize } from "@/lib/status";
import type { ResourceRelation } from "@/types/api";

const ORIGINS: Record<string, string> = {
  text_extraction: "From text",
  source_metadata: "From source metadata",
};

const GROUPS = [
  { direction: "outgoing", title: "This document" },
  { direction: "incoming", title: "Referenced by" },
] as const;

function RelationRow({ relation }: { relation: ResourceRelation }) {
  return (
    <li className="flex gap-2 text-sm">
      <Link2 className="mt-1 size-3.5 shrink-0 text-muted-foreground" aria-hidden="true" />
      <div className="min-w-0 flex-1">
        <span className="text-muted-foreground">{relation.relation}</span>{" "}
        {relation.target_document_id ? (
          <Link
            href={`/resources/${relation.target_document_id}`}
            className="focus-ring rounded-sm font-medium text-primary hover:underline"
          >
            {relation.reference}
          </Link>
        ) : (
          <>
            <span className="font-medium">{relation.reference}</span>
            {relation.target_regulation_key ? (
              <span className="text-xs text-muted-foreground"> ({relation.target_regulation_key})</span>
            ) : null}
          </>
        )}{" "}
        <Badge tone="muted" className="align-middle">
          {ORIGINS[relation.origin] ?? humanize(relation.origin)}
        </Badge>
      </div>
    </li>
  );
}

/** Legal relations: outgoing ones this document declares, incoming ones other documents declare about it. */
export function ResourceRelations({ relations }: { relations: ResourceRelation[] }) {
  return (
    <ResourceSection id="resource-relations" title="Relations">
      {relations.length === 0 ? (
        <p className="text-sm text-muted-foreground">No relations recorded.</p>
      ) : (
        <div className="space-y-4">
          {GROUPS.map((group) => {
            const items = relations.filter((relation) => relation.direction === group.direction);
            if (items.length === 0) return null;
            return (
              <div key={group.direction}>
                <h3 className="mb-1.5 text-sm font-semibold">{group.title}</h3>
                <ul className="space-y-1.5">
                  {items.map((relation, index) => (
                    <RelationRow key={`${relation.relation_type}-${relation.reference}-${index}`} relation={relation} />
                  ))}
                </ul>
              </div>
            );
          })}
        </div>
      )}
    </ResourceSection>
  );
}
