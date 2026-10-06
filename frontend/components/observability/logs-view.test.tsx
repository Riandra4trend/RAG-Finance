import { screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { LogsView } from "@/components/observability/logs-view";
import { getConfig, listLogs } from "@/lib/api/endpoints";
import { navigation, setMockLocation } from "@/test/navigation";
import { renderWithProviders } from "@/test/render";
import type { AppConfig, LogSummary } from "@/types/api";

vi.mock("@/lib/api/endpoints", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/api/endpoints")>()),
  getConfig: vi.fn(),
  listLogs: vi.fn(),
}));

const LOG: LogSummary = {
  id: "0b8f2a6e-4d1c-4e8b-9a37-5c2d1e0f9a11",
  created_at: "2026-09-27T08:00:00Z",
  domain: "tax",
  query: "Berapa tarif PPh 21 karyawan tetap?",
  status: "general",
  is_sufficient: false,
  citation_count: 0,
  latency_ms: 4200,
  model: "gemini-2.5-flash",
  estimated_cost: 0.0012,
  warnings: ["Periksa UU 7 Tahun 2021."],
};

describe("LogsView", () => {
  beforeEach(() => {
    setMockLocation("/admin/logs", "status=general");
    vi.mocked(getConfig).mockResolvedValue({
      domains: [
        { key: "finance", label: "Finance / Keuangan", short_label: "Keuangan", description: "", suggested_questions: [] },
        { key: "tax", label: "Tax / Perpajakan", short_label: "Perpajakan", description: "", suggested_questions: [] },
      ],
    } as unknown as AppConfig);
    vi.mocked(listLogs).mockResolvedValue({ items: [LOG], total: 1, page: 1, page_size: 25 });
  });

  it("filters by the status in the URL and shows general answers", async () => {
    renderWithProviders(<LogsView />);

    const link = await screen.findByRole("link", { name: LOG.query });
    expect(link).toHaveAttribute("href", `/admin/logs/${LOG.id}`);
    expect(vi.mocked(listLogs).mock.calls[0][0]).toEqual({ page: 1, page_size: 25, status: "general" });

    const row = within(link.closest("tr") as HTMLElement);
    expect(row.getByText("General answer")).toBeInTheDocument();
    expect(row.getByText("Perpajakan")).toBeInTheDocument();
    expect(row.getByText("No")).toBeInTheDocument();
    expect(row.getByText("4.2 s")).toBeInTheDocument();
    expect(screen.getByRole("option", { name: "General answer" })).toBeInTheDocument();
    expect(screen.getByRole("option", { name: "Hybrid answer" })).toBeInTheDocument();
  });

  it("keeps filter changes in the URL and resets the page", async () => {
    const user = userEvent.setup();
    setMockLocation("/admin/logs", "status=general&page=3");
    renderWithProviders(<LogsView />);

    await screen.findByRole("option", { name: "Tax / Perpajakan" });
    await user.selectOptions(screen.getByLabelText("Domain"), "tax");
    expect(navigation.router.replace).toHaveBeenLastCalledWith("/admin/logs?status=general&domain=tax", { scroll: false });

    await user.type(screen.getByLabelText("Search questions (press Enter)"), " pph 21 {Enter}");
    expect(navigation.router.replace).toHaveBeenLastCalledWith("/admin/logs?status=general&q=pph+21", { scroll: false });
  });

  it("shows the URL's search term when it changes without a remount", async () => {
    setMockLocation("/admin/logs", "q=pph");
    const { rerender } = renderWithProviders(<LogsView />);
    const input = screen.getByLabelText("Search questions (press Enter)");
    expect(input).toHaveValue("pph");

    setMockLocation("/admin/logs"); // e.g. the sidebar's "Retrieval logs" link
    rerender(<LogsView />);
    expect(input).toHaveValue("");
  });
});
