import { afterEach, describe, expect, it, vi } from "vitest";

import {
  API_BASE_URL,
  ApiError,
  apiFetch,
  buildQuery,
  errorFromResponse,
  fallbackMessage,
  networkError,
  serverErrorReference,
} from "@/lib/api/client";
import { CLIENT_ERROR_CODE } from "@/lib/api/http";
import { API_ERROR_MESSAGE } from "@/lib/messages/api-error";

afterEach(() => {
  vi.unstubAllGlobals();
});

describe("errorFromResponse", () => {
  it("keeps the envelope's details, stage and suggested action", () => {
    const error = errorFromResponse(409, {
      error: {
        code: "conflict",
        message: "Another ingestion job is already running.",
        stage: "ingestion",
        suggested_action: "Wait for it to finish or cancel it first.",
        details: { job_id: "abc", job_type: "update" },
        request_id: "req-1",
      },
    });
    expect(error).toBeInstanceOf(ApiError);
    expect(error.status).toBe(409);
    expect(error.code).toBe("conflict");
    expect(error.message).toBe("Another ingestion job is already running.");
    expect(error.stage).toBe("ingestion");
    expect(error.suggestedAction).toBe("Wait for it to finish or cancel it first.");
    expect(error.requestId).toBe("req-1");
    expect(error.details).toEqual({ job_id: "abc", job_type: "update" });
  });

  it("defaults details to null when the envelope has none", () => {
    const error = errorFromResponse(404, { error: { code: "not_found", message: "Resource not found." } });
    expect(error.details).toBeNull();
    expect(error.stage).toBeNull();
  });

  it("falls back to a human message for a non-envelope body", () => {
    const error = errorFromResponse(502, "<html>Bad gateway</html>");
    expect(error.code).toBe("http_502");
    expect(error.message).toBe(fallbackMessage(502));
    expect(error.suggestedAction).toBe(API_ERROR_MESSAGE.SERVICE_UNAVAILABLE_ACTION);
    expect(error.details).toBeNull();
  });

  it("takes the reference from the X-Request-ID header when the body has none", () => {
    expect(errorFromResponse(500, "Internal Server Error", "req-header").requestId).toBe("req-header");
    const enveloped = errorFromResponse(500, { error: { code: "internal_error", message: "Failed.", request_id: "req-body" } }, "req-header");
    expect(enveloped.requestId).toBe("req-body");
  });
});

describe("networkError", () => {
  it("says the browser is offline when it is", () => {
    vi.stubGlobal("navigator", { onLine: false });
    const error = networkError();
    expect(error.code).toBe(CLIENT_ERROR_CODE.OFFLINE);
    expect(error.message).toBe(API_ERROR_MESSAGE.OFFLINE);
    expect(error.suggestedAction).toBe(API_ERROR_MESSAGE.OFFLINE_ACTION);
  });

  it("says the server cannot be reached without naming the API address", () => {
    vi.stubGlobal("navigator", { onLine: true });
    const error = networkError();
    expect(error.code).toBe(CLIENT_ERROR_CODE.UNREACHABLE);
    expect(error.message).toBe(API_ERROR_MESSAGE.UNREACHABLE);
    expect(`${error.message} ${error.suggestedAction}`).not.toContain(API_BASE_URL);
  });

  it("is what apiFetch throws when the request gets no response", async () => {
    vi.stubGlobal("navigator", { onLine: true });
    vi.stubGlobal("fetch", vi.fn().mockRejectedValue(new TypeError("Failed to fetch")));
    await expect(apiFetch("/config")).rejects.toMatchObject({ code: CLIENT_ERROR_CODE.UNREACHABLE, status: 0 });
  });
});

describe("serverErrorReference", () => {
  it("returns the request id of server errors only", () => {
    const serverError = new ApiError({ code: "internal_error", message: "Failed.", status: 500, requestId: "req-1" });
    const clientError = new ApiError({ code: "not_found", message: "Missing.", status: 404, requestId: "req-2" });
    expect(serverErrorReference(serverError)).toBe("req-1");
    expect(serverErrorReference(clientError)).toBeNull();
  });
});

describe("buildQuery", () => {
  it("repeats array keys and drops empty values", () => {
    expect(buildQuery({ source: ["bi_jdih", "sikepo"], q: "", page: 2 })).toBe("?source=bi_jdih&source=sikepo&page=2");
  });

  it("returns an empty string without parameters", () => {
    expect(buildQuery()).toBe("");
    expect(buildQuery({ q: undefined, domain: null })).toBe("");
  });
});
