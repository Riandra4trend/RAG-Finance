import { screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import ResourcesPage from "@/app/(workspace)/resources/page";
import { getFacets, listResources } from "@/lib/api/endpoints";
import { navigation, setMockLocation } from "@/test/navigation";
import { renderWithProviders } from "@/test/render";
import type { ResourceFacets, ResourceSummary } from "@/types/api";

vi.mock("@/lib/api/endpoints", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/api/endpoints")>()),
  getFacets: vi.fn(),
  listResources: vi.fn(),
}));

const FACETS: ResourceFacets = {
  sources: [{ value: "djp", label: "Direktorat Jenderal Pajak", count: 80 }],
  domains: [{ value: "tax", label: "Tax / Perpajakan", count: 80 }],
  document_types: [],
  statuses: [],
  crawl_statuses: [{ value: "failed", label: "Failed", count: 62 }],
  years: [],
};

const ITEM: ResourceSummary = {
  id: "doc-1",
  source: "djp",
  source_name: "Direktorat Jenderal Pajak",
  source_type: "official_regulator",
  domain: "tax",
  title: "Pajak Penghasilan Pasal 21",
  subject: null,
  document_number: "PMK 168 Tahun 2023",
  document_type: "PMK",
  regulation_type: null,
  regulation_key: null,
  issuer: null,
  year: 2023,
  publication_date: null,
  enactment_date: "2023-12-27",
  promulgation_date: null,
  effective_date: null,
  status: "active",
  status_label: "Berlaku",
  status_basis: null,
  url: null,
  document_url: null,
  language: "id",
  crawl_status: "failed",
  processing_error: "Embedding quota exhausted.",
  chunk_count: 0,
  version_count: 1,
  tags: {},
  last_crawled_at: null,
  last_processed_at: null,
  updated_at: "2026-09-01T00:00:00Z",
};

describe("/resources", () => {
  beforeEach(() => {
    vi.mocked(getFacets).mockResolvedValue(FACETS);
    vi.mocked(listResources).mockResolvedValue({ items: [ITEM], total: 1, page: 1, page_size: 25 });
  });

  it("loads the filters from the URL and links each row to its detail page", async () => {
    setMockLocation("/resources", "domain=tax&crawl_status=failed&q=pph");
    renderWithProviders(<ResourcesPage />);

    const table = await screen.findByRole("region", { name: "Resources table" });
    expect(within(table).getByRole("link", { name: "Pajak Penghasilan Pasal 21" })).toHaveAttribute("href", "/resources/doc-1");
    expect(listResources).toHaveBeenCalledWith(
      expect.objectContaining({ q: "pph", domain: "tax", crawl_status: ["failed"], page: 1 }),
      expect.anything(),
    );
    expect(screen.getByRole("searchbox")).toHaveValue("pph");
  });

  it("writes a new filter to the URL and resets the page", async () => {
    setMockLocation("/resources", "page=3");
    renderWithProviders(<ResourcesPage />);

    const status = await screen.findByRole("combobox", { name: "Processing status" });
    await screen.findByRole("option", { name: "Failed (62)" });
    await userEvent.selectOptions(status, "failed");
    expect(navigation.router.replace).toHaveBeenCalledWith("/resources?crawl_status=failed", { scroll: false });
  });

  it("shows the URL's search term when it changes without a remount", () => {
    setMockLocation("/resources", "q=pph");
    const { rerender } = renderWithProviders(<ResourcesPage />);
    expect(screen.getByRole("searchbox")).toHaveValue("pph");

    setMockLocation("/resources"); // e.g. the sidebar's "Resources" link
    rerender(<ResourcesPage />);
    expect(screen.getByRole("searchbox")).toHaveValue("");
  });
});
