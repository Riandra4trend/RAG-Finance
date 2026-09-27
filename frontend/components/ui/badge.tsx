import type { HTMLAttributes } from "react";

import type { StatusTone } from "@/lib/status";
import { cn } from "@/lib/utils";

export type BadgeTone = StatusTone | "evidence" | "primary" | "outline";

const TONES: Record<BadgeTone, string> = {
  success: "border-success/30 bg-success/10 text-success",
  warning: "border-warning/30 bg-warning/10 text-warning",
  danger: "border-destructive/30 bg-destructive/10 text-destructive",
  muted: "border-border bg-muted text-muted-foreground",
  evidence: "border-accent/30 bg-accent/10 text-accent",
  primary: "border-primary/30 bg-primary/10 text-primary",
  outline: "border-border bg-transparent text-foreground",
};

export interface BadgeProps extends HTMLAttributes<HTMLSpanElement> {
  tone?: BadgeTone;
}

export function Badge({ className, tone = "muted", ...props }: BadgeProps) {
  return (
    <span
      className={cn(
        "inline-flex max-w-full items-center gap-1 rounded-full border px-2 py-0.5 text-xs font-medium leading-5 [&_svg]:size-3 [&_svg]:shrink-0",
        TONES[tone],
        className,
      )}
      {...props}
    />
  );
}
