import { AlertTriangle, CheckCircle2, CircleHelp, Gauge, KeyRound, XCircle, type LucideIcon } from "lucide-react";

import { Badge, type BadgeTone } from "@/components/ui/badge";
import type { ConnectionStatus } from "@/types/api";

const STATUS: Record<ConnectionStatus, { label: string; tone: BadgeTone; icon: LucideIcon }> = {
  ok: { label: "Working", tone: "success", icon: CheckCircle2 },
  invalid_key: { label: "Invalid key", tone: "danger", icon: XCircle },
  quota: { label: "Quota exceeded", tone: "warning", icon: Gauge },
  error: { label: "Error", tone: "danger", icon: AlertTriangle },
  unverified: { label: "Not verified", tone: "muted", icon: CircleHelp },
  undecryptable: { label: "Cannot decrypt – re-enter key", tone: "danger", icon: KeyRound },
};

export function connectionStatusMeta(status: string) {
  return STATUS[status as ConnectionStatus] ?? { label: status, tone: "muted" as const, icon: CircleHelp };
}

/** State of an API key: last test result, or what the server saw when it last used the key. */
export function ConnectionStatusBadge({ status }: { status: string }) {
  const meta = connectionStatusMeta(status);
  const Icon = meta.icon;
  return (
    <Badge tone={meta.tone}>
      <Icon aria-hidden="true" />
      {meta.label}
    </Badge>
  );
}
