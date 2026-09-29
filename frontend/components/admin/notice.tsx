import { AlertTriangle, Info, XCircle } from "lucide-react";
import type { ReactNode } from "react";

import { cn } from "@/lib/utils";

const TONES = {
  info: { className: "border-primary/30 bg-primary/5 text-foreground", icon: Info, iconClass: "text-primary" },
  warning: { className: "border-warning/30 bg-warning/10 text-warning", icon: AlertTriangle, iconClass: "" },
  danger: { className: "border-destructive/30 bg-destructive/10 text-destructive", icon: XCircle, iconClass: "" },
} as const;

/** Inline callout for job warnings, quota stops and disabled actions. */
export function Notice({
  tone = "info",
  title,
  children,
  className,
}: {
  tone?: keyof typeof TONES;
  title?: ReactNode;
  children?: ReactNode;
  className?: string;
}) {
  const meta = TONES[tone];
  const Icon = meta.icon;
  return (
    <div role="note" className={cn("flex gap-3 rounded-lg border p-3 text-sm", meta.className, className)}>
      <Icon className={cn("mt-0.5 size-4 shrink-0", meta.iconClass)} aria-hidden="true" />
      <div className="min-w-0 flex-1 space-y-1">
        {title ? <p className="font-semibold">{title}</p> : null}
        {children ? <div className="break-words">{children}</div> : null}
      </div>
    </div>
  );
}
