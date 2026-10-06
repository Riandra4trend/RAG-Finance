import { describe, expect, it } from "vitest";

import { buildThread, resolveAnswerMode, type AssistantItem, type LiveTurnView } from "@/lib/chat-thread";
import type { Message } from "@/types/api";

function assistantMessage(meta: Message["meta"]): Message {
  return {
    id: "m1",
    role: "assistant",
    content: "> **Jawaban umum — belum diverifikasi dengan dokumen resmi yang terindeks.**",
    citations: [],
    meta,
    status: "complete",
    model: "gemini-3.7-flash",
    feedback_rating: null,
    feedback_comment: null,
    created_at: "2026-09-27T15:00:00Z",
  };
}

function onlyAssistant(messages: Message[], turn: LiveTurnView | null = null): AssistantItem {
  const item = buildThread(messages, turn).find((entry) => entry.kind === "assistant");
  if (!item || item.kind !== "assistant") throw new Error("no assistant item");
  return item;
}

describe("answer mode", () => {
  it("reads answer_mode from persisted message meta", () => {
    const item = onlyAssistant([assistantMessage({ is_sufficient: false, answer_mode: "general" })]);
    expect(item.answerMode).toBe("general");
    expect(resolveAnswerMode(item)).toBe("general");
  });

  it("falls back to is_sufficient for messages saved before answer_mode existed", () => {
    expect(resolveAnswerMode(onlyAssistant([assistantMessage({ is_sufficient: false })]))).toBe("no_answer");
    expect(resolveAnswerMode(onlyAssistant([assistantMessage({ is_sufficient: true })]))).toBe("grounded");
    expect(resolveAnswerMode(onlyAssistant([assistantMessage({})]))).toBeNull();
  });

  it("keeps a persisted hybrid answer hybrid after a reload", () => {
    const item = onlyAssistant([assistantMessage({ is_sufficient: true, answer_mode: "hybrid" })]);
    expect(item.answerMode).toBe("hybrid");
    expect(resolveAnswerMode(item)).toBe("hybrid");
  });

  it("ignores unknown answer_mode values", () => {
    const item = onlyAssistant([assistantMessage({ is_sufficient: true, answer_mode: "bogus" as never })]);
    expect(item.answerMode).toBeNull();
    expect(resolveAnswerMode(item)).toBe("grounded");
  });

  it("carries the live turn's answer mode", () => {
    const turn: LiveTurnView = {
      key: "turn-1",
      question: "Gaji saya 200 juta per bulan, berapa PPh 21?",
      regenerate: false,
      domain: "tax",
      userMessageId: null,
      assistantMessageId: null,
      stage: "generating",
      stageMessage: "Menyusun jawaban umum",
      analysis: null,
      sources: [],
      nearMisses: [],
      isSufficient: false,
      answerMode: "general",
      answer: "",
      done: null,
      error: null,
      status: "streaming",
    };
    expect(resolveAnswerMode(onlyAssistant([], turn))).toBe("general");
  });
});

describe("regenerate", () => {
  function message(id: string, role: Message["role"], content: string): Message {
    return { ...assistantMessage({}), id, role, content };
  }

  function regenerateTurn(overrides: Partial<LiveTurnView> = {}): LiveTurnView {
    return {
      key: "turn-2",
      question: "",
      regenerate: true,
      domain: "tax",
      userMessageId: "u2",
      assistantMessageId: "a2-new",
      stage: "generating",
      stageMessage: null,
      analysis: null,
      sources: [],
      nearMisses: [],
      isSufficient: null,
      answerMode: null,
      answer: "Jawaban baru",
      done: null,
      error: null,
      status: "streaming",
      ...overrides,
    };
  }

  const saved = [message("u1", "user", "Q1"), message("a1", "assistant", "A1"), message("u2", "user", "Q2")];

  it("keeps the regenerated question and the earlier answers", () => {
    const thread = buildThread([...saved, message("a2", "assistant", "A2")], regenerateTurn());
    expect(thread.map((item) => item.content)).toEqual(["Q1", "A1", "Q2", "Jawaban baru"]);
  });

  it("keeps them before the server names the question", () => {
    const thread = buildThread(saved, regenerateTurn({ userMessageId: null, assistantMessageId: null }));
    expect(thread.map((item) => item.content)).toEqual(["Q1", "A1", "Q2", "Jawaban baru"]);
  });

  it("replaces the server copy of a new question with the live one", () => {
    const turn = regenerateTurn({ regenerate: false, question: "Q2" });
    expect(buildThread(saved, turn).map((item) => item.content)).toEqual(["Q1", "A1", "Q2", "Jawaban baru"]);
  });
});
