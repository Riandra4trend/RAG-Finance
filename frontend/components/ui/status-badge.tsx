import { AlertTriangle, Ban, CheckCircle2, CircleHelp, History } from "lucide-react";

import { Badge } from "@/components/ui/badge";
import { processingStatus, regulationStatus } from "@/lib/status";

const ICONS = { success: CheckCircle2, warning: History, danger: Ban, muted: CircleHelp } as const;

/** Regulation status: Berlaku / Tidak berlaku / Dicabut / Status belum terverifikasi. */
export function StatusBadge({ status, label, className }: { status: string; label?: string | null; className?: string }) {
  const meta = regulationStatus(status, label);
  const Icon = ICONS[meta.tone];
  return (
    <Badge tone={meta.tone} className={className}>
      <Icon aria-hidden="true" />
      <span className="truncate">{meta.label}</span>
    </Badge>
  );
}

/** Visible label for historical (inactive/revoked) sources. */
export function HistoricalBadge({ className }: { className?: string }) {
  return (
    <Badge tone="warning" className={className}>
      <AlertTriangle aria-hidden="true" />
      Historical
    </Badge>
  );
}

export function ProcessingBadge({ status, className }: { status: string; className?: string }) {
  const meta = processingStatus(status);
  return (
    <Badge tone={meta.tone} className={className}>
      {meta.label}
    </Badge>
  );
}
