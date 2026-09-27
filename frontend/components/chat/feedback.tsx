"use client";

import { useMutation } from "@tanstack/react-query";
import { ThumbsDown, ThumbsUp } from "lucide-react";
import { useId, useState, type FormEvent } from "react";
import { toast } from "sonner";

import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { toApiError } from "@/lib/api/client";
import { sendFeedback } from "@/lib/api/endpoints";
import { cn } from "@/lib/utils";

interface FeedbackProps {
  messageId: string;
  initialRating: number | null;
  initialComment: string | null;
}

export function Feedback({ messageId, initialRating, initialComment }: FeedbackProps) {
  const [rating, setRating] = useState<1 | -1 | null>(initialRating === 1 || initialRating === -1 ? initialRating : null);
  const [comment, setComment] = useState(initialComment ?? "");
  const [commentOpen, setCommentOpen] = useState(false);
  const inputId = useId();

  const mutation = useMutation({
    mutationFn: (payload: { rating: 1 | -1; comment?: string }) => sendFeedback(messageId, payload),
    onError: (error) => toast.error(toApiError(error).message),
  });

  const rate = (value: 1 | -1) => {
    const previous = rating;
    setRating(value);
    setCommentOpen(true);
    mutation.mutate(
      { rating: value },
      {
        onError: () => setRating(previous),
      },
    );
  };

  const submitComment = (event: FormEvent) => {
    event.preventDefault();
    if (!rating || !comment.trim()) return;
    mutation.mutate(
      { rating, comment: comment.trim() },
      {
        onSuccess: () => {
          setCommentOpen(false);
          toast.success("Thanks, your feedback was saved.");
        },
      },
    );
  };

  return (
    <div className="flex flex-wrap items-center gap-1">
      <Button
        variant="ghost"
        size="icon-sm"
        aria-label="Helpful answer"
        aria-pressed={rating === 1}
        onClick={() => rate(1)}
        disabled={mutation.isPending}
        className={cn(rating === 1 && "bg-success/10 text-success")}
      >
        <ThumbsUp aria-hidden="true" />
      </Button>
      <Button
        variant="ghost"
        size="icon-sm"
        aria-label="Unhelpful answer"
        aria-pressed={rating === -1}
        onClick={() => rate(-1)}
        disabled={mutation.isPending}
        className={cn(rating === -1 && "bg-destructive/10 text-destructive")}
      >
        <ThumbsDown aria-hidden="true" />
      </Button>
      {commentOpen && rating ? (
        <form onSubmit={submitComment} className="flex w-full items-center gap-2 pt-1 sm:w-auto sm:pt-0">
          <label htmlFor={inputId} className="sr-only">
            Optional feedback comment
          </label>
          <Input
            id={inputId}
            value={comment}
            onChange={(event) => setComment(event.target.value)}
            placeholder="Add a comment (optional)"
            maxLength={2000}
            className="h-8 sm:w-64"
          />
          <Button type="submit" size="sm" variant="outline" disabled={!comment.trim() || mutation.isPending}>
            Send
          </Button>
        </form>
      ) : null}
    </div>
  );
}
