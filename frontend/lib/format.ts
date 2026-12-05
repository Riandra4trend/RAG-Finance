const dateFormatter = new Intl.DateTimeFormat("en-GB", { day: "numeric", month: "short", year: "numeric" });
const dateTimeFormatter = new Intl.DateTimeFormat("en-GB", {
  day: "numeric",
  month: "short",
  year: "numeric",
  hour: "2-digit",
  minute: "2-digit",
});
const numberFormatter = new Intl.NumberFormat("en-US");

export const NOT_SET = "-";

function parse(value: string | null | undefined): Date | null {
  if (!value) return null;
  const date = new Date(value);
  return Number.isNaN(date.getTime()) ? null : date;
}

export function formatDate(value: string | null | undefined): string {
  const date = parse(value);
  return date ? dateFormatter.format(date) : NOT_SET;
}

export function formatDateTime(value: string | null | undefined): string {
  const date = parse(value);
  return date ? dateTimeFormatter.format(date) : NOT_SET;
}

export function formatNumber(value: number | null | undefined): string {
  return value == null ? NOT_SET : numberFormatter.format(value);
}

export function formatBytes(bytes: number | null | undefined): string {
  if (bytes == null) return NOT_SET;
  const units = ["B", "KB", "MB", "GB", "TB"];
  let value = bytes;
  let unit = 0;
  while (value >= 1024 && unit < units.length - 1) {
    value /= 1024;
    unit += 1;
  }
  return `${value.toFixed(value >= 10 || unit === 0 ? 0 : 1)} ${units[unit]}`;
}

export function formatMs(ms: number | null | undefined): string {
  if (ms == null) return NOT_SET;
  return ms >= 1000 ? `${(ms / 1000).toFixed(1)} s` : `${Math.round(ms)} ms`;
}

export function formatCost(value: number | null | undefined): string {
  if (value == null) return NOT_SET;
  return `$${value.toFixed(value < 1 ? 4 : 2)}`;
}

export function formatPercent(value: number | null | undefined): string {
  return value == null ? NOT_SET : `${(value * 100).toFixed(1)}%`;
}

export function formatScore(value: number | null | undefined, digits = 3): string {
  return value == null || Number.isNaN(value) ? NOT_SET : value.toFixed(digits);
}

/** Human duration: "12 s", "3 min 05 s", "1 h 02 min". */
export function formatDuration(ms: number | null | undefined): string {
  if (ms == null || Number.isNaN(ms)) return NOT_SET;
  const totalSeconds = Math.max(0, Math.floor(ms / 1000));
  const pad = (value: number) => String(value).padStart(2, "0");
  if (totalSeconds < 60) return `${totalSeconds} s`;
  const minutes = Math.floor(totalSeconds / 60);
  if (minutes < 60) return `${minutes} min ${pad(totalSeconds % 60)} s`;
  return `${Math.floor(minutes / 60)} h ${pad(minutes % 60)} min`;
}

/**
 * Milliseconds from `fromIso` to `toIso`, or to `nowMs` while `toIso` is empty (a running job).
 * The caller passes the current time: reading the clock during render breaks the purity rule.
 */
export function elapsedMs(
  fromIso: string | null | undefined,
  toIso: string | null | undefined,
  nowMs: number,
): number | null {
  const from = parse(fromIso);
  if (!from) return null;
  const to = parse(toIso);
  return Math.max(0, (to ? to.getTime() : nowMs) - from.getTime());
}
