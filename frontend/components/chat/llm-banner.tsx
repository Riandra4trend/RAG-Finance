import { KeyRound } from "lucide-react";
import Link from "next/link";

/** Shown while no provider has an API key (`llm_configured` false); administrators get a link to add one. */
export function LlmBanner({ canConfigure }: { canConfigure: boolean }) {
  return (
    <div role="note" className="flex gap-3 rounded-lg border border-warning/30 bg-warning/10 p-3 text-sm text-warning">
      <KeyRound className="mt-0.5 size-4 shrink-0" aria-hidden="true" />
      <p>
        <span className="font-semibold">Answer generation is not configured.</span> Written answers need an LLM API
        key{" "}
        {canConfigure ? (
          <>
            (
            <Link href="/settings" className="focus-ring rounded-sm font-medium underline underline-offset-2">
              add one in Settings
            </Link>
            ).
          </>
        ) : (
          <>(an administrator can add one in Settings).</>
        )}{" "}
        Retrieval still works, so the official sources for each question are shown.
      </p>
    </div>
  );
}
