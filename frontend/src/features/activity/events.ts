import { notifications } from '@mantine/notifications';
import type { QueryClient } from '@tanstack/react-query';
import { keys } from '../../api/keys';
import type { JobProgress } from '../../api/shell-types';
import { invalidateSoon, type EventHandler, type EventHandlers } from '../../api/ws';
import i18n from '../../i18n';
import { showBudgetBanner, type BudgetCapReached } from './budgetBanner';
import {
  cachedStatus,
  forgetProgress,
  isActive,
  latestProgress,
  rememberProgress,
  replaceJob,
  untrackJob,
  type CostSummary,
  type JobDetail,
  type JobSummary,
  type Page,
} from './data';

interface CostUpdated {
  jobId: number | null;
  jobCostUsd: number | null;
  todayUsd: number;
  monthUsd: number;
}

/** What a finished generate job changes elsewhere (title pages, outputs, recommendations). */
const GENERATE_KEYS = ['outputs', 'cuesets', 'mediafiles', 'movies', 'series', 'recommendations'];

function jobUpdated(data: Record<string, unknown>, queryClient: QueryClient): JobSummary {
  const { job } = data as unknown as { job: JobSummary };
  const before = cachedStatus(queryClient, job.id);
  replaceJob(queryClient, job);
  // Stale batch counters must not show on a retried or finished job; this also bounds the map.
  if (job.status !== 'running' || latestProgress(job.id)?.stage !== job.currentStage) forgetProgress(job.id);
  invalidateSoon(queryClient, keys.job(job.id));
  const entersOrLeaves = before === undefined ? isActive(job.status) : isActive(before) !== isActive(job.status);
  if (entersOrLeaves) invalidateSoon(queryClient, keys.queue());
  return job;
}

const jobFinished: EventHandler = (data, queryClient) => {
  const job = jobUpdated(data, queryClient);
  invalidateSoon(queryClient, keys.history());
  invalidateSoon(queryClient, ['costs']);
  if (job.type === 'generate') for (const key of GENERATE_KEYS) invalidateSoon(queryClient, [key]);
  if (untrackJob(job.id)) {
    notifications.show({
      color: job.status === 'failed' ? 'red' : undefined,
      title: i18n.t(`activity:toast.finished.${job.status}`, { defaultValue: job.status }),
      message: job.title,
    });
  }
};

/** Marks stages before the reported one as done once the job moves on (stage boundaries only). */
function completeEarlierStages(queryClient: QueryClient, p: JobProgress) {
  queryClient.setQueryData<JobDetail>(keys.job(p.jobId), (job) => {
    const current = job?.stages.find((s) => s.stage === p.stage);
    if (!job || !current || !job.stages.some((s) => s.position < current.position && s.status === 'running')) return undefined;
    return {
      ...job,
      stages: job.stages.map((s) => (s.position < current.position && s.status === 'running' ? { ...s, status: 'completed', progress: 1 } : s)),
    };
  });
}

/**
 * Activity's WebSocket handlers (03-ui.md §8). `job.progress` is patched into the queue and job
 * detail by `api/ws.ts` once per frame and never refetches; this adds the batch counters and stage
 * boundaries. Everything else replaces cached rows or invalidates (debounced) what changed.
 */
export const handlers: EventHandlers = {
  'job.created': (_, queryClient) => invalidateSoon(queryClient, keys.queue()),
  'job.updated': jobUpdated,
  'job.progress': (data, queryClient) => {
    const p = data as unknown as JobProgress;
    rememberProgress(p);
    completeEarlierStages(queryClient, p);
  },
  'job.completed': jobFinished,
  'job.failed': jobFinished,
  'job.cancelled': jobFinished,
  'cost.updated': (data, queryClient) => {
    const c = data as unknown as CostUpdated;
    queryClient.setQueryData<CostSummary>(keys.costsSummary(), (s) => s && { ...s, todayUsd: c.todayUsd, monthUsd: c.monthUsd });
    const { jobId, jobCostUsd } = c;
    if (jobId === null || jobCostUsd === null) return;
    queryClient.setQueriesData<Page<JobSummary>>({ queryKey: keys.queue() }, (page) =>
      page?.records?.some((r) => r.id === jobId)
        ? { ...page, records: page.records.map((r) => (r.id === jobId ? { ...r, costUsd: jobCostUsd } : r)) }
        : page,
    );
    queryClient.setQueryData<JobDetail>(keys.job(jobId), (job) => job && { ...job, costUsd: jobCostUsd });
  },
  'budget.cap_reached': (data, queryClient) => {
    showBudgetBanner(data as unknown as BudgetCapReached);
    invalidateSoon(queryClient, keys.queue());
    // The banner's spent total is newer than the cost strip's: refetch the summary too.
    invalidateSoon(queryClient, ['costs']);
  },
};
