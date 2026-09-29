"use client";

import { Check, Copy } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import { toast } from "sonner";

import { Button, type ButtonProps } from "@/components/ui/button";
import { copyText } from "@/lib/clipboard";

const COPIED_FEEDBACK_MS = 2000;

interface CopyButtonProps extends Omit<ButtonProps, "onClick" | "children"> {
  /** Builds the text on click, so a long conversation is only formatted when it is copied. */
  getText: () => string;
  /** Visible label, or the accessible name when `iconOnly`. */
  label: string;
  iconOnly?: boolean;
  /** Classes for the label, e.g. `sr-only sm:not-sr-only` to show only the icon on phones. */
  labelClassName?: string;
  successMessage: string;
}

/** Copy button with a short "Copied" state and an error that says what to do instead. */
export function CopyButton({
  getText,
  label,
  iconOnly = false,
  labelClassName,
  successMessage,
  variant = "ghost",
  size,
  ...props
}: CopyButtonProps) {
  const [copied, setCopied] = useState(false);
  const resetTimer = useRef<number | undefined>(undefined);

  useEffect(() => {
    const timer = resetTimer;
    return () => window.clearTimeout(timer.current);
  }, []);

  const copy = async () => {
    if (await copyText(getText())) {
      setCopied(true);
      window.clearTimeout(resetTimer.current);
      resetTimer.current = window.setTimeout(() => setCopied(false), COPIED_FEEDBACK_MS);
      toast.success(successMessage);
    } else {
      toast.error("Could not copy automatically. Select the text and press Ctrl+C (⌘C on Mac).");
    }
  };

  const text = copied ? "Copied" : label;
  return (
    <Button
      variant={variant}
      size={size ?? (iconOnly ? "icon-sm" : "sm")}
      onClick={() => void copy()}
      aria-label={iconOnly ? text : undefined}
      title={iconOnly ? label : undefined}
      {...props}
    >
      {copied ? <Check aria-hidden="true" /> : <Copy aria-hidden="true" />}
      {iconOnly ? null : <span className={labelClassName}>{text}</span>}
    </Button>
  );
}
