"use client";

import { useMutation, useQueryClient } from "@tanstack/react-query";
import { RefreshCw, Upload } from "lucide-react";
import { useEffect, useRef, useState, type ReactNode } from "react";
import { toast } from "sonner";

import { FailedDocuments } from "@/components/admin/failed-documents";
import { JobProgress } from "@/components/admin/job-progress";
import { JobsTable } from "@/components/admin/jobs-table";
import { RecentErrors } from "@/components/admin/recent-errors";
import { SourcesTable } from "@/components/admin/sources-table";
import { StatCards } from "@/components/admin/stat-cards";
import { UploadDialog } from "@/components/admin/upload-dialog";
import { VectorDbPanel } from "@/components/admin/vector-db-panel";
import { Button } from "@/components/ui/button";
import { PageHeader } from "@/components/ui/page-header";
import { Skeleton } from "@/components/ui/skeleton";
import { ErrorState } from "@/components/ui/states";
import { invalidateCorpusQueries, queryKeys, useAdminStats, useConfig, useJob, useJobs } from "@/hooks/use-api";
import { isJobActive, jobTypeLabel } from "@/lib/jobs";
import { cn } from "@/lib/utils";
import type { UploadResponse } from "@/types/api";

function Section({ title, description, children }: { title: string; description?: ReactNode; children: ReactNode }) {
  return (
    <section className="space-y-3">
      <div className="space-y-0.5">
        <h2 className="font-serif text-lg font-semibold">{title}</h2>
        {description ? <p className="text-sm text-muted-foreground">{description}</p> : null}
      </div>
      {children}
    </section>
  );
}

export function AdminDashboard() {
  const queryClient = useQueryClient();
  const stats = useAdminStats();
  const config = useConfig();
  const jobs = useJobs(20);
  const [selectedJobId, setSelectedJobId] = useState<string | null>(null);
  const [uploadOpen, setUploadOpen] = useState(false);
  const refresh = useMutation({ mutationFn: () => invalidateCorpusQueries(queryClient) });

  // Follow the chosen job, else the running one, else the latest one (so a finished job's result stays visible).
  const jobId = selectedJobId ?? stats.data?.active_job?.id ?? stats.data?.recent_jobs[0]?.id ?? null;
  const job = useJob(jobId);
  const jobRunning = isJobActive(stats.data?.active_job) || isJobActive(job.data) || (jobs.data?.some(isJobActive) ?? false);

  // JobProgress refreshes the corpus data and announces the end of the job it shows. A job that
  // ends while another one is on screen ("View") is caught here, from the polled stats.
  const activeJob = stats.data?.active_job ?? null;
  const lastActiveJob = useRef(activeJob);
  useEffect(() => {
    const previous = lastActiveJob.current;
    lastActiveJob.current = activeJob;
    if (previous && previous.id !== activeJob?.id && previous.id !== jobId) {
      void invalidateCorpusQueries(queryClient);
      toast.info(`${jobTypeLabel(previous.job_type)} job finished`, {
        description: "The dashboard data was refreshed. Select the job to see its result.",
      });
    }
  }, [activeJob, jobId, queryClient]);

  const refreshJobs = () => {
    void queryClient.invalidateQueries({ queryKey: queryKeys.stats });
    void queryClient.invalidateQueries({ queryKey: queryKeys.jobs });
  };
  const uploaded = (response: UploadResponse) => {
    setUploadOpen(false);
    if (response.job_id) setSelectedJobId(response.job_id);
    refreshJobs();
  };

  const header = (
    <PageHeader
      title="Admin dashboard"
      description="Vector database, ingestion jobs, corpus health and usage."
      actions={
        <>
          <Button variant="outline" onClick={() => setUploadOpen(true)} disabled={jobRunning || !stats.data}>
            <Upload aria-hidden="true" />
            Upload document
          </Button>
          <Button variant="ghost" onClick={() => refresh.mutate()} disabled={refresh.isPending}>
            <RefreshCw className={cn(refresh.isPending && "animate-spin")} aria-hidden="true" />
            Refresh
          </Button>
        </>
      }
    />
  );

  if (stats.isError && !stats.data) {
    return (
      <div className="space-y-6">
        {header}
        <ErrorState error={stats.error} onRetry={() => void stats.refetch()} title="Could not load admin statistics" />
      </div>
    );
  }
  if (!stats.data) {
    return (
      <div className="space-y-6" aria-label="Loading admin dashboard">
        {header}
        <Skeleton className="h-64" />
        <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-4">
          {Array.from({ length: 8 }, (_, index) => (
            <Skeleton key={index} className="h-24" />
          ))}
        </div>
      </div>
    );
  }

  const data = stats.data;
  const sourceNames = Object.fromEntries(data.sources.map((source) => [source.key, source.name]));

  return (
    <div className="space-y-8">
      {header}
      {jobRunning ? (
        <p className="sr-only" role="status">
          An ingestion job is running; upload is disabled until it finishes.
        </p>
      ) : null}

      <VectorDbPanel stats={data} jobRunning={jobRunning} onJobStarted={setSelectedJobId} />

      {jobId ? <JobProgress key={jobId} jobId={jobId} sourceNames={sourceNames} /> : null}

      <Section title="Overview">
        <StatCards stats={data} config={config.data} />
      </Section>

      <Section title="Sources" description="Official sources and upload buckets with their last sync, counts and errors.">
        <SourcesTable sources={data.sources} />
      </Section>

      <Section title="Ingestion jobs" description="The 20 most recent jobs. Select one to see its progress and errors.">
        {jobs.isError && !jobs.data ? (
          <ErrorState error={jobs.error} onRetry={() => void jobs.refetch()} title="Could not load ingestion jobs" />
        ) : jobs.data ? (
          <>
            {jobs.isError ? (
              <p role="status" className="text-xs text-warning">
                Last update failed; showing the jobs as last loaded.
              </p>
            ) : null}
            <JobsTable jobs={jobs.data} selectedId={jobId} onSelect={setSelectedJobId} />
          </>
        ) : (
          <Skeleton className="h-40" />
        )}
      </Section>

      <Section title="Failed documents" description="Documents whose last processing attempt failed.">
        <FailedDocuments total={data.failed_documents} />
      </Section>

      <Section title="Recent ingestion errors" description="The latest 50 errors across all jobs.">
        <RecentErrors sourceNames={sourceNames} />
      </Section>

      <UploadDialog open={uploadOpen} onOpenChange={setUploadOpen} disabled={jobRunning} onUploaded={uploaded} />
    </div>
  );
}
