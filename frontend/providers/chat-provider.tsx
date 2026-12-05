"use client";

import { useQueryClient } from "@tanstack/react-query";
import { usePathname, useRouter } from "next/navigation";
import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useRef,
  useState,
  type ReactNode,
} from "react";

import { queryKeys, useConfig } from "@/hooks/use-api";
import { ApiError, networkError, serverErrorReference, toApiError } from "@/lib/api/client";
import { CLIENT_ERROR_CODE, isBrowserOffline } from "@/lib/api/http";
import { redirectOnUnauthorized } from "@/lib/auth";
import { streamChat } from "@/lib/api/endpoints";
import { logFailure } from "@/lib/log/log-failure";
import { LOG_EVENT } from "@/lib/log/log-event";
import { logger } from "@/lib/log/logger";
import { CHAT_MESSAGE } from "@/lib/messages/chat";
import { resolveChatModel } from "@/lib/models";
import type {
  AnalysisEvent,
  AnswerMode,
  ChatRequest,
  Citation,
  DomainReason,
  DoneEvent,
  PipelineStage,
  StreamErrorEvent,
} from "@/types/api";

export type TurnStatus = "streaming" | "done" | "error" | "stopped";

/** The in-flight (or most recent) streamed exchange. Lives above the pages so it survives `/` → `/c/{id}`. */
export interface LiveTurn {
  key: string;
  question: string;
  regenerate: boolean;
  /** The domain the request named; null = "Otomatis" (the server picks it). */
  requestedDomain: string | null;
  /**
   * The domain searched: the conversation's (provisional, from `conversation`), then the one the
   * `domain` event names. "" until the server says.
   */
  domain: string;
  /** Why the server searched `domain` (from the `domain` event). */
  domainReason: DomainReason | null;
  conversationId: string | null;
  userMessageId: string | null;
  assistantMessageId: string | null;
  stage: PipelineStage | null;
  stageMessage: string | null;
  analysis: AnalysisEvent | null;
  sources: Citation[];
  nearMisses: Citation[];
  isSufficient: boolean | null;
  /** Set by the `answer_mode` event (general / no-answer) or by `done`. */
  answerMode: AnswerMode | null;
  answer: string;
  done: DoneEvent | null;
  error: StreamErrorEvent | null;
  status: TurnStatus;
  /** Whether the turn belongs on the "/" (new chat) screen until it gets a conversation id. */
  startedFromNewChat: boolean;
}

interface ChatContextValue {
  turn: LiveTurn | null;
  isStreaming: boolean;
  /** The domain chosen for the next question; null = "Otomatis" (the default). */
  domain: string | null;
  setDomain: (domain: string | null) => void;
  model: string | null;
  setModel: (model: string) => void;
  send: (message: string, conversationId: string | null) => void;
  regenerate: (conversationId: string) => void;
  retry: () => void;
  stop: () => void;
  /** Leave the current conversation for a fresh "/" screen (an in-flight stream keeps running). */
  startNewChat: () => void;
}

const ChatContext = createContext<ChatContextValue | null>(null);

let turnCounter = 0;

function streamEndedError(requestId: string | null): StreamErrorEvent {
  return {
    code: CLIENT_ERROR_CODE.STREAM_INTERRUPTED,
    message: CHAT_MESSAGE.STREAM_ENDED,
    suggested_action: CHAT_MESSAGE.STREAM_ENDED_ACTION,
    request_id: requestId,
  };
}

function toStreamError(error: unknown): StreamErrorEvent {
  const apiError = toApiError(error);
  return {
    code: apiError.code,
    message: apiError.message,
    stage: apiError.stage,
    suggested_action: apiError.suggestedAction,
    request_id: serverErrorReference(apiError),
  };
}

function failedStreamError(error: unknown, streamOpened: boolean, requestId: string | null): StreamErrorEvent {
  if (!streamOpened || error instanceof ApiError) return toStreamError(error);
  return isBrowserOffline() ? toStreamError(networkError()) : streamEndedError(requestId);
}

