"use client";

import { useMutation, useQueryClient } from "@tanstack/react-query";
import { toast } from "sonner";

import { queryKeys } from "@/hooks/use-api";
import { toApiError } from "@/lib/api/client";
import { cancelJob, initializeIngestion, reindex, retryFailed, updateIngestion } from "@/lib/api/endpoints";
import { conflictJobId, jobTypeLabel } from "@/lib/jobs";
import type { IngestionRequest, Job, JobDetail } from "@/types/api";

/**
 * Start actions of the vector DB panel. Every start answers 202 with the new job; `onStarted`
 * receives the id of the job to follow, which is the already running one when the API rejects
 * the start with a 409 conflict.
 */
export function useIngestionActions(onStarted: (jobId: string) => void) {
  const queryClient = useQueryClient();

  const refreshJobs = () => {
    void queryClient.invalidateQueries({ queryKey: queryKeys.stats });
    void queryClient.invalidateQueries({ queryKey: queryKeys.jobs });
  };
  const onSuccess = (job: Job) => {
    queryClient.setQueryData<JobDetail>(queryKeys.job(job.id), { ...job, errors: [] });
    onStarted(job.id);
    toast.success(`${jobTypeLabel(job.job_type)} started`);
    refreshJobs();
  };
  const onError = (error: unknown) => {
    const apiError = toApiError(error);
    const running = conflictJobId(error);
    if (running) {
      onStarted(running);
      toast.info(apiError.message, { description: apiError.suggestedAction ?? undefined });
      refreshJobs();
      return;
    }
    toast.error(apiError.message, { description: apiError.suggestedAction ?? undefined });
  };

  return {
    initialize: useMutation({ mutationFn: (body: IngestionRequest) => initializeIngestion(body), onSuccess, onError }),
    update: useMutation({ mutationFn: (body: IngestionRequest) => updateIngestion(body), onSuccess, onError }),
    retryFailed: useMutation({ mutationFn: () => retryFailed(), onSuccess, onError }),
    reindex: useMutation({ mutationFn: () => reindex(), onSuccess, onError }),
  };
}

/** Request cancellation; the worker stops after the document it is processing. */
export function useCancelJob() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (id: string) => cancelJob(id),
    onSuccess: (job) => {
      queryClient.setQueryData<JobDetail>(queryKeys.job(job.id), (current) => (current ? { ...current, ...job } : current));
      void queryClient.invalidateQueries({ queryKey: queryKeys.job(job.id) });
      void queryClient.invalidateQueries({ queryKey: queryKeys.jobs });
      toast.info("Cancellation requested. The job stops after the current document.");
    },
    onError: (error) => toast.error(toApiError(error).message),
  });
}
