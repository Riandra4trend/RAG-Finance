export type StatusTone = "success" | "warning" | "danger" | "muted";

export interface StatusMeta {
  label: string;
  tone: StatusTone;
  historical: boolean;
}

const STATUS: Record<string, StatusMeta> = {
  active: { label: "Berlaku", tone: "success", historical: false },
  inactive: { label: "Tidak berlaku", tone: "warning", historical: true },
  revoked: { label: "Dicabut", tone: "danger", historical: true },
  unknown: { label: "Status belum terverifikasi", tone: "muted", historical: false },
};

/** Badge meta for a regulation status; the API label wins when provided. */
export function regulationStatus(status: string, apiLabel?: string | null): StatusMeta {
  const meta = STATUS[status] ?? STATUS.unknown;
  return { ...meta, label: apiLabel?.trim() || meta.label };
}

const PROCESSING: Record<string, { label: string; tone: StatusTone }> = {
  completed: { label: "Indexed", tone: "success" },
  processing: { label: "Processing", tone: "warning" },
  running: { label: "Running", tone: "warning" },
  pending: { label: "Pending", tone: "muted" },
  queued: { label: "Queued", tone: "muted" },
  failed: { label: "Failed", tone: "danger" },
  skipped: { label: "Skipped", tone: "muted" },
  completed_with_errors: { label: "Completed with errors", tone: "warning" },
  cancelled: { label: "Cancelled", tone: "muted" },
  interrupted: { label: "Interrupted", tone: "danger" },
  success: { label: "Success", tone: "success" },
  hybrid: { label: "Hybrid answer", tone: "warning" },
  no_evidence: { label: "No evidence", tone: "warning" },
  general: { label: "General answer", tone: "warning" },
  error: { label: "Error", tone: "danger" },
  stopped: { label: "Stopped", tone: "muted" },
};

export function processingStatus(status: string): { label: string; tone: StatusTone } {
  return PROCESSING[status] ?? { label: humanize(status), tone: "muted" };
}

export function humanize(value: string): string {
  const text = value.replace(/[_-]+/g, " ").trim();
  return text ? text.charAt(0).toUpperCase() + text.slice(1) : value;
}
