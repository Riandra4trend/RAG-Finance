import { screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { invalidateCorpusQueries, queryKeys, useJob, useResource, useSearch } from "@/hooks/use-api";
import { getJob, getResource, searchResources } from "@/lib/api/endpoints";
import { createTestQueryClient, renderWithProviders } from "@/test/render";
import type { JobDetail } from "@/types/api";

vi.mock("@/lib/api/endpoints", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/api/endpoints")>()),
  getJob: vi.fn(),
  getResource: vi.fn(),
  searchResources: vi.fn(),
}));

function job(status: string): JobDetail {
  return {
    id: "job-1",
    job_type: "update",
    status,
    stage: status === "running" ? "processing" : "completed",
    params: {},
    progress: {},
    error_message: null,
    cancel_requested: false,
    created_at: "2026-01-01T00:00:00Z",
    started_at: null,
    finished_at: null,
    heartbeat_at: null,
    errors: [],
  };
}

function Idle() {
  const resource = useResource("");
  const search = useSearch({ q: "   ", domain: "tax" });
  const none = useSearch(null);
  const jobQuery = useJob(null);
  return <p>{[resource, search, none, jobQuery].map((query) => query.fetchStatus).join(",")}</p>;
}

function JobStatus({ id }: { id: string }) {
  const query = useJob(id);
  return <p>{query.data?.status ?? "loading"}</p>;
}

describe("query hooks", () => {
  beforeEach(() => {
    vi.mocked(getJob).mockReset();
  });

  it("stays idle without an id or a query (no quota spent on empty searches)", () => {
    renderWithProviders(<Idle />);
    expect(screen.getByText("idle,idle,idle,idle")).toBeInTheDocument();
    expect(getResource).not.toHaveBeenCalled();
    expect(searchResources).not.toHaveBeenCalled();
    expect(getJob).not.toHaveBeenCalled();
  });

  it("polls a job until it reaches a terminal status", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    try {
      vi.mocked(getJob).mockResolvedValueOnce(job("running")).mockResolvedValue(job("completed"));
      renderWithProviders(<JobStatus id="job-1" />);
      expect(await screen.findByText("running")).toBeInTheDocument();
      await vi.advanceTimersByTimeAsync(2_000);
      await waitFor(() => expect(screen.getByText("completed")).toBeInTheDocument());
      await vi.advanceTimersByTimeAsync(10_000);
      expect(getJob).toHaveBeenCalledTimes(2);
    } finally {
      vi.useRealTimers();
    }
  });
});

describe("invalidateCorpusQueries", () => {
  it("invalidates admin, resource, facet, source and search queries only", async () => {
    const client = createTestQueryClient();
    const keys = [
      queryKeys.stats,
      queryKeys.job("job-1"),
      queryKeys.resources({ page: 1 }),
      queryKeys.resource("doc-1"),
      queryKeys.chunks("doc-1", { page: 1 }),
      queryKeys.facets("tax"),
      queryKeys.sources,
      queryKeys.search({ q: "pph 21" }),
    ];
    for (const key of keys) client.setQueryData(key, {});
    client.setQueryData(queryKeys.conversations, []);

    await invalidateCorpusQueries(client);

    for (const key of keys) expect(client.getQueryState(key)?.isInvalidated).toBe(true);
    expect(client.getQueryState(queryKeys.conversations)?.isInvalidated).toBe(false);
  });
});
