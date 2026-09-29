import { describe, expect, it } from "vitest";

import { ApiError, buildQuery, errorFromResponse, fallbackMessage } from "@/lib/api/client";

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
    expect(error.details).toBeNull();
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
