import { ExternalLink as ExternalIcon } from "lucide-react";
import type { ReactNode } from "react";

import { safeExternalUrl } from "@/lib/url";
import { cn } from "@/lib/utils";

interface ExternalLinkProps {
  href: string | null | undefined;
  children: ReactNode;
  className?: string;
  showIcon?: boolean;
}

/** Opens only validated http(s) URLs from the API in a new tab; otherwise renders plain text. */
export function ExternalLink({ href, children, className, showIcon = true }: ExternalLinkProps) {
  const safe = safeExternalUrl(href);
  if (!safe) return <span className={className}>{children}</span>;
  return (
    <a
      href={safe}
      target="_blank"
      rel="noopener noreferrer"
      className={cn("focus-ring inline-flex items-center gap-1 rounded-sm text-primary hover:underline", className)}
    >
      {children}
      {showIcon ? <ExternalIcon className="size-3.5 shrink-0" aria-hidden="true" /> : null}
      <span className="sr-only">(opens in a new tab)</span>
    </a>
  );
}
