import { screen, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { CandidatesTable, featureColumns } from "@/components/observability/candidates-table";
import { NOT_SET } from "@/lib/format";
import { renderWithProviders } from "@/test/render";
import type { TraceCandidate } from "@/types/api";

// Ranked candidates as a tax retrieval log stores them (rag/service.py `candidates` = trace.ranked).
const RANKED: TraceCandidate[] = [
  {
    chunk_id: "aea6b881-b676-49e6-ac4f-cc0950a9028e",
    document_id: "30129a12-97d8-45b1-a352-42f008cccdce",
    document: "9 TAHUN 2017",
    location: "Pasal 1–2",
    source: "djp_peraturan",
    status: "active",
    vector_similarity: 0.6206,
    keyword_score: 0.8611,
    vector_rank: 1,
    keyword_rank: 3,
    identifier_match: false,
    features: {
      relevance: 0.9683,
      authority: 1.0,
      status: 1.0,
      metadata: 0.0,
      recency: 1.0,
      title_match: 0.0,
      chunk_prior: -0.02,
      keyword_coverage: 0.222,
    },
    score: 1.3694,
    rerank_score: null,
    tokens: 362,
    preview: "UNDANG-UNDANG REPUBLIK INDONESIA NOMOR 9 TAHUN 2017 TENTANG PENETAPAN PERATURAN PEMERINTAH PENGGANTI",
  },
  {
    chunk_id: "06f79dce-17b3-434b-a76f-a7ca69c1c219",
    document_id: "5b0c6a4e-2f0e-4c1e-9d8a-0f4c2a1b7e11",
    document: "PMK 168 Tahun 2023",
    location: "Pasal 5",
    source: "djp_peraturan",
    status: "revoked",
    vector_similarity: null,
    keyword_score: 0.5833,
    vector_rank: null,
    keyword_rank: 13,
    identifier_match: true,
    features: {
      relevance: 0.9019,
      authority: 1.0,
      status: 0.2,
      metadata: 1.0,
      recency: 0.5,
      title_match: 0.0,
      chunk_prior: 0.0,
      rerank: 0.4,
    },
    score: 1.3519,
    rerank_score: 0.4172,
    tokens: 110,
    preview: "Pemotongan PPh Pasal 21 atas penghasilan pegawai tetap",
  },
];

function rowFor(document: string): HTMLElement {
  const row = screen.getByRole("link", { name: document }).closest("tr");
  if (!row) throw new Error(`no row for ${document}`);
  return row;
}

describe("CandidatesTable", () => {
  it("renders ranking features as formatted columns in scoring order", () => {
    renderWithProviders(<CandidatesTable variant="full" candidates={RANKED} caption="Fused and ranked" />);

    expect(screen.getByRole("columnheader", { name: "Ranking features" })).toHaveAttribute("colspan", "9");
    const headers = screen.getAllByRole("columnheader").map((cell) => cell.textContent);
    expect(headers.indexOf("Relevance")).toBeLessThan(headers.indexOf("Chunk prior"));
    expect(headers.indexOf("Chunk prior")).toBeLessThan(headers.indexOf("Keyword coverage"));
    expect(headers.indexOf("Keyword coverage")).toBeLessThan(headers.indexOf("Rerank"));

    const first = within(rowFor("9 TAHUN 2017"));
    expect(first.getByText("0.968")).toBeInTheDocument();
    expect(first.getByText("0.222")).toBeInTheDocument();
    expect(first.getByText("-0.020")).toBeInTheDocument();
    expect(first.getByText("1.369")).toBeInTheDocument();
    expect(first.getByText("0.621")).toBeInTheDocument();

    const second = within(rowFor("PMK 168 Tahun 2023"));
    expect(second.getByText("0.400")).toBeInTheDocument();
    expect(second.getByText("0.417")).toBeInTheDocument();
    expect(second.getByText("Yes")).toBeInTheDocument();
    expect(second.getAllByText(NOT_SET).length).toBeGreaterThan(0);
  });

  it("marks selected and cited chunks", () => {
    renderWithProviders(
      <CandidatesTable
        variant="full"
        candidates={RANKED}
        selectedChunkIds={new Set([RANKED[0].chunk_id, RANKED[1].chunk_id])}
        citedChunkIds={new Set([RANKED[0].chunk_id])}
        caption="Fused and ranked candidates (top 30)"
      />,
    );

    const first = within(rowFor("9 TAHUN 2017"));
    expect(first.getByText("Selected")).toBeInTheDocument();
    expect(first.getByText("Cited")).toBeInTheDocument();
    const second = within(rowFor("PMK 168 Tahun 2023"));
    expect(second.getByText("Selected")).toBeInTheDocument();
    expect(second.queryByText("Cited")).not.toBeInTheDocument();
  });

  it("links each document to its resource page", () => {
    renderWithProviders(<CandidatesTable variant="full" candidates={RANKED} caption="Fused and ranked" />);

    expect(screen.getByRole("link", { name: "9 TAHUN 2017" })).toHaveAttribute(
      "href",
      "/resources/30129a12-97d8-45b1-a352-42f008cccdce",
    );
    expect(screen.getByRole("link", { name: "PMK 168 Tahun 2023" })).toHaveAttribute(
      "href",
      "/resources/5b0c6a4e-2f0e-4c1e-9d8a-0f4c2a1b7e11",
    );
  });

  it("shows only the search scores in the brief variant", () => {
    renderWithProviders(<CandidatesTable variant="brief" candidates={RANKED} caption="Vector candidates" />);

    expect(screen.getByRole("region", { name: "Vector candidates" })).toBeInTheDocument();
    expect(screen.getByRole("columnheader", { name: "Vector similarity" })).toBeInTheDocument();
    expect(screen.queryByRole("columnheader", { name: "Ranking features" })).not.toBeInTheDocument();
    expect(screen.queryByRole("columnheader", { name: "Preview" })).not.toBeInTheDocument();
  });

  it("says so when there are no candidates", () => {
    renderWithProviders(<CandidatesTable variant="brief" candidates={[]} caption="Keyword candidates" />);
    expect(screen.getByText("No candidates.")).toBeInTheDocument();
    expect(screen.queryByRole("table")).not.toBeInTheDocument();
  });
});

describe("featureColumns", () => {
  it("orders known features by scoring order and appends unknown ones alphabetically", () => {
    const rows = [
      { ...RANKED[0], features: { zeta: 1, keyword_coverage: 0.5, relevance: 0.9, alpha: 0 } },
      { ...RANKED[1], features: { topic_coverage: 0.5, off_topic: 0 } },
    ];
    expect(featureColumns(rows)).toEqual(["relevance", "off_topic", "keyword_coverage", "topic_coverage", "alpha", "zeta"]);
  });
});
