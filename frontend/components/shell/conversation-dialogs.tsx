"use client";

import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useId, useState, type FormEvent } from "react";
import { toast } from "sonner";

import { Button } from "@/components/ui/button";
import { Dialog, DialogClose, DialogContent, DialogFooter } from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { ErrorState } from "@/components/ui/states";
import { queryKeys } from "@/hooks/use-api";
import { deleteConversation, updateConversation } from "@/lib/api/endpoints";
import type { ConversationSummary } from "@/types/api";

interface RenameDialogProps {
  conversation: ConversationSummary | null;
  onOpenChange: (open: boolean) => void;
}

export function RenameConversationDialog({ conversation, onOpenChange }: RenameDialogProps) {
  return (
    <Dialog open={conversation !== null} onOpenChange={onOpenChange}>
      {conversation ? (
        <DialogContent title="Rename conversation">
          <RenameForm key={conversation.id} conversation={conversation} onDone={() => onOpenChange(false)} />
        </DialogContent>
      ) : null}
    </Dialog>
  );
}

function RenameForm({ conversation, onDone }: { conversation: ConversationSummary; onDone: () => void }) {
  const [title, setTitle] = useState(conversation.title);
  const inputId = useId();
  const queryClient = useQueryClient();
  const mutation = useMutation({
    mutationFn: (value: string) => updateConversation(conversation.id, { title: value }),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: queryKeys.conversations });
      void queryClient.invalidateQueries({ queryKey: queryKeys.conversation(conversation.id) });
      toast.success("Conversation renamed");
      onDone();
    },
  });

  const submit = (event: FormEvent) => {
    event.preventDefault();
    const value = title.trim();
    if (value) mutation.mutate(value);
  };

  return (
    <form onSubmit={submit} className="space-y-3">
      <div className="space-y-1.5">
        <Label htmlFor={inputId}>Title</Label>
        <Input id={inputId} value={title} onChange={(event) => setTitle(event.target.value)} maxLength={200} autoFocus required />
      </div>
      {mutation.isError ? <ErrorState error={mutation.error} compact /> : null}
      <DialogFooter>
        <DialogClose asChild>
          <Button variant="outline">Cancel</Button>
        </DialogClose>
        <Button type="submit" disabled={!title.trim() || mutation.isPending}>
          {mutation.isPending ? "Saving…" : "Save"}
        </Button>
      </DialogFooter>
    </form>
  );
}

interface DeleteDialogProps {
  conversation: ConversationSummary | null;
  onOpenChange: (open: boolean) => void;
  onDeleted: (id: string) => void;
}

export function DeleteConversationDialog({ conversation, onOpenChange, onDeleted }: DeleteDialogProps) {
  const queryClient = useQueryClient();
  const mutation = useMutation({
    mutationFn: (id: string) => deleteConversation(id),
    onSuccess: (_data, id) => {
      queryClient.setQueryData<ConversationSummary[]>(queryKeys.conversations, (items) =>
        items?.filter((item) => item.id !== id),
      );
      queryClient.removeQueries({ queryKey: queryKeys.conversation(id) });
      void queryClient.invalidateQueries({ queryKey: queryKeys.conversations });
      toast.success("Conversation deleted");
      onDeleted(id);
      onOpenChange(false);
    },
  });

  return (
    <Dialog
      open={conversation !== null}
      onOpenChange={(open) => {
        if (!open) mutation.reset();
        onOpenChange(open);
      }}
    >
      {conversation ? (
        <DialogContent
          title="Delete conversation?"
          description="The conversation and its answers are permanently deleted. This cannot be undone."
        >
          <p className="rounded-md bg-muted px-3 py-2 text-sm font-medium">{conversation.title}</p>
          {mutation.isError ? <ErrorState error={mutation.error} compact className="mt-3" /> : null}
          <DialogFooter>
            <DialogClose asChild>
              <Button variant="outline">Cancel</Button>
            </DialogClose>
            <Button
              variant="destructive"
              onClick={() => mutation.mutate(conversation.id)}
              disabled={mutation.isPending}
            >
              {mutation.isPending ? "Deleting…" : "Delete"}
            </Button>
          </DialogFooter>
        </DialogContent>
      ) : null}
    </Dialog>
  );
}
