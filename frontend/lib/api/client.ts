import type { ApiErrorEnvelope } from "@/types/api";

export const API_BASE_URL = (process.env.NEXT_PUBLIC_API_BASE_URL ?? "http://localhost:8000").replace(/\/+$/, "");

type QueryValue = string | number | boolean | null | undefined;
export type QueryParams = Record<string, QueryValue | readonly QueryValue[]>;

/** Human fallbacks so a bare status code is never shown to the user. */
const STATUS_MESSAGES: Record<number, string> = {
  400: "The request was not accepted by the server.",
  401: "Your session has expired. Please sign in again.",
  403: "Administrator access required.",
  404: "The requested item was not found.",
  409: "This action conflicts with the current state. Refresh and try again.",
  413: "The file is larger than the server accepts.",
  422: "Some of the submitted values are invalid.",
  429: "Too many requests. Wait a moment and try again.",
  502: "The API server is temporarily unreachable.",
  503: "The service is temporarily unavailable. Try again shortly.",
  504: "The server took too long to respond.",
};

export class ApiError extends Error {
  readonly code: string;
  readonly status: number;
  readonly stage: string | null;
  readonly suggestedAction: string | null;
  readonly requestId: string | null;
  /** Structured context from the error envelope, e.g. `{ job_id, job_type }` on an ingestion 409. */
  readonly details: Record<string, unknown> | null;

  constructor(options: {
    code: string;
    message: string;
    status: number;
    stage?: string | null;
    suggestedAction?: string | null;
    requestId?: string | null;
    details?: Record<string, unknown> | null;
  }) {
    super(options.message);
    this.name = "ApiError";
    this.code = options.code;
    this.status = options.status;
    this.stage = options.stage ?? null;
    this.suggestedAction = options.suggestedAction ?? null;
    this.requestId = options.requestId ?? null;
    this.details = options.details ?? null;
  }
}

export function fallbackMessage(status: number): string {
  if (STATUS_MESSAGES[status]) return STATUS_MESSAGES[status];
  if (status >= 500) return "The server could not complete the request. Try again in a moment.";
  return "The request could not be completed.";
}

function isEnvelope(value: unknown): value is ApiErrorEnvelope {
  if (typeof value !== "object" || value === null || !("error" in value)) return false;
  const inner = (value as { error: unknown }).error;
  return typeof inner === "object" && inner !== null && typeof (inner as { message?: unknown }).message === "string";
}

/** Convert a non-2xx response body into an `ApiError`, tolerating non-JSON bodies. */
export function errorFromResponse(status: number, body: unknown): ApiError {
  if (isEnvelope(body)) {
    const { code, message, stage, suggested_action, request_id, details } = body.error;
    return new ApiError({
      code: code || `http_${status}`,
      message: message.trim() || fallbackMessage(status),
      status,
      stage,
      suggestedAction: suggested_action,
      requestId: request_id,
      details,
    });
  }
  return new ApiError({ code: `http_${status}`, message: fallbackMessage(status), status });
}

export function networkError(): ApiError {
  return new ApiError({
    code: "network_error",
    message: "Cannot reach the API server. Check that the backend is running and reachable.",
    status: 0,
    suggestedAction: `Verify that ${API_BASE_URL} is reachable from this browser.`,
  });
}

/** Normalise any thrown value into an ApiError-like shape for display. */
export function toApiError(error: unknown): ApiError {
  if (error instanceof ApiError) return error;
  return new ApiError({ code: "unexpected_error", message: "Something went wrong. Try again.", status: 0 });
}

export function buildQuery(params?: QueryParams): string {
  if (!params) return "";
  const search = new URLSearchParams();
  for (const [key, value] of Object.entries(params)) {
    const values = Array.isArray(value) ? value : [value];
    for (const item of values) {
      if (item === undefined || item === null || item === "") continue;
      search.append(key, String(item));
    }
  }
  const text = search.toString();
  return text ? `?${text}` : "";
}

export function apiUrl(path: string, params?: QueryParams): string {
  return `${API_BASE_URL}/api${path}${buildQuery(params)}`;
}

export interface RequestOptions {
  method?: "GET" | "POST" | "PUT" | "PATCH" | "DELETE";
  params?: QueryParams;
  /** Serialised as JSON. */
  json?: unknown;
  /** Sent as multipart/form-data; the browser sets the boundary. */
  form?: FormData;
  signal?: AbortSignal;
  headers?: Record<string, string>;
}

/** Low-level fetch with base URL, credentials and error envelope handling. Returns the raw response. */
export async function apiFetch(path: string, options: RequestOptions = {}): Promise<Response> {
  const headers: Record<string, string> = { Accept: "application/json", ...options.headers };
  let body: BodyInit | undefined;
  if (options.json !== undefined) {
    headers["Content-Type"] = "application/json";
    body = JSON.stringify(options.json);
  } else if (options.form) {
    body = options.form;
  }

  let response: Response;
  try {
    response = await fetch(apiUrl(path, options.params), {
      method: options.method ?? "GET",
      credentials: "include",
      headers,
      body,
      signal: options.signal,
    });
  } catch (error) {
    if (error instanceof DOMException && error.name === "AbortError") throw error;
    throw networkError();
  }

  if (!response.ok) {
    let payload: unknown = null;
    try {
      payload = await response.json();
    } catch {
      payload = null;
    }
    throw errorFromResponse(response.status, payload);
  }
  return response;
}

/** JSON request helper used by every endpoint function. */
export async function apiRequest<T>(path: string, options: RequestOptions = {}): Promise<T> {
  const response = await apiFetch(path, options);
  if (response.status === 204) return undefined as T;
  const text = await response.text();
  if (!text) return undefined as T;
  try {
    return JSON.parse(text) as T;
  } catch {
    throw new ApiError({
      code: "invalid_response",
      message: "The server returned a response that could not be read.",
      status: response.status,
    });
  }
}
