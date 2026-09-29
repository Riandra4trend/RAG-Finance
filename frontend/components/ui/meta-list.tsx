import { Fragment, type ReactNode } from "react";

import { cn } from "@/lib/utils";

export interface MetaItem {
  label: string;
  /** Items whose value is null, undefined or "" are not rendered. */
  value: ReactNode | null | undefined;
}

interface MetaListProps {
  items: MetaItem[];
  /** Label/value pairs per row on wider screens. */
  columns?: 1 | 2;
  className?: string;
}

/** Definition list of label/value pairs (same layout as the source preview's rows). */
export function MetaList({ items, columns = 2, className }: MetaListProps) {
  const visible = items.filter((item) => item.value !== null && item.value !== undefined && item.value !== "");
  if (visible.length === 0) return null;
  return (
    <dl
      className={cn(
        "grid grid-cols-[minmax(6rem,auto)_1fr] gap-x-3 gap-y-1 text-sm",
        columns === 2 && "sm:grid-cols-[minmax(6rem,auto)_1fr_minmax(6rem,auto)_1fr]",
        className,
      )}
    >
      {visible.map((item, index) => (
        <Fragment key={`${index}-${item.label}`}>
          <dt className="text-muted-foreground">{item.label}</dt>
          <dd className="min-w-0 break-words">{item.value}</dd>
        </Fragment>
      ))}
    </dl>
  );
}
