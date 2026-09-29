import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { AdminDashboard } from "@/components/admin/admin-dashboard";
import { makeConfig, makeJob, makeStats } from "@/components/admin/test-fixtures";
import { queryKeys } from "@/hooks/use-api";
import {
  getAdminStats,
  getConfig,
  getJob,
  listIngestionErrors,
  listJobs,
  listResources,
  uploadDocument,
} from "@/lib/api/endpoints";
import { renderWithProviders } from "@/test/render";
import type { Job } from "@/types/api";

vi.mock("@/lib/api/endpoints", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/api/endpoints")>()),
  getAdminStats: vi.fn(),
  getConfig: vi.fn(),
  getJob: vi.fn(),
  listIngestionErrors: vi.fn(),
  listJobs: vi.fn(),
  listResources: vi.fn(),
  uploadDocument: vi.fn(),
}));

/** The dashboard loads in steps (stats, then the followed job) and renders a large tree. */
const LOAD = { timeout: 5_000 };

function detail(job: Job) {
  return { ...job, errors: [] };
}

describe("AdminDashboard", () => {
  beforeEach(() => {
    vi.mocked(getConfig).mockResolvedValue(makeConfig());
    vi.mocked(listJobs).mockResolvedValue([makeJob()]);
    vi.mocked(getJob).mockImplementation(async (id) => detail(makeJob({ id })));
    vi.mocked(listIngestionErrors).mockResolvedValue([]);
    vi.mocked(listResources).mockResolvedValue({ items: [], total: 0, page: 1, page_size: 10 });
    vi.mocked(uploadDocument).mockReset();
  });

  it("follows the running job and disables upload and ingestion actions", async () => {
    const running = makeJob({ id: "job-live", job_type: "retry_failed", status: "running", stage: "processing" });
    vi.mocked(getAdminStats).mockResolvedValue(makeStats({ active_job: running, recent_jobs: [running] }));
    vi.mocked(getJob).mockResolvedValue(detail(running));
    renderWithProviders(<AdminDashboard />);

    expect(await screen.findByRole("heading", { name: "Retry failed job" }, LOAD)).toBeInTheDocument();
    expect(getJob).toHaveBeenCalledWith("job-live", expect.anything());
    expect(screen.getByRole("button", { name: "Upload document" })).toBeDisabled();
    expect(screen.getByRole("button", { name: "Update Vector DB" })).toBeDisabled();
  });

  it("uploads a document and then shows the upload job", async () => {
    // A user can bypass `accept` ("All files" in the picker, or drag and drop).
    const user = userEvent.setup({ applyAccept: false });
    vi.mocked(getAdminStats).mockResolvedValue(makeStats());
    vi.mocked(uploadDocument).mockResolvedValue({
      document_id: "doc-new",
      job_id: "job-upload",
      duplicate: false,
      message: "Upload accepted; processing started.",
    });
    renderWithProviders(<AdminDashboard />);

    await user.click(await screen.findByRole("button", { name: "Upload document" }, LOAD));
    const dialog = await screen.findByRole("dialog", { name: "Upload document" });
    const fileInput = within(dialog).getByLabelText(/Drop a document here/);

    await user.upload(fileInput, new File(["MZ"], "setup.exe"));
    expect(within(dialog).getByText(/"\.exe" are not accepted/)).toBeInTheDocument();

    await user.upload(fileInput, new File(["%PDF-1.7"], "pmk-168.pdf", { type: "application/pdf" }));
    await user.selectOptions(within(dialog).getByLabelText("Domain"), "tax");
    await user.type(within(dialog).getByLabelText("Document number"), "PMK 168 Tahun 2023");
    await user.click(within(dialog).getByRole("button", { name: "Upload" }));

    await waitFor(() => expect(uploadDocument).toHaveBeenCalledTimes(1));
    const form = vi.mocked(uploadDocument).mock.calls[0][0];
    expect(form.get("domain")).toBe("tax");
    expect(form.get("document_number")).toBe("PMK 168 Tahun 2023");
    expect(form.has("effective_date")).toBe(false);
    expect(form.get("is_official_copy")).toBe("false");

    await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
    await waitFor(() => expect(getJob).toHaveBeenCalledWith("job-upload", expect.anything()));
  });

  it("does not submit an upload without a domain", async () => {
    const user = userEvent.setup();
    vi.mocked(getAdminStats).mockResolvedValue(makeStats());
    renderWithProviders(<AdminDashboard />);

    await user.click(await screen.findByRole("button", { name: "Upload document" }, LOAD));
    const dialog = await screen.findByRole("dialog", { name: "Upload document" });
    await user.upload(within(dialog).getByLabelText(/Drop a document here/), new File(["text"], "notes.txt"));
    await user.click(within(dialog).getByRole("button", { name: "Upload" }));

    expect(within(dialog).getByText("Select the knowledge domain.")).toBeInTheDocument();
    expect(uploadDocument).not.toHaveBeenCalled();
  });

  it("refreshes the corpus data when a job ends while another job is on screen", async () => {
    const user = userEvent.setup();
    const running = makeJob({ id: "job-live", job_type: "retry_failed", status: "running", stage: "processing" });
    const old = makeJob({ id: "job-old" });
    vi.mocked(getAdminStats).mockResolvedValue(makeStats({ active_job: running, recent_jobs: [running, old] }));
    vi.mocked(listJobs).mockResolvedValue([running, old]);
    vi.mocked(getJob).mockImplementation(async (id) => detail(id === running.id ? running : old));
    const { client } = renderWithProviders(<AdminDashboard />);

    await user.click(await screen.findByRole("button", { name: /^View\s*Update job/ }, LOAD));
    expect(await screen.findByRole("heading", { name: "Update job" }, LOAD)).toBeInTheDocument();
    await waitFor(() => expect(listIngestionErrors).toHaveBeenCalled());
    const errorLoads = vi.mocked(listIngestionErrors).mock.calls.length;

    const finished = makeJob({ ...running, status: "completed", stage: "completed" });
    vi.mocked(getAdminStats).mockResolvedValue(makeStats({ active_job: null, recent_jobs: [finished, old] }));
    vi.mocked(listJobs).mockResolvedValue([finished, old]);
    await client.invalidateQueries({ queryKey: queryKeys.stats });

    // "Recent ingestion errors" (and the other corpus queries) reload although job-live is not on screen.
    await waitFor(() => expect(vi.mocked(listIngestionErrors).mock.calls.length).toBeGreaterThan(errorLoads));
  });
});
