import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { splitMatches } from "@/components/resources/resource-chunks";
import { ResourceDetailView } from "@/components/resources/resource-detail-view";
import { tagEntries } from "@/components/resources/resource-metadata";
import { queryKeys } from "@/hooks/use-api";
import { ApiError } from "@/lib/api/client";
import { getMe, getResource, getResourceChunks } from "@/lib/api/endpoints";
import { renderWithProviders } from "@/test/render";
import type { Chunk, ChunkPage, ResourceDetail } from "@/types/api";

vi.mock("@/lib/api/endpoints", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/api/endpoints")>()),
  getMe: vi.fn(),
  getResource: vi.fn(),
  getResourceChunks: vi.fn(),
}));

function detail(overrides: Partial<ResourceDetail> = {}): ResourceDetail {
  return {
    id: "doc-1",
    source: "djp",
    source_name: "Direktorat Jenderal Pajak",
    source_type: "official_regulator",
    domain: "tax",
    title: "Pajak Penghasilan Pasal 21",
    subject: null,
    document_number: "PMK 168 Tahun 2023",
    document_type: "PMK",
    regulation_type: "PMK",
    regulation_key: "pmk-168-2023",
    issuer: "Menteri Keuangan",
    year: 2023,
    publication_date: null,
    enactment_date: "2023-12-27",
    promulgation_date: null,
    effective_date: "2024-01-01",
    status: "active",
    status_label: "Berlaku",
    status_basis: "Direktorat Jenderal Pajak: Berlaku",
    url: "https://pajak.go.id/id/peraturan/pmk-168-2023",
    document_url: "https://pajak.go.id/files/pmk-168-2023.pdf",
    language: "id",
    crawl_status: "completed",
    processing_error: null,
    chunk_count: 2,
    version_count: 1,
    tags: { jenis_pajak: ["PPh"], nested: { skip: true } },
    last_crawled_at: "2026-09-01T00:00:00Z",
    last_processed_at: "2026-09-01T00:05:00Z",
    updated_at: "2026-09-01T00:05:00Z",
    summary: "Mengatur pemotongan PPh Pasal 21 atas penghasilan pegawai.",
    key_topics: ["PPh 21", 42 as unknown as string],
    important_articles: [{ article: "Pasal 2", reason: "Subjek pajak" }, "broken" as unknown as { article: string; reason: string }],
    source_metadata: { storage_path: "uploads/secret.pdf" },
    versions: [
      {
        id: "v1",
        version_number: 1,
        file_hash: "abcdef0123456789",
        content_hash: null,
        files: [{ index: 0, url: "https://pajak.go.id/files/pmk-168-2023.pdf", path: "djp/pmk.pdf", filename: "pmk.pdf" }],
        page_count: 12,
        extraction_method: "pdf_text",
        ocr_page_count: 0,
        text_char_count: 40_000,
        processing_status: "completed",
        is_latest: true,
        embedding_model: "gemini-embedding-2",
        chunk_count: 2,
        created_at: "2026-09-01T00:00:00Z",
        processed_at: "2026-09-01T00:05:00Z",
      },
    ],
    relations: [
      {
        relation: "Mencabut",
        relation_type: "revokes",
        reference: "PMK 252 Tahun 2008",
        target_regulation_key: "pmk-252-2008",
        target_document_id: "t1",
        direction: "outgoing",
        origin: "text_extraction",
      },
      {
        relation: "Peraturan terkait",
        relation_type: "related",
        reference: "UU 7 Tahun 2021",
        target_regulation_key: "uu-7-2021",
        target_document_id: null,
        direction: "outgoing",
        origin: "source_metadata",
      },
    ],
    recent_errors: [
      {
        stage: "embed",
        error_type: "EmbeddingError",
        message: "Embedding quota exhausted.",
        suggested_action: "Retry after the quota resets.",
        created_at: "2026-08-30T10:00:00Z",
      },
    ],
    ...overrides,
  };
}

function chunk(index: number, text: string): Chunk {
  return {
    id: `chunk-${index}`,
    chunk_index: index,
    chunk_type: "article",
    heading: `BAB II › Pasal ${index + 2}`,
    text,
    token_count: 120,
    page_start: index + 1,
    page_end: index + 1,
    article: `Pasal ${index + 2}`,
    paragraph: null,
    hierarchy: null,
    file_url: null,
  };
}

function chunkPage(items: Chunk[]): ChunkPage {
  return { items, total: items.length, page: 1, page_size: 20 };
}

function user(role: string) {
  return { id: "u1", email: "analyst@example.com", name: "Analyst", role };
}

