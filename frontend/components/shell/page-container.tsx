import type { ReactNode } from "react";

import { cn } from "@/lib/utils";

/** Scrollable page body for non-chat routes inside the fixed-height workspace shell. */
export function PageContainer({ children, className }: { children: ReactNode; className?: string }) {
  return (
    <div className="h-full overflow-y-auto">
      <div className={cn("mx-auto w-full max-w-6xl space-y-6 px-4 py-6 sm:px-6 lg:py-8", className)}>{children}</div>
    </div>
  );
}
