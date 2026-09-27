"use client";

import { AlertCircle, RotateCcw, ShieldAlert } from "lucide-react";
import type { ReactNode } from "react";

import { Button } from "@/components/ui/button";
import { toApiError } from "@/lib/api/client";
import { cn } from "@/lib/utils";

interface ErrorDetailsProps {
  message: string;
  stage?: string | null;
  suggestedAction?: string | null;
}

/** "Stage: … · Suggested action: …" line from the API error envelope. */
export function ErrorDetails({ message, stage, suggestedAction }: ErrorDetailsProps) {
  return (
    <div className="space-y-1">
      <p className="text-sm font-medium">{message}</p>
      {stage || suggestedAction ? (
        <p className="text-xs opacity-90">
          {stage ? <span>Stage: {stage}</span> : null}
          {stage && suggestedAction ? <span aria-hidden="true"> · </span> : null}
          {suggestedAction ? <span>Suggested action: {suggestedAction}</span> : null}
        </p>
      ) : null}
    </div>
  );
}

interface ErrorStateProps {
  error: unknown;
  onRetry?: () => void;
  title?: string;
  className?: string;
  compact?: boolean;
}

export function ErrorState({ error, onRetry, title, className, compact }: ErrorStateProps) {
  const apiError = toApiError(error);
  if (apiError.status === 403) return <ForbiddenState className={className} />;
  return (
    <div
      role="alert"
      className={cn(
        "flex gap-3 rounded-lg border border-destructive/30 bg-destructive/10 text-destructive",
        compact ? "p-3" : "p-4",
        className,
      )}
    >
      <AlertCircle className="mt-0.5 size-4 shrink-0" aria-hidden="true" />
      <div className="min-w-0 flex-1 space-y-2">
        {title ? <p className="text-sm font-semibold">{title}</p> : null}
        <ErrorDetails message={apiError.message} stage={apiError.stage} suggestedAction={apiError.suggestedAction} />
        {onRetry ? (
          <Button variant="outline" size="sm" onClick={onRetry} className="text-foreground">
            <RotateCcw aria-hidden="true" />
            Retry
          </Button>
        ) : null}
      </div>
    </div>
  );
}

export function ForbiddenState({ className }: { className?: string }) {
  return (
    <div role="alert" className={cn("mx-auto flex max-w-md flex-col items-center gap-3 py-16 text-center", className)}>
      <ShieldAlert className="size-8 text-warning" aria-hidden="true" />
      <h2 className="font-serif text-lg font-semibold">Administrator access required</h2>
      <p className="text-sm text-muted-foreground">
        This area is limited to administrators. Ask an administrator for access if you need it.
      </p>
    </div>
  );
}

interface EmptyStateProps {
  icon?: ReactNode;
  title: string;
  description?: ReactNode;
  action?: ReactNode;
  className?: string;
}

export function EmptyState({ icon, title, description, action, className }: EmptyStateProps) {
  return (
    <div className={cn("flex flex-col items-center gap-2 px-4 py-12 text-center", className)}>
      {icon ? <div className="text-muted-foreground [&_svg]:size-7">{icon}</div> : null}
      <p className="font-medium">{title}</p>
      {description ? <p className="max-w-md text-sm text-muted-foreground">{description}</p> : null}
      {action ? <div className="mt-2">{action}</div> : null}
    </div>
  );
}
