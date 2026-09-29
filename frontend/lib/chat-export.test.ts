import { describe, expect, it } from "vitest";

import { formatAnswerForCopy, formatConversationForCopy, formatSourceLine } from "@/lib/chat-export";
import type { AssistantItem, ThreadItem } from "@/lib/chat-thread";
import type { Citation } from "@/types/api";

function citation(number: number, overrides: Partial<Citation> = {}): Citation {
  return {
    number,
    chunk_id: `chunk-${number}`,
    document_id: `doc-${number}`,
    title: `Peraturan ${number}`,
    document_number: `UU ${number} Tahun 2008`,
    document_type: "UU",
    regulation_key: null,
    issuer: null,
    source: "djp",
    source_name: "DJP",
    source_type: "official_regulator",
    status: "active",
    status_label: "Berlaku",
    status_basis: null,
    is_historical: false,
    effective_date: null,
    enactment_date: null,
    location: null,
    parent_context: null,
    hierarchy: null,
    article: null,
    paragraph: null,
    chunk_type: null,
    page_start: null,
    page_end: null,
    url: null,
    document_url: null,
    file_url: null,
    open_url: null,
    excerpt: "",
    text: "",
    relations: [],
    score: 0.5,
    cited: false,
    ...overrides,
  };
}

function answer(overrides: Partial<AssistantItem> = {}): AssistantItem {
  return {
    kind: "assistant",
    key: "a1",
    messageId: "a1",
    content: "",
    citations: [],
    nearMisses: [],
    isSufficient: true,
    answerMode: "grounded",
    warnings: [],
    unverifiedReferences: [],
    status: "complete",
    error: null,
    domain: "tax",
    model: "gemini-3.7-flash",
    feedbackRating: null,
    feedbackComment: null,
    live: null,
    isLast: false,
    ...overrides,
  };
}

const domainLabel = (key: string | null) => (key === "tax" ? "Tax / Perpajakan" : key);

describe("formatSourceLine", () => {
  it("lists document, location, page, status and the official link", () => {
    const line = formatSourceLine(
      citation(1, {
        document_number: "UU 36 Tahun 2008",
        location: "Pasal 17 ayat (1)",
        page_start: 12,
        page_end: 13,
        open_url: "https://peraturan.go.id/uu-36-2008.pdf#page=12",
      }),
    );
    expect(line).toBe(
      "[1] UU 36 Tahun 2008 · Pasal 17 ayat (1) · hlm. 12–13 · Berlaku\n    https://peraturan.go.id/uu-36-2008.pdf#page=12",
    );
  });

  it("skips missing parts and never invents a link", () => {
    const line = formatSourceLine(
      citation(2, { document_number: null, title: "Surat Edaran", page_start: 4, url: "javascript:alert(1)" }),
    );
    expect(line).toBe("[2] Surat Edaran · hlm. 4 · Berlaku");
  });
});

describe("formatAnswerForCopy", () => {
  it("keeps the markers and appends the cited or referenced sources in number order", () => {
    const text = formatAnswerForCopy({
      content: "Tarif mengikuti **Pasal 17 ayat (1)** [3][1].\n",
      citations: [citation(3), citation(2), citation(1), citation(4, { cited: true })],
    });
    expect(text).toBe(
      [
        "Tarif mengikuti **Pasal 17 ayat (1)** [3][1].",
        "",
        "Sumber:",
        "[1] UU 1 Tahun 2008 · Berlaku",
        "[3] UU 3 Tahun 2008 · Berlaku",
        "[4] UU 4 Tahun 2008 · Berlaku",
      ].join("\n"),
    );
  });

  it("adds no source list when nothing is cited", () => {
    const content = "> **Jawaban umum — belum diverifikasi dengan dokumen resmi yang terindeks.**\n\nPPh 21 dihitung...";
    expect(formatAnswerForCopy({ content, citations: [citation(1)] })).toBe(content);
  });
});

describe("formatConversationForCopy", () => {
  it("writes questions and answers in order, skips a streaming answer and labels partial ones", () => {
    const thread: ThreadItem[] = [
      { kind: "user", key: "u1", content: " Berapa tarif PPh 21? " },
      answer({ key: "a1", content: "Tarifnya progresif [1].", citations: [citation(1)] }),
      { kind: "user", key: "u2", content: "Bagaimana dengan PPN?" },
      answer({ key: "a2", content: "PPN terutang", status: "stopped", model: null }),
      { kind: "user", key: "u3", content: "Dan dividen?" },
      answer({ key: "a3", status: "error", error: { message: "The answer stream ended." }, model: null }),
      { kind: "user", key: "u4", content: "Terakhir?" },
      answer({ key: "a4", content: "Sedang ditulis", status: "streaming" }),
    ];
    expect(formatConversationForCopy("Pajak gaji", thread, domainLabel)).toBe(
      [
        "Pajak gaji",
        "Pertanyaan:\nBerapa tarif PPh 21?",
        "---",
        "Jawaban (Tax / Perpajakan · gemini-3.7-flash):\nTarifnya progresif [1].\n\nSumber:\n[1] UU 1 Tahun 2008 · Berlaku",
        "---",
        "Pertanyaan:\nBagaimana dengan PPN?",
        "---",
        "Jawaban (Tax / Perpajakan) [dihentikan, jawaban sebagian]:\nPPN terutang",
        "---",
        "Pertanyaan:\nDan dividen?",
        "---",
        "Jawaban (Tax / Perpajakan) [gagal]:\nThe answer stream ended.",
        "---",
        "Pertanyaan:\nTerakhir?",
      ].join("\n\n"),
    );
  });

  it("omits the title line when there is no title", () => {
    const thread: ThreadItem[] = [{ kind: "user", key: "u1", content: "Halo" }];
    expect(formatConversationForCopy(undefined, thread, domainLabel)).toBe("Pertanyaan:\nHalo");
  });
});
