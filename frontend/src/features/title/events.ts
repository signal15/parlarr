import type { JobProgress } from '../../api/shell-types';
import { invalidateSoon, type EventHandlers } from '../../api/ws';
import type { MediaFileDetail } from './data';

/**
 * Title detail's WebSocket handlers (03-ui.md §5.4 "Live"): a new job appears in the file's
 * progress strip, and `job.progress` moves it without a refetch. Finished jobs refetch through
 * Activity's handlers (`mediafiles`, `movies`, `series`).
 */
export const handlers: EventHandlers = {
  'job.created': (_, queryClient) => {
    for (const key of ['mediafiles', 'movies', 'series']) invalidateSoon(queryClient, [key]);
  },
  'job.progress': (data, queryClient) => {
    const p = data as unknown as JobProgress;
    queryClient.setQueriesData<MediaFileDetail>({ queryKey: ['mediafiles'] }, (detail) =>
      detail?.jobs?.some((j) => j.id === p.jobId)
        ? {
            ...detail,
            jobs: detail.jobs.map((j) =>
              j.id === p.jobId
                ? { ...j, status: p.status, progress: p.overall, currentStage: p.stage, progressMessage: p.message, etaSeconds: p.etaSeconds, costUsd: p.costUsd }
                : j,
            ),
          }
        : detail,
    );
  },
};
