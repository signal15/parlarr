import { keepPreviousData, useQuery, type QueryClient } from '@tanstack/react-query';
import { api, type QueryParams } from '../../api/client';
import { keys } from '../../api/keys';
import type { components } from '../../api/schema';
import type { JobProgress, Page } from '../../api/shell-types';

type Schemas = components['schemas'];
export type JobSummary = Schemas['JobSummary'];
export type JobDetail = Schemas['JobDetail'];
export type StageResource = Schemas['StageResource'];
export type BlocklistResource = Schemas['BlocklistResource'];
export type CostSummary = Schemas['CostSummary'];
export type LedgerEntry = Schemas['LedgerEntry'];
export type JobBulkResult = Schemas['JobBulkResult'];
export type BulkAction = Schemas['JobBulkRequest']['action'];
export type { Page };

export const ACTIVE_STATUSES = ['queued', 'running', 'paused'];
export const isActive = (status: string) => ACTIVE_STATUSES.includes(status);

/** Pauses that only a resume with `overrideBudget` lifts (01-architecture.md §4.10). */
export const needsOverride = (job: Pick<JobSummary, 'status' | 'pauseReason'>) =>
  job.status === 'paused' && (job.pauseReason === 'budget_job' || job.pauseReason === 'price_unknown');

/** High / Normal / Low (02-contracts.md §8.1 `Priority`), ascending. */
export const PRIORITY_LEVELS = [-10, 0, 10] as const;
export const priorityName = (p: number) => ({ '-10': 'low', '0': 'normal', '10': 'high' })[String(p)];
export const priorityUp = (p: number) => PRIORITY_LEVELS.find((level) => level > p);
export const priorityDown = (p: number) => [...PRIORITY_LEVELS].reverse().find((level) => level < p);

export type JobAction =
  | 'pause'
  | 'resume'
  | 'resumeOverride'
  | 'cancel'
  | 'retry'
  | 'retryFromScratch'
  | 'priority'
  | 'blocklist'
  | 'remove';

/** What the state machine allows for a job (01-architecture.md §4.2); priority is offered separately. */
export function availableActions(job: JobSummary): JobAction[] {
  const blocklist: JobAction[] = job.videoPath ? ['blocklist'] : [];
  switch (job.status) {
    case 'queued':
    case 'running':
      return ['pause', 'cancel'];
    case 'paused':
      return needsOverride(job) ? ['resumeOverride', 'resume', 'cancel'] : ['resume', 'cancel'];
    case 'failed':
    case 'cancelled':
      return ['retry', 'retryFromScratch', ...blocklist, 'remove'];
    default:
      return [...blocklist, 'remove'];
  }
}

export const durationMs = (job: Pick<JobSummary, 'startedAt' | 'finishedAt'>) =>
  job.startedAt && job.finishedAt ? new Date(job.finishedAt).getTime() - new Date(job.startedAt).getTime() : null;

// --- queries ---

export function useJobPage(path: '/queue' | '/history', params: QueryParams) {
  return useQuery({
    queryKey: path === '/queue' ? keys.queue(params) : keys.history(params),
    queryFn: ({ signal }) => api.get<Page<JobSummary>>(path, params, signal),
    placeholderData: keepPreviousData,
  });
}

export function useCostSummary() {
  return useQuery({
    queryKey: keys.costsSummary(),
    queryFn: ({ signal }) => api.get<CostSummary>('/costs/summary', undefined, signal),
  });
}

export function useLedger(params: QueryParams, enabled = true) {
  return useQuery({
    queryKey: keys.costsLedger(params),
    queryFn: ({ signal }) => api.get<Page<LedgerEntry>>('/costs/ledger', params, signal),
    placeholderData: keepPreviousData,
    enabled,
  });
}

export function useBlocklist(params: QueryParams) {
  return useQuery({
    queryKey: keys.blocklist(params),
    queryFn: ({ signal }) => api.get<Page<BlocklistResource>>('/blocklist', params, signal),
    placeholderData: keepPreviousData,
  });
}

export function useJob(id: number | null) {
  return useQuery({
    queryKey: keys.job(id ?? 0),
    queryFn: ({ signal }) => api.get<JobDetail>(`/jobs/${id}`, undefined, signal),
    enabled: id !== null,
  });
}

// --- cache patches (03-ui.md §8) ---

type JobPage = Page<JobSummary> | undefined;

const jobPageKeys = [keys.queue(), keys.history()];

/** Status of a job as the cached queue/history pages know it. */
export function cachedStatus(queryClient: QueryClient, id: number): string | undefined {
  for (const queryKey of jobPageKeys) {
    for (const [, page] of queryClient.getQueriesData<Page<JobSummary>>({ queryKey })) {
      const row = page?.records?.find((r) => r.id === id);
      if (row) return row.status;
    }
  }
  return queryClient.getQueryData<JobDetail>(keys.job(id))?.status;
}

/** Puts the server's latest `JobSummary` into every cached page and the job detail. */
export function replaceJob(queryClient: QueryClient, job: JobSummary): void {
  const patch = (page: JobPage): JobPage =>
    page?.records?.some((r) => r.id === job.id) ? { ...page, records: page.records.map((r) => (r.id === job.id ? job : r)) } : page;
  for (const queryKey of jobPageKeys) queryClient.setQueriesData<Page<JobSummary>>({ queryKey }, patch);
  queryClient.setQueryData<JobDetail>(keys.job(job.id), (detail) => detail && { ...detail, ...job });
}

/** Drops a removed job from cached pages. */
export function dropJob(queryClient: QueryClient, id: number): void {
  const patch = (page: JobPage): JobPage =>
    page?.records?.some((r) => r.id === id)
      ? { ...page, totalRecords: page.totalRecords - 1, records: page.records.filter((r) => r.id !== id) }
      : page;
  for (const queryKey of jobPageKeys) queryClient.setQueriesData<Page<JobSummary>>({ queryKey }, patch);
  queryClient.removeQueries({ queryKey: keys.job(id) });
}

/**
 * Latest `job.progress` per job, for the queue's "batch 3/8" (JobSummary has no batch counters).
 * Written by the event handler; read when the row re-renders after the cache patch of the same frame.
 */
const latest = new Map<number, JobProgress>();
export const rememberProgress = (p: JobProgress) => latest.set(p.jobId, p);
export const latestProgress = (id: number) => latest.get(id);
export const forgetProgress = (id: number) => latest.delete(id);

/** Jobs this tab started (retry here, generate dialogs): their completion gets a toast (03-ui.md §8). */
const startedHere = new Set<number>();
export const trackJob = (id: number) => startedHere.add(id);
export const untrackJob = (id: number) => startedHere.delete(id);
