import { Check, Circle, Loader2, X } from "lucide-react";

import { cn } from "@/lib/utils";
import type { PipelineStage } from "@/types/api";

/** Indonesian pipeline labels, matching the `status` event messages sent by the API. */
const STEPS: { stage: PipelineStage; label: string }[] = [
  { stage: "understanding", label: "Memahami pertanyaan" },
  { stage: "retrieving", label: "Mencari sumber resmi" },
  { stage: "generating", label: "Menyusun jawaban" },
  { stage: "validating", label: "Memvalidasi rujukan" },
];

type StepState = "done" | "active" | "failed" | "pending" | "skipped";

interface PipelineStepsProps {
  stage: PipelineStage | null;
  stageMessage: string | null;
  outcome: "streaming" | "error" | "stopped";
  /** The no-evidence path goes from retrieving straight to validating. */
  skippedGeneration?: boolean;
}

export function PipelineSteps({ stage, stageMessage, outcome, skippedGeneration }: PipelineStepsProps) {
  const activeIndex = stage ? STEPS.findIndex((step) => step.stage === stage) : 0;

  const stateOf = (index: number): StepState => {
    if (skippedGeneration && STEPS[index].stage === "generating" && index < activeIndex) return "skipped";
    if (index < activeIndex) return "done";
    if (index === activeIndex) {
      if (outcome === "error") return "failed";
      if (outcome === "stopped") return "pending";
      return "active";
    }
    return "pending";
  };

  const current = STEPS[Math.max(activeIndex, 0)];
  const announcement =
    outcome === "error"
      ? `Failed at: ${current.label}`
      : outcome === "stopped"
        ? "Generation stopped"
        : `${stageMessage ?? current.label}…`;

  return (
    <div className="select-none">
      <p role="status" aria-live="polite" className="sr-only">
        {announcement}
      </p>
      <ol className="flex flex-wrap items-center gap-x-1 gap-y-1.5 text-xs" aria-label="Answer pipeline">
        {STEPS.map((step, index) => {
          const state = stateOf(index);
          const label = state === "active" && stageMessage ? stageMessage : step.label;
          return (
            <li key={step.stage} className="flex items-center gap-1">
              <span
                className={cn(
                  "inline-flex items-center gap-1.5 rounded-full border px-2 py-0.5",
                  state === "done" && "border-success/30 bg-success/10 text-success",
                  state === "active" && "border-primary/40 bg-primary/10 text-primary",
                  state === "failed" && "border-destructive/30 bg-destructive/10 text-destructive",
                  (state === "pending" || state === "skipped") && "border-border text-muted-foreground",
                )}
              >
                {state === "done" ? <Check className="size-3" aria-hidden="true" /> : null}
                {state === "active" ? <Loader2 className="size-3 animate-spin" aria-hidden="true" /> : null}
                {state === "failed" ? <X className="size-3" aria-hidden="true" /> : null}
                {state === "pending" || state === "skipped" ? <Circle className="size-2.5" aria-hidden="true" /> : null}
                <span className={cn(state === "skipped" && "line-through")}>{label}</span>
                <span className="sr-only">
                  {state === "done" ? "(done)" : state === "active" ? "(in progress)" : state === "failed" ? "(failed)" : state === "skipped" ? "(skipped)" : "(pending)"}
                </span>
              </span>
              {index < STEPS.length - 1 ? (
                <span aria-hidden="true" className="text-muted-foreground">
                  →
                </span>
              ) : null}
            </li>
          );
        })}
      </ol>
    </div>
  );
}
