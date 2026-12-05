import { Eye } from "lucide-react";

import { Button } from "@/components/ui/button";
import { ProcessingBadge } from "@/components/ui/status-badge";
import { EmptyState } from "@/components/ui/states";
import { elapsedMs, formatDateTime, formatDuration, formatNumber, NOT_SET } from "@/lib/format";
import { jobStageLabel, jobTypeLabel } from "@/lib/jobs";
import { cn } from "@/lib/utils";
import type { Job } from "@/types/api";

/** Run time without reading the clock: a running job is measured up to its last heartbeat. */
function jobDuration(job: Job): string {
  const end = job.finished_at ?? job.heartbeat_at;
  return end ? formatDuration(elapsedMs(job.started_at, end, 0)) : NOT_SET;
}

interface JobsTableProps {
  jobs: Job[];
  selectedId: string | null;
  onSelect: (id: string) => void;
}

export function JobsTable({ jobs, selectedId, onSelect }: JobsTableProps) {
  if (jobs.length === 0) {
    return <EmptyState title="No ingestion jobs yet." description="Initialize the vector database to run the first crawl." />;
  }
  return (
    <div className="overflow-x-auto rounded-lg border bg-card" role="region" aria-label="Ingestion jobs table" tabIndex={0}>
      <table className="w-full min-w-[64rem] text-left text-sm">
        <caption className="sr-only">Ingestion jobs, newest first</caption>
        <thead className="border-b bg-muted/50 text-xs uppercase tracking-wide text-muted-foreground">
          <tr>
            <th scope="col" className="px-3 py-2 font-medium">Type</th>
            <th scope="col" className="px-3 py-2 font-medium">Status</th>
            <th scope="col" className="px-3 py-2 font-medium">Stage</th>
            <th scope="col" className="px-3 py-2 font-medium">Created</th>
            <th scope="col" className="px-3 py-2 font-medium">Started</th>
            <th scope="col" className="px-3 py-2 font-medium">Finished</th>
            <th scope="col" className="px-3 py-2 font-medium">Duration</th>
            <th scope="col" className="px-3 py-2 text-right font-medium">Processed</th>
            <th scope="col" className="px-3 py-2 text-right font-medium">Failed</th>
            <th scope="col" className="px-3 py-2 text-right font-medium">Chunks</th>
            <th scope="col" className="px-3 py-2">
              <span className="sr-only">Actions</span>
            </th>
          </tr>
        </thead>
        <tbody className="divide-y">
          {jobs.map((job) => {
            const selected = job.id === selectedId;
            const failed = job.progress?.failed ?? 0;
            return (
              <tr key={job.id} className={cn("align-top", selected ? "bg-primary/5" : "hover:bg-muted/30")}>
                <td className="px-3 py-2.5 font-medium">{jobTypeLabel(job.job_type)}</td>
                <td className="px-3 py-2.5">
                  <ProcessingBadge status={job.status} />
                </td>
                <td className="px-3 py-2.5 text-xs">{jobStageLabel(job.stage)}</td>
                <td className="whitespace-nowrap px-3 py-2.5 text-xs">{formatDateTime(job.created_at)}</td>
                <td className="whitespace-nowrap px-3 py-2.5 text-xs">{formatDateTime(job.started_at)}</td>
                <td className="whitespace-nowrap px-3 py-2.5 text-xs">{formatDateTime(job.finished_at)}</td>
                <td className="whitespace-nowrap px-3 py-2.5 text-xs">{jobDuration(job)}</td>
                <td className="whitespace-nowrap px-3 py-2.5 text-right text-xs tabular-nums">
                  {formatNumber(job.progress?.processed ?? 0)} / {formatNumber(job.progress?.to_process ?? 0)}
                </td>
                <td className="px-3 py-2.5 text-right text-xs tabular-nums">
                  <span className={failed > 0 ? "font-semibold text-destructive" : undefined}>{formatNumber(failed)}</span>
                </td>
                <td className="px-3 py-2.5 text-right text-xs tabular-nums">
                  {formatNumber(job.progress?.chunks_created ?? 0)}
                </td>
                <td className="px-3 py-2 text-right">
                  <Button
                    variant={selected ? "secondary" : "ghost"}
                    size="sm"
                    aria-pressed={selected}
                    onClick={() => onSelect(job.id)}
                  >
                    <Eye aria-hidden="true" />
                    {selected ? "Viewing" : "View"}
                    <span className="sr-only"> {jobTypeLabel(job.job_type)} job from {formatDateTime(job.created_at)}</span>
                  </Button>
                </td>
              </tr>
            );
          })}
        </tbody>
      </table>
    </div>
  );
}
