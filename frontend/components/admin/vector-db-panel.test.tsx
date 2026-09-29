import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { makeJob, makeStats } from "@/components/admin/test-fixtures";
import { VectorDbPanel } from "@/components/admin/vector-db-panel";
import { ApiError } from "@/lib/api/client";
import { initializeIngestion, retryFailed, updateIngestion } from "@/lib/api/endpoints";
import { renderWithProviders } from "@/test/render";

vi.mock("@/lib/api/endpoints", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/api/endpoints")>()),
  initializeIngestion: vi.fn(),
  updateIngestion: vi.fn(),
  retryFailed: vi.fn(),
  reindex: vi.fn(),
}));

describe("VectorDbPanel", () => {
  beforeEach(() => {
    vi.mocked(initializeIngestion).mockReset();
    vi.mocked(updateIngestion).mockReset();
    vi.mocked(retryFailed).mockReset();
  });

  it("initializes an empty index with the advanced options after confirmation", async () => {
    const user = userEvent.setup();
    const onJobStarted = vi.fn();
    vi.mocked(initializeIngestion).mockResolvedValue(makeJob({ id: "job-9", job_type: "initialize", status: "pending" }));
    const stats = makeStats({
      vector_index: { ...makeStats().vector_index, initialized: false, embedded_chunks: 0, reindex_required: false },
    });
    renderWithProviders(<VectorDbPanel stats={stats} jobRunning={false} onJobStarted={onJobStarted} />);

    expect(screen.queryByRole("button", { name: "Update Vector DB" })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Re-index/ })).not.toBeInTheDocument();
    // Only enabled, crawlable sources are offered; upload buckets and disabled sources are not.
    expect(screen.queryByRole("checkbox", { name: "SIKePO" })).not.toBeInTheDocument();
    expect(screen.queryByRole("checkbox", { name: "Uploaded tax documents" })).not.toBeInTheDocument();
    expect(screen.getByRole("checkbox", { name: "Full scan" })).toBeDisabled();

    await user.click(screen.getByRole("checkbox", { name: "JDIH Bank Indonesia" }));
    await user.type(screen.getByLabelText("Max documents per source"), "5");
    await user.click(screen.getByRole("button", { name: "Initialize Vector DB" }));

    const dialog = await screen.findByRole("dialog", { name: "Initialize the vector database?" });
    expect(within(dialog).getByText("Peraturan DJP")).toBeInTheDocument();
    expect(initializeIngestion).not.toHaveBeenCalled();
    await user.click(within(dialog).getByRole("button", { name: "Initialize" }));

    await waitFor(() =>
      expect(initializeIngestion).toHaveBeenCalledWith({ sources: ["djp_peraturan"], max_documents_per_source: 5 }),
    );
    expect(onJobStarted).toHaveBeenCalledWith("job-9");
  });

  it("sends an empty body for a default update and blocks invalid limits", async () => {
    const user = userEvent.setup();
    vi.mocked(updateIngestion).mockResolvedValue(makeJob({ id: "job-2", status: "pending" }));
    renderWithProviders(<VectorDbPanel stats={makeStats()} jobRunning={false} onJobStarted={vi.fn()} />);

    const limit = screen.getByLabelText("Max documents per source");
    await user.type(limit, "0");
    expect(screen.getByRole("button", { name: "Update Vector DB" })).toBeDisabled();
    await user.clear(limit);

    await user.click(screen.getByRole("button", { name: "Update Vector DB" }));
    await user.click(within(await screen.findByRole("dialog")).getByRole("button", { name: "Update" }));
    await waitFor(() => expect(updateIngestion).toHaveBeenCalledWith({}));
  });

  it("disables every action while a job is running", () => {
    renderWithProviders(<VectorDbPanel stats={makeStats()} jobRunning onJobStarted={vi.fn()} />);
    expect(screen.getByRole("button", { name: "Update Vector DB" })).toBeDisabled();
    expect(screen.getByRole("button", { name: "Retry failed (62)" })).toBeDisabled();
    expect(screen.getByRole("button", { name: "Re-index (100 chunks)" })).toBeDisabled();
    expect(screen.getByText(/An ingestion job is running/)).toBeInTheDocument();
  });

  it("follows the running job when the API answers 409", async () => {
    const user = userEvent.setup();
    const onJobStarted = vi.fn();
    vi.mocked(retryFailed).mockRejectedValue(
      new ApiError({
        code: "conflict",
        message: "Another ingestion job is already running.",
        status: 409,
        details: { job_id: "job-running", job_type: "update" },
      }),
    );
    renderWithProviders(<VectorDbPanel stats={makeStats()} jobRunning={false} onJobStarted={onJobStarted} />);

    await user.click(screen.getByRole("button", { name: "Retry failed (62)" }));
    await user.click(within(await screen.findByRole("dialog")).getByRole("button", { name: "Retry failed" }));
    await waitFor(() => expect(onJobStarted).toHaveBeenCalledWith("job-running"));
  });
});
