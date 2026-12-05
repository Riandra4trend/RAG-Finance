import { CHAT_MESSAGE } from "@/lib/messages/chat";
import type { AnalysisEvent, AnswerMode, Citation, Message, PipelineStage, StreamErrorEvent } from "@/types/api";

export type AssistantStatus = "streaming" | "complete" | "error" | "stopped";

export interface ThreadError {
  message: string;
  stage?: string | null;
  suggestedAction?: string | null;
  requestId?: string | null;
}

export interface UserItem {
  kind: "user";
  key: string;
  content: string;
}

export interface AssistantItem {
  kind: "assistant";
  key: string;
  messageId: string | null;
  content: string;
  citations: Citation[];
  nearMisses: Citation[];
  isSufficient: boolean | null;
  /** From the API; null on messages saved before answer modes existed (see `resolveAnswerMode`). */
  answerMode: AnswerMode | null;
  warnings: string[];
  unverifiedReferences: string[];
  status: AssistantStatus;
  error: ThreadError | null;
  domain: string | null;
  model: string | null;
  feedbackRating: number | null;
  feedbackComment: string | null;
  live: { stage: PipelineStage | null; stageMessage: string | null; analysis: AnalysisEvent | null } | null;
  isLast: boolean;
}

export type ThreadItem = UserItem | AssistantItem;

/** Minimal view of the provider's live turn needed to merge it into the thread. */
export interface LiveTurnView {
  key: string;
  question: string;
  regenerate: boolean;
  domain: string;
  userMessageId: string | null;
  assistantMessageId: string | null;
  stage: PipelineStage | null;
  stageMessage: string | null;
  analysis: AnalysisEvent | null;
  sources: Citation[];
  nearMisses: Citation[];
  isSufficient: boolean | null;
  answerMode: AnswerMode | null;
  answer: string;
  done: { warnings: string[]; unverified_references: string[]; model: string | null } | null;
  error: Pick<StreamErrorEvent, "message" | "stage" | "suggested_action" | "request_id"> | null;
  status: "streaming" | "done" | "error" | "stopped";
}

function asArray<T>(value: unknown): T[] {
  return Array.isArray(value) ? (value as T[]) : [];
}

const ANSWER_MODES: readonly AnswerMode[] = ["grounded", "hybrid", "general", "no_answer"];

function asAnswerMode(value: unknown): AnswerMode | null {
  return ANSWER_MODES.includes(value as AnswerMode) ? (value as AnswerMode) : null;
}

/** How to present an answer. Messages saved before `answer_mode` existed fall back to `is_sufficient`. */
export function resolveAnswerMode(item: Pick<AssistantItem, "answerMode" | "isSufficient">): AnswerMode | null {
  if (item.answerMode) return item.answerMode;
  if (item.isSufficient === false) return "no_answer";
  return item.isSufficient === true ? "grounded" : null;
}

function fromMessage(message: Message): ThreadItem {
  if (message.role !== "assistant") return { kind: "user", key: message.id, content: message.content };
  const meta = message.meta ?? {};
  const status: AssistantStatus =
    message.status === "error" ? "error" : message.status === "stopped" ? "stopped" : "complete";
  return {
    kind: "assistant",
    key: message.id,
    messageId: message.id,
    content: message.content,
    citations: asArray<Citation>(message.citations),
    nearMisses: asArray<Citation>(meta.near_misses),
    isSufficient: typeof meta.is_sufficient === "boolean" ? meta.is_sufficient : null,
    answerMode: asAnswerMode(meta.answer_mode),
    warnings: asArray<string>(meta.warnings),
    unverifiedReferences: asArray<string>(meta.unverified_references),
    status,
    error:
      status === "error"
        ? { message: typeof meta.error === "string" && meta.error ? meta.error : CHAT_MESSAGE.ANSWER_FAILED }
        : null,
    domain: typeof meta.domain === "string" ? meta.domain : null,
    model: message.model,
    feedbackRating: message.feedback_rating,
    feedbackComment: message.feedback_comment,
    live: null,
    isLast: false,
  };
}

/**
 * Merge persisted messages with the live streamed turn. Server copies of the live turn's
 * messages are dropped (the live copy carries richer state), and for a regenerate the
 * answer being replaced is hidden.
 */
export function buildThread(messages: Message[], turn: LiveTurnView | null): ThreadItem[] {
  let persisted = messages;
  if (turn) {
    // A regenerate turn reuses the saved question (the server sends its id), so it stays in the thread.
    const liveIds = new Set(
      [turn.regenerate ? null : turn.userMessageId, turn.assistantMessageId].filter(Boolean),
    );
    persisted = persisted.filter((message) => !liveIds.has(message.id));
    if (turn.regenerate) {
      let lastUser = -1;
      persisted.forEach((message, index) => {
        if (message.role === "user") lastUser = index;
      });
      persisted = persisted.filter((message, index) => index <= lastUser || message.role !== "assistant");
    }
  }

  const items = persisted.map(fromMessage);

  if (turn) {
    if (!turn.regenerate) items.push({ kind: "user", key: `${turn.key}-question`, content: turn.question });
    const status: AssistantStatus = turn.status === "done" ? "complete" : turn.status;
    items.push({
      kind: "assistant",
      key: turn.key,
      messageId: turn.status === "done" ? turn.assistantMessageId : null,
      content: turn.answer,
      citations: turn.sources,
      nearMisses: turn.nearMisses,
      isSufficient: turn.isSufficient,
      answerMode: turn.answerMode,
      warnings: turn.done?.warnings ?? [],
      unverifiedReferences: turn.done?.unverified_references ?? [],
      status,
      error: turn.error
        ? {
            message: turn.error.message,
            stage: turn.error.stage,
            suggestedAction: turn.error.suggested_action,
            requestId: turn.error.request_id,
          }
        : null,
      domain: turn.domain,
      model: turn.done?.model ?? null,
      feedbackRating: null,
      feedbackComment: null,
      live: { stage: turn.stage, stageMessage: turn.stageMessage, analysis: turn.analysis },
      isLast: false,
    });
  }

  for (let index = items.length - 1; index >= 0; index -= 1) {
    const item = items[index];
    if (item.kind === "assistant") {
      items[index] = { ...item, isLast: true };
      break;
    }
  }
  return items;
}