export function ChatProvider({ children }: { children: ReactNode }) {
  const queryClient = useQueryClient();
  const router = useRouter();
  const pathname = usePathname();
  const config = useConfig();

  const [turn, setTurn] = useState<LiveTurn | null>(null);
  const [domainChoice, setDomainChoice] = useState<string | null>(null);
  const [modelChoice, setModelChoice] = useState<string | null>(null);
  const controllerRef = useRef<AbortController | null>(null);
  const pathnameRef = useRef(pathname);
  const turnRef = useRef<LiveTurn | null>(null);

  useEffect(() => {
    pathnameRef.current = pathname;
  }, [pathname]);

  useEffect(() => {
    turnRef.current = turn;
  }, [turn]);

  // No choice ("Otomatis"): requests omit the domain and the server routes the question.
  const domain = domainChoice;
  // A chosen model whose key was removed (or disabled) falls back to the default model.
  const model = resolveChatModel(modelChoice, config.data);

  const update = useCallback((key: string, patch: (current: LiveTurn) => Partial<LiveTurn>) => {
    setTurn((current) => (current && current.key === key ? { ...current, ...patch(current) } : current));
  }, []);

  const run = useCallback(
    async (request: ChatRequest, question: string, startedFromNewChat: boolean) => {
      controllerRef.current?.abort();
      const controller = new AbortController();
      controllerRef.current = controller;
      turnCounter += 1;
      const key = `turn-${turnCounter}`;
      setTurn({
        key,
        question,
        regenerate: Boolean(request.regenerate),
        requestedDomain: request.domain ?? null,
        domain: request.domain ?? "",
        domainReason: null,
        conversationId: request.conversation_id ?? null,
        userMessageId: null,
        assistantMessageId: null,
        stage: null,
        stageMessage: null,
        analysis: null,
        sources: [],
        nearMisses: [],
        isSufficient: null,
        answerMode: null,
        answer: "",
        done: null,
        error: null,
        status: "streaming",
        startedFromNewChat,
      });

      let conversationId = request.conversation_id ?? null;
      let finished = false;
      let streamOpened = false;
      let streamRequestId: string | null = null;
      const rememberRequestId = (requestId: string | null): void => {
        streamOpened = true;
        streamRequestId = requestId;
      };
      try {
        for await (const event of streamChat(request, controller.signal, rememberRequestId)) {
          switch (event.event) {
            case "conversation": {
              conversationId = event.data.conversation_id;
              const { conversation_id, user_message_id, assistant_message_id, domain: eventDomain } = event.data;
              update(key, () => ({
                conversationId: conversation_id,
                userMessageId: user_message_id,
                assistantMessageId: assistant_message_id,
                domain: eventDomain,
              }));
              void queryClient.invalidateQueries({ queryKey: queryKeys.conversations });
              const current = turnRef.current;
              const stillOnNewChat = current?.key === key ? current.startedFromNewChat : startedFromNewChat;
              if (startedFromNewChat && stillOnNewChat && pathnameRef.current === "/") {
                router.replace(`/c/${conversation_id}`, { scroll: false });
              }
              break;
            }
            case "status":
              update(key, () => ({ stage: event.data.stage, stageMessage: event.data.message }));
              break;
            case "domain":
              // The domain actually searched (routed automatically, or rerouted from the one asked for).
              update(key, () => ({ domain: event.data.used, domainReason: event.data.reason }));
              break;
            case "analysis":
              update(key, () => ({ analysis: event.data }));
              break;
            case "sources":
              update(key, () => ({
                sources: event.data.sources,
                nearMisses: event.data.near_misses,
                isSufficient: event.data.is_sufficient,
              }));
              break;
            case "answer_mode":
              // A general or no-answer text replaces whatever was streamed so far (e.g. a refusal).
              // A general answer cites nothing: the evidence it replaced becomes the closest sources,
              // as `done` reports them (and as they stay if the answer is stopped or fails).
              update(key, (current) =>
                event.data.mode === "general"
                  ? {
                      answerMode: event.data.mode,
                      answer: "",
                      sources: [],
                      nearMisses: current.nearMisses.length
                        ? current.nearMisses
                        : [...current.sources].sort((a, b) => b.score - a.score).slice(0, 3),
                    }
                  : { answerMode: event.data.mode, answer: "" },
              );
              break;
            case "token":
              update(key, (current) => ({ answer: current.answer + event.data.text }));
              break;
            case "done":
              finished = true;
              update(key, (current) => ({
                done: event.data,
                domain: event.data.domain ?? current.domain,
                answer: event.data.answer,
                sources: event.data.citations,
                nearMisses: event.data.near_misses,
                isSufficient: event.data.is_sufficient,
                // Older servers send no answer_mode; the thread then derives it from is_sufficient.
                answerMode: event.data.answer_mode ?? null,
                assistantMessageId: event.data.message_id,
                status: "done",
              }));
              break;
            case "error": {
              finished = true;
              const streamError = { ...event.data, request_id: event.data.request_id ?? streamRequestId };
              update(key, () => ({ error: streamError, status: "error" }));
              break;
            }
          }
        }
        if (!finished) {
          logger.warn(LOG_EVENT.CHAT_STREAM_INTERRUPTED, { requestId: streamRequestId, conversationId });
          update(key, () => ({ error: streamEndedError(streamRequestId), status: "error" }));
        }
      } catch (error) {
        if (controller.signal.aborted || (error instanceof DOMException && error.name === "AbortError")) {
          update(key, () => ({ status: "stopped" }));
        } else {
          logFailure(LOG_EVENT.CHAT_STREAM_FAILED, error, { requestId: streamRequestId, conversationId });
          const streamError = failedStreamError(error, streamOpened, streamRequestId);
          update(key, () => ({ error: streamError, status: "error" }));
          redirectOnUnauthorized(error, config.data);
        }
      } finally {
        if (controllerRef.current === controller) controllerRef.current = null;
        void queryClient.invalidateQueries({ queryKey: queryKeys.conversations });
        if (conversationId) void queryClient.invalidateQueries({ queryKey: queryKeys.conversation(conversationId) });
      }
    },
    [config.data, queryClient, router, update],
  );

  const send = useCallback(
    (message: string, conversationId: string | null) => {
      const text = message.trim();
      if (!text || controllerRef.current) return;
      const request: ChatRequest = { message: text };
      if (domain) request.domain = domain; // "Otomatis": no domain, the server routes the question
      if (conversationId) request.conversation_id = conversationId;
      if (model) request.model = model;
      void run(request, text, conversationId === null);
    },
    [domain, model, run],
  );

  const regenerate = useCallback(
    (conversationId: string) => {
      if (controllerRef.current) return;
      const request: ChatRequest = { conversation_id: conversationId, regenerate: true, message: "" };
      if (domain) request.domain = domain;
      if (model) request.model = model;
      void run(request, "", false);
    },
    [domain, model, run],
  );

  const retry = useCallback(() => {
    const current = turnRef.current;
    if (!current || controllerRef.current) return;
    if (current.conversationId && (current.userMessageId || current.regenerate)) {
      // The question is stored server-side: regenerate replaces the failed answer in place.
      regenerate(current.conversationId);
      return;
    }
    // The same request again: an automatic one stays automatic.
    const request: ChatRequest = { message: current.question };
    if (current.requestedDomain) request.domain = current.requestedDomain;
    if (model) request.model = model;
    void run(request, current.question, current.startedFromNewChat);
  }, [model, regenerate, run]);

  const stop = useCallback(() => {
    controllerRef.current?.abort();
  }, []);

  const startNewChat = useCallback(() => {
    setTurn((current) => {
      if (!current) return current;
      if (current.status === "streaming") return { ...current, startedFromNewChat: false };
      return null;
    });
    router.push("/");
  }, [router]);

  useEffect(() => () => controllerRef.current?.abort(), []);

  const value = useMemo<ChatContextValue>(
    () => ({
      turn,
      isStreaming: turn?.status === "streaming",
      domain,
      setDomain: setDomainChoice,
      model,
      setModel: setModelChoice,
      send,
      regenerate,
      retry,
      stop,
      startNewChat,
    }),
    [turn, domain, model, send, regenerate, retry, stop, startNewChat],
  );

  return <ChatContext.Provider value={value}>{children}</ChatContext.Provider>;
}

export function useChat(): ChatContextValue {
  const context = useContext(ChatContext);
  if (!context) throw new Error("useChat must be used inside <ChatProvider>");
  return context;
}
