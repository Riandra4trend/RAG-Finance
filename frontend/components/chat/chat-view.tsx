"use client";

import { useQuery } from "@tanstack/react-query";
import { ArrowDown, BookOpen, MessageSquareOff } from "lucide-react";
import Link from "next/link";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";

import { AssistantMessage } from "@/components/chat/assistant-message";
import { Composer } from "@/components/chat/composer";
import { EmptyChat } from "@/components/chat/empty-chat";
import { LlmBanner } from "@/components/chat/llm-banner";
import { UserMessage } from "@/components/chat/user-message";
import { SourcePreview } from "@/components/sources/source-preview";
import { SourcesPanel, type CitationHighlight } from "@/components/sources/sources-panel";
import { Button, buttonVariants } from "@/components/ui/button";
import { CopyButton } from "@/components/ui/copy-button";
import { Dialog, SheetContent } from "@/components/ui/dialog";
import { Skeleton } from "@/components/ui/skeleton";
import { EmptyState, ErrorState } from "@/components/ui/states";
import { queryKeys, useConfig, useIsAdmin } from "@/hooks/use-api";
import { useMediaQuery, WIDE_LAYOUT_QUERY } from "@/hooks/use-media-query";
import { useStickToBottom } from "@/hooks/use-stick-to-bottom";
import { ApiError } from "@/lib/api/client";
import { getConversation } from "@/lib/api/endpoints";
import { formatConversationForCopy } from "@/lib/chat-export";
import { buildThread, type AssistantItem } from "@/lib/chat-thread";
import { useChat } from "@/providers/chat-provider";
import type { Citation } from "@/types/api";

