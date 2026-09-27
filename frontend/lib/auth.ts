import { ApiError } from "@/lib/api/client";
import type { AppConfig } from "@/types/api";

export function loginHref(next: string): string {
  return `/login?next=${encodeURIComponent(next)}`;
}

/** Only allow same-origin relative paths as a post-login destination. */
export function safeNextPath(next: string | null | undefined): string {
  if (!next || !next.startsWith("/") || next.startsWith("//") || next.startsWith("/\\")) return "/";
  return next;
}

/**
 * A 401 sends the user to /login?next=<current path>, unless the backend reports
 * auth_enabled: false (local development, where every request is a local admin).
 */
export function redirectOnUnauthorized(error: unknown, config: AppConfig | undefined): void {
  if (!(error instanceof ApiError) || error.status !== 401 || typeof window === "undefined") return;
  if (config && !config.auth_enabled) return;
  if (window.location.pathname.startsWith("/login")) return;
  window.location.assign(loginHref(`${window.location.pathname}${window.location.search}`));
}