describe("ResourceDetailView", () => {
  beforeEach(() => {
    vi.mocked(getMe).mockResolvedValue(user("user"));
    vi.mocked(getResource).mockResolvedValue(detail());
    vi.mocked(getResourceChunks).mockResolvedValue(
      chunkPage([chunk(0, "Tarif pemotongan PPh Pasal 21."), chunk(1, "Pemberi kerja wajib memotong.")]),
    );
  });

  it("renders the document with relations, versions, chunks and recent errors", async () => {
    renderWithProviders(<ResourceDetailView id="doc-1" />);

    expect(await screen.findByRole("heading", { level: 1, name: "Pajak Penghasilan Pasal 21" })).toBeInTheDocument();
    expect(getResource).toHaveBeenCalledWith("doc-1", expect.anything());

    const relations = screen.getByRole("region", { name: "Relations" });
    expect(within(relations).getByRole("link", { name: "PMK 252 Tahun 2008" })).toHaveAttribute("href", "/resources/t1");
    expect(within(relations).queryByRole("link", { name: "UU 7 Tahun 2021" })).not.toBeInTheDocument();
    expect(within(relations).getByText("From text")).toBeInTheDocument();

    const errors = screen.getByRole("region", { name: "Recent processing errors" });
    expect(within(errors).getByText("Embedding quota exhausted.")).toBeInTheDocument();
    expect(within(errors).getByText(/Suggested action: Retry after the quota resets\./)).toBeInTheDocument();

    // Malformed LLM output is skipped instead of crashing the page.
    const summary = screen.getByRole("region", { name: "Summary" });
    expect(within(summary).getByText("PPh 21")).toBeInTheDocument();
    expect(within(summary).queryByText("42")).not.toBeInTheDocument();
    expect(within(summary).getByText("Pasal 2")).toBeInTheDocument();

    const versions = screen.getByRole("region", { name: "Versions" });
    expect(within(versions).getByText("abcdef012345")).toHaveAttribute("title", "abcdef0123456789");
    expect(within(versions).getByRole("link", { name: /Stored copy/ })).toHaveAttribute(
      "href",
      expect.stringContaining("/api/resources/doc-1/file?index=0"),
    );

    const chunks = screen.getByRole("region", { name: "Chunks" });
    expect(await within(chunks).findByText("Tarif pemotongan PPh Pasal 21.")).toBeInTheDocument();
    expect(within(chunks).getByText("Pemberi kerja wajib memotong.")).toBeInTheDocument();
  });

  it("keeps raw source metadata from non-admins", async () => {
    const { client } = renderWithProviders(<ResourceDetailView id="doc-1" />);
    const metadata = await screen.findByRole("region", { name: "Metadata" });
    expect(within(metadata).getByText("Menteri Keuangan")).toBeInTheDocument();
    expect(within(metadata).getByText("Jenis pajak:").closest("li")).toHaveTextContent("Jenis pajak: PPh");
    expect(within(metadata).queryByText("Nested:")).not.toBeInTheDocument();
    await waitFor(() => expect(client.getQueryState(queryKeys.me)?.status).toBe("success"));
    expect(within(metadata).queryByText(/Source metadata/)).not.toBeInTheDocument();
    expect(screen.queryByText(/uploads\/secret\.pdf/)).not.toBeInTheDocument();
  });

  it("shows raw source metadata to admins", async () => {
    vi.mocked(getMe).mockResolvedValue(user("admin"));
    renderWithProviders(<ResourceDetailView id="doc-1" />);
    expect(await screen.findByText(/Source metadata/)).toBeInTheDocument();
    expect(screen.getByText(/uploads\/secret\.pdf/)).toBeInTheDocument();
  });

  it("searches chunks from the first page and highlights the match", async () => {
    renderWithProviders(<ResourceDetailView id="doc-1" />);
    const chunks = await screen.findByRole("region", { name: "Chunks" });
    await within(chunks).findByText("Tarif pemotongan PPh Pasal 21.");

    vi.mocked(getResourceChunks).mockResolvedValue(chunkPage([chunk(0, "Tarif pemotongan PPh Pasal 21.")]));
    await userEvent.type(within(chunks).getByRole("searchbox", { name: /Search chunk text/ }), "  tarif {Enter}");

    await waitFor(() =>
      expect(getResourceChunks).toHaveBeenLastCalledWith("doc-1", { page: 1, page_size: 20, q: "tarif" }, expect.anything()),
    );
    const mark = await within(chunks).findByText("Tarif", { selector: "mark" });
    expect(mark).toBeInTheDocument();
  });

  it("shows a not-found state for an unknown document", async () => {
    vi.mocked(getResource).mockRejectedValue(new ApiError({ status: 404, code: "not_found", message: "Resource not found." }));
    renderWithProviders(<ResourceDetailView id="missing" />);
    expect(await screen.findByText("Document not found")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Browse resources" })).toHaveAttribute("href", "/resources");
    expect(getResourceChunks).not.toHaveBeenCalled();
  });

  it("offers a retry for other errors", async () => {
    vi.mocked(getResource).mockRejectedValue(new ApiError({ status: 500, code: "internal_error", message: "Database unavailable." }));
    renderWithProviders(<ResourceDetailView id="doc-1" />);
    expect(await screen.findByText("Database unavailable.")).toBeInTheDocument();

    vi.mocked(getResource).mockResolvedValue(detail());
    await userEvent.click(screen.getByRole("button", { name: "Retry" }));
    expect(await screen.findByRole("heading", { level: 1, name: "Pajak Penghasilan Pasal 21" })).toBeInTheDocument();
  });
});

describe("resource helpers", () => {
  it("keeps primitive tags and lists of primitives", () => {
    expect(tagEntries({ sektor: "Perbankan", objek: ["PPh", "PPN"], official_copy: true, nested: { a: 1 }, empty: [] })).toEqual([
      ["sektor", "Perbankan"],
      ["objek", "PPh, PPN"],
      ["official_copy", "Yes"],
    ]);
    expect(tagEntries(null)).toEqual([]);
  });

  it("splits text around case-insensitive literal matches", () => {
    expect(splitMatches("Tarif PPh dan tarif PPN", "TARIF")).toEqual(["", "Tarif", " PPh dan ", "tarif", " PPN"]);
    expect(splitMatches("Pasal 17 (1)", "(1)")).toEqual(["Pasal 17 ", "(1)", ""]);
    expect(splitMatches("teks", "  ")).toEqual(["teks"]);
  });
});