export function ChatView({ conversationId }: { conversationId: string | null }) {
  const chat = useChat();
  const config = useConfig();
  const isAdmin = useIsAdmin();
  const wide = useMediaQuery(WIDE_LAYOUT_QUERY);

  const conversation = useQuery({
    queryKey: queryKeys.conversation(conversationId ?? "new"),
    queryFn: ({ signal }) => getConversation(conversationId as string, signal),
    enabled: conversationId !== null,
  });

  const [draft, setDraft] = useState("");
  const [selection, setSelection] = useState<{ turnKey: string | undefined; key: string } | null>(null);
  const [highlightState, setHighlight] = useState<(CitationHighlight & { key: string; turnKey: string | undefined }) | null>(null);
  const [preview, setPreview] = useState<Citation | null>(null);
  const [sheetOpen, setSheetOpen] = useState(false);
  const textareaRef = useRef<HTMLTextAreaElement | null>(null);
  const highlightNonce = useRef(0);

  const { turn, isStreaming, domain, setDomain } = chat;
  const liveTurn =
    turn && (conversationId ? turn.conversationId === conversationId : turn.startedFromNewChat) ? turn : null;
  const lastTurnKey = liveTurn?.key;
  // A new turn follows its own sources rather than an older selection.
  const selectedKey = selection && selection.turnKey === lastTurnKey ? selection.key : null;
  const highlight = highlightState && highlightState.turnKey === lastTurnKey ? highlightState : null;

  // Opening a conversation continues in its domain: with "Otomatis" the server keeps a follow-up in
  // its conversation's domain. The user may still pick a domain for the next question.
  const loadedId = conversation.data?.id;
  const domainAppliedFor = useRef<string | null>(null);
  useEffect(() => {
    if (!loadedId || domainAppliedFor.current === loadedId) return;
    domainAppliedFor.current = loadedId;
    if (!isStreaming) setDomain(null);
  }, [loadedId, isStreaming, setDomain]);

  const thread = useMemo(
    () => buildThread(conversation.data?.messages ?? [], liveTurn),
    [conversation.data?.messages, liveTurn],
  );

  const assistantItems = thread.filter((item): item is AssistantItem => item.kind === "assistant");
  const latestWithSources = [...assistantItems]
    .reverse()
    .find((item) => item.citations.length > 0 || item.nearMisses.length > 0 || item.status === "streaming");
  const selectedItem = assistantItems.find((item) => item.key === selectedKey) ?? latestWithSources ?? null;

  const domains = config.data?.domains ?? [];
  const domainLabel = (key: string | null | undefined) => domains.find((item) => item.key === key)?.label ?? key ?? null;
  const activeDomain = domains.find((item) => item.key === domain);

  const announcement =
    liveTurn?.status === "done"
      ? liveTurn.answerMode === "general"
        ? "General answer ready. It is not verified against the indexed official documents."
        : liveTurn.answerMode === "hybrid"
          ? "Answer ready. Part of it comes from general knowledge and is not verified."
          : "Answer ready."
      : liveTurn?.status === "error"
        ? `The answer failed: ${liveTurn.error?.message ?? "unknown error"}`
        : liveTurn?.status === "stopped"
          ? "Generation stopped."
          : "";

  const contentVersion = `${thread.length}:${liveTurn?.answer.length ?? 0}:${liveTurn?.stage ?? ""}:${liveTurn?.status ?? ""}`;
  const { ref: scrollRef, isAtBottom, scrollToBottom } = useStickToBottom<HTMLDivElement>(contentVersion);

  const { stop } = chat;
  useEffect(() => {
    if (!isStreaming) return;
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key !== "Escape" || event.defaultPrevented) return;
      if (document.querySelector('[role="dialog"], [role="menu"]')) return;
      event.preventDefault();
      stop();
    };
    document.addEventListener("keydown", onKeyDown);
    return () => document.removeEventListener("keydown", onKeyDown);
  }, [isStreaming, stop]);

  const submit = () => {
    const text = draft.trim();
    if (!text || isStreaming) return;
    chat.send(text, conversationId);
    setDraft("");
    scrollToBottom();
  };

  const pickSuggestion = (question: string) => {
    setDraft(question);
    requestAnimationFrame(() => {
      const node = textareaRef.current;
      if (!node) return;
      node.focus();
      node.setSelectionRange(question.length, question.length);
    });
  };

  const showSources = useCallback(
    (key: string) => {
      setSelection({ turnKey: lastTurnKey, key });
      if (!wide) setSheetOpen(true);
    },
    [wide, lastTurnKey],
  );

  const selectCitation = useCallback(
    (key: string, number: number) => {
      setSelection({ turnKey: lastTurnKey, key });
      highlightNonce.current += 1;
      setHighlight({ key, number, nonce: highlightNonce.current, turnKey: lastTurnKey });
      if (!wide) setSheetOpen(true);
    },
    [wide, lastTurnKey],
  );

  const regenerate = () => {
    if (conversationId) chat.regenerate(conversationId);
  };

  const retryItem = (item: AssistantItem) => {
    if (liveTurn && item.key === liveTurn.key) chat.retry();
    else if (conversationId) chat.regenerate(conversationId);
  };

  const notFound = conversation.error instanceof ApiError && conversation.error.status === 404;
  const showEmpty = conversationId === null && thread.length === 0;
  const selectedDomainLabel = selectedItem ? domainLabel(selectedItem.domain) : null;
  const panelHighlight = highlight && highlight.key === selectedItem?.key ? highlight : null;

  const sourcesPanel = (
    <SourcesPanel item={selectedItem} domainLabel={selectedDomainLabel} highlight={panelHighlight} onPreview={setPreview} />
  );

  return (
    <div className="flex h-full min-h-0">
      <div className="relative flex min-w-0 flex-1 flex-col">
        <p className="sr-only select-none" role="status" aria-live="polite">
          {announcement}
        </p>

        {conversation.data ? (
          <div className="flex items-center justify-between gap-3 border-b px-4 py-2.5 sm:px-6">
            <h1 className="min-w-0 truncate font-serif text-base font-semibold">{conversation.data.title}</h1>
            <div className="flex shrink-0 items-center gap-2">
              {thread.length > 0 ? (
                <CopyButton
                  variant="outline"
                  label="Copy conversation"
                  labelClassName="sr-only sm:not-sr-only"
                  successMessage="Conversation copied"
                  disabled={isStreaming}
                  getText={() => formatConversationForCopy(conversation.data?.title, thread, domainLabel)}
                />
              ) : null}
              {!wide && selectedItem ? (
                <Button variant="outline" size="sm" onClick={() => setSheetOpen(true)}>
                  <BookOpen aria-hidden="true" />
                  Sources
                </Button>
              ) : null}
            </div>
          </div>
        ) : null}

        <div ref={scrollRef} className="min-h-0 flex-1 overflow-y-auto" id="chat-scroll">
          {config.data && !config.data.llm_configured ? (
            <div className="mx-auto w-full max-w-3xl px-4 pt-4 sm:px-6">
              <LlmBanner canConfigure={isAdmin} />
            </div>
          ) : null}

          {showEmpty ? (
            <EmptyChat domain={activeDomain} domains={domains} loading={config.isLoading} onPick={pickSuggestion} />
          ) : null}

          {config.isError && showEmpty ? (
            <div className="mx-auto max-w-2xl px-4">
              <ErrorState error={config.error} onRetry={() => void config.refetch()} title="Could not load settings" />
            </div>
          ) : null}

          {conversationId && conversation.isLoading ? (
            <div className="mx-auto w-full max-w-3xl space-y-4 px-4 py-6 sm:px-6" aria-label="Loading conversation">
              <Skeleton className="ml-auto h-12 w-2/3" />
              <Skeleton className="h-40" />
              <Skeleton className="ml-auto h-12 w-1/2" />
            </div>
          ) : null}

          {notFound ? (
            <EmptyState
              icon={<MessageSquareOff />}
              title="Conversation not found"
              description="It may have been deleted, or it belongs to another account."
              action={
                <Link href="/" className={buttonVariants({ variant: "outline" })}>
                  Start a new chat
                </Link>
              }
            />
          ) : conversation.isError && !liveTurn ? (
            <div className="mx-auto max-w-3xl px-4 py-6 sm:px-6">
              <ErrorState
                error={conversation.error}
                onRetry={() => void conversation.refetch()}
                title="Could not load this conversation"
              />
            </div>
          ) : null}

          {thread.length > 0 ? (
            <ol className="mx-auto w-full max-w-3xl space-y-5 px-4 py-6 sm:px-6" aria-label="Conversation">
              {thread.map((item) => (
                <li key={item.key}>
                  {item.kind === "user" ? (
                    <UserMessage content={item.content} />
                  ) : (
                    <AssistantMessage
                      item={item}
                      domainLabel={domainLabel(item.domain)}
                      selected={selectedItem?.key === item.key}
                      canRegenerate={conversationId !== null && !isStreaming}
                      onSelectCitation={selectCitation}
                      onShowSources={showSources}
                      onRegenerate={regenerate}
                      onRetry={() => retryItem(item)}
                    />
                  )}
                </li>
              ))}
            </ol>
          ) : null}
        </div>

        {!isAtBottom && thread.length > 0 ? (
          <div className="pointer-events-none absolute inset-x-0 bottom-32 flex justify-center">
            <Button variant="outline" size="sm" onClick={scrollToBottom} className="pointer-events-auto shadow-soft">
              <ArrowDown aria-hidden="true" />
              Scroll to latest
            </Button>
          </div>
        ) : null}

        <div className="border-t bg-background/95 px-3 pb-[max(env(safe-area-inset-bottom),0.75rem)] pt-3 sm:px-6">
          <div className="mx-auto w-full max-w-3xl">
            <Composer
              value={draft}
              onChange={setDraft}
              onSubmit={submit}
              onStop={chat.stop}
              isStreaming={isStreaming}
              textareaRef={textareaRef}
              domains={domains}
              domain={domain}
              onDomainChange={setDomain}
              modelOptions={config.data?.model_options ?? null}
              model={chat.model}
              onModelChange={chat.setModel}
              canConfigureModels={isAdmin}
            />
            <p className="mt-2 text-center text-[0.7rem] text-muted-foreground">
              Research aid, not legal advice. Verify with the official document before relying on an answer.
            </p>
          </div>
        </div>
      </div>

      {wide ? (
        <aside aria-label="Sources" className="flex w-[24rem] shrink-0 flex-col border-l bg-muted/20">
          <div className="border-b px-4 py-3">
            <h2 className="font-serif text-base font-semibold">Sources</h2>
          </div>
          <div className="min-h-0 flex-1 overflow-y-auto">{sourcesPanel}</div>
        </aside>
      ) : (
        <Dialog open={sheetOpen} onOpenChange={setSheetOpen}>
          <SheetContent title="Sources" description={selectedDomainLabel ? `Searched ${selectedDomainLabel}` : undefined}>
            {sourcesPanel}
          </SheetContent>
        </Dialog>
      )}

      <SourcePreview citation={preview} onOpenChange={(open) => !open && setPreview(null)} />
    </div>
  );
}
