"use client";

import { MessageSquare, MoreHorizontal, Pencil, Trash2 } from "lucide-react";
import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";
import { useState } from "react";

import { DeleteConversationDialog, RenameConversationDialog } from "@/components/shell/conversation-dialogs";
import { Button } from "@/components/ui/button";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import { Skeleton } from "@/components/ui/skeleton";
import { ErrorState } from "@/components/ui/states";
import { useConversations } from "@/hooks/use-api";
import { groupConversations } from "@/lib/conversation-groups";
import { cn } from "@/lib/utils";
import type { ConversationSummary } from "@/types/api";

export function ConversationList({ onNavigate }: { onNavigate?: () => void }) {
  const conversations = useConversations();
  const pathname = usePathname();
  const router = useRouter();
  const [renaming, setRenaming] = useState<ConversationSummary | null>(null);
  const [deleting, setDeleting] = useState<ConversationSummary | null>(null);

  if (conversations.isLoading) {
    return (
      <div className="space-y-2 px-3" aria-label="Loading conversations">
        {Array.from({ length: 5 }, (_, index) => (
          <Skeleton key={index} className="h-8" />
        ))}
      </div>
    );
  }

  if (conversations.isError) {
    return (
      <div className="px-3">
        <ErrorState
          error={conversations.error}
          onRetry={() => void conversations.refetch()}
          title="Could not load history"
          compact
        />
      </div>
    );
  }

  const groups = groupConversations(conversations.data ?? []);
  if (groups.length === 0) {
    return <p className="px-4 py-2 text-sm text-muted-foreground">No conversations yet. Ask a question to start one.</p>;
  }

  return (
    <>
      <div className="space-y-4">
        {groups.map((group) => (
          <section key={group.label} aria-labelledby={`history-${group.label}`}>
            <h3
              id={`history-${group.label}`}
              className="px-4 pb-1 text-[0.7rem] font-semibold uppercase tracking-wide text-muted-foreground"
            >
              {group.label}
            </h3>
            <ul className="space-y-0.5 px-2">
              {group.items.map((item) => {
                const href = `/c/${item.id}`;
                const active = pathname === href;
                return (
                  <li key={item.id} className="group relative flex items-center">
                    <Link
                      href={href}
                      onClick={onNavigate}
                      aria-current={active ? "page" : undefined}
                      className={cn(
                        "focus-ring flex min-w-0 flex-1 items-center gap-2 rounded-md py-1.5 pl-2 pr-9 text-sm",
                        active ? "bg-primary/10 font-medium text-foreground" : "text-foreground/90 hover:bg-muted",
                      )}
                    >
                      <MessageSquare className="size-3.5 shrink-0 text-muted-foreground" aria-hidden="true" />
                      <span className="truncate">{item.title}</span>
                    </Link>
                    <DropdownMenu>
                      <DropdownMenuTrigger asChild>
                        <Button
                          variant="ghost"
                          size="icon-sm"
                          aria-label={`Options for ${item.title}`}
                          className="absolute right-1 size-7 text-muted-foreground"
                        >
                          <MoreHorizontal aria-hidden="true" />
                        </Button>
                      </DropdownMenuTrigger>
                      <DropdownMenuContent align="end">
                        <DropdownMenuItem onSelect={() => setRenaming(item)}>
                          <Pencil aria-hidden="true" /> Rename
                        </DropdownMenuItem>
                        <DropdownMenuItem destructive onSelect={() => setDeleting(item)}>
                          <Trash2 aria-hidden="true" /> Delete
                        </DropdownMenuItem>
                      </DropdownMenuContent>
                    </DropdownMenu>
                  </li>
                );
              })}
            </ul>
          </section>
        ))}
      </div>
      <RenameConversationDialog conversation={renaming} onOpenChange={(open) => !open && setRenaming(null)} />
      <DeleteConversationDialog
        conversation={deleting}
        onOpenChange={(open) => !open && setDeleting(null)}
        onDeleted={(id) => {
          if (pathname === `/c/${id}`) router.push("/");
        }}
      />
    </>
  );
}
