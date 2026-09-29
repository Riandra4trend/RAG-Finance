import { KeyRound } from "lucide-react";

export function LlmBanner() {
  return (
    <div role="note" className="flex gap-3 rounded-lg border border-warning/30 bg-warning/10 p-3 text-sm text-warning">
      <KeyRound className="mt-0.5 size-4 shrink-0" aria-hidden="true" />
      <p>
        <span className="font-semibold">Answer generation is not configured.</span> Written answers need{" "}
        <code className="rounded bg-warning/10 px-1 font-mono text-xs">GEMINI_API_KEY</code> or{" "}
        <code className="rounded bg-warning/10 px-1 font-mono text-xs">OPENROUTER_API_KEY</code> on the server. Retrieval
        still works, so the official sources for each question are shown.
      </p>
    </div>
  );
}
