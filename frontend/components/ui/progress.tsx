import { cn } from "@/lib/utils";

interface ProgressProps {
  /** Null while the total is unknown: an indeterminate, pulsing bar. */
  value: number | null;
  max?: number;
  /** Accessible name, e.g. "Documents processed". */
  label: string;
  className?: string;
}

export function Progress({ value, max = 100, label, className }: ProgressProps) {
  const indeterminate = value === null || !Number.isFinite(value);
  const clamped = indeterminate ? 0 : Math.min(Math.max(value, 0), max);
  const percent = max > 0 ? (clamped / max) * 100 : 0;
  return (
    <div
      role="progressbar"
      aria-label={label}
      aria-valuemin={0}
      aria-valuemax={max}
      aria-valuenow={indeterminate ? undefined : clamped}
      className={cn("h-2 w-full overflow-hidden rounded-full bg-muted", className)}
    >
      <div
        className={cn("h-full rounded-full bg-primary transition-[width] duration-500", indeterminate && "animate-shimmer")}
        style={{ width: indeterminate ? "100%" : `${percent}%` }}
      />
    </div>
  );
}
