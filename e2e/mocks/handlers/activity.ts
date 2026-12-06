import { errorReply, type HandlerSet, type MockContext, type MockReply, type MockRequest } from '../api';
import {
  blocklist,
  costSummary,
  historyJobs,
  jobDetail,
  laneJobs,
  ledger,
  queueJobs,
  type BlocklistResource,
  type CostSummary,
  type JobSummary,
} from '../fixtures/activity';

/** What the Activity mocks serve; actions change it, so the page shows the returned state. */
export interface ActivityState {
  jobs: JobSummary[];
  blocklist: BlocklistResource[];
  summary: CostSummary;
  nextBlocklistId: number;
}

/** The handlers' state; specs read it through the handle (`activityState(api)`) after it exists. */
export function activityState(context: Pick<MockContext, 'store'> & Partial<Pick<MockContext, 'state'>>): ActivityState {
  const empty = context.state === 'empty';
  context.store.activity ??= {
    jobs: empty ? [] : [...queueJobs(), ...laneJobs(), ...historyJobs()],
    blocklist: empty ? [] : blocklist(),
    summary: empty ? { ...costSummary(), todayUsd: 0, monthUsd: 0, totalUsd: 0, byModel: [], unknownPriceCalls: 0 } : costSummary(),
    nextBlocklistId: 10,
  } satisfies ActivityState;
  return context.store.activity as ActivityState;
}

const ACTIVE = ['queued', 'running', 'paused'];
const TERMINAL = ['completed', 'failed', 'cancelled'];

function paged<T>({ url }: MockRequest, records: T[]): MockReply {
  const page = Number(url.searchParams.get('page') ?? 1);
  const pageSize = Number(url.searchParams.get('pageSize') ?? 50);
  return { body: { page, pageSize, totalRecords: records.length, records: records.slice((page - 1) * pageSize, page * pageSize) } };
}

/**
 * Activity routes (C§13.1) for the screen specs: queue, history, jobs and their actions, bulk,
 * blocklist and costs. `error` answers every read with a 500, `loading` never answers.
 */
export const activity: HandlerSet = (context) => {
  const s = () => activityState(context);
  const read = (reply: (request: MockRequest) => MockReply) => (request: MockRequest): MockReply =>
    context.state === 'error' ? errorReply() : context.state === 'loading' ? 'never' : reply(request);
  const find = (id: string) => s().jobs.find((j) => j.id === Number(id));
  const update = (id: string, patch: Partial<JobSummary>): MockReply => {
    const job = find(id);
    if (!job) return errorReply(404, 'not_found', `job ${id} not found`);
    Object.assign(job, patch);
    return { body: job };
  };

  return [
    {
      method: 'GET',
      path: '/api/v1/queue',
      reply: read((request) => {
        const lane = request.url.searchParams.get('lane') ?? 'media';
        const statuses = request.url.searchParams.getAll('status');
        const rows = s()
          .jobs.filter((j) => j.lane === lane && (statuses.length ? statuses : ACTIVE).includes(j.status))
          .sort((a, b) => b.priority - a.priority || a.id - b.id);
        return paged(request, rows);
      }),
    },
    {
      method: 'GET',
      path: '/api/v1/history',
      reply: read((request) => {
        const statuses = request.url.searchParams.getAll('status');
        const type = request.url.searchParams.get('type');
        const since = request.url.searchParams.get('since');
        const rows = s()
          .jobs.filter((j) => (statuses.length ? statuses : TERMINAL).includes(j.status))
          .filter((j) => !type || j.type === type)
          .filter((j) => !since || (j.finishedAt ?? '') >= since)
          .sort((a, b) => (b.finishedAt ?? '').localeCompare(a.finishedAt ?? ''));
        return paged(request, rows);
      }),
    },
    {
      method: 'GET',
      path: '/api/v1/jobs/:id',
      reply: read(({ params }) => {
        const job = find(params.id);
        return job ? { body: jobDetail(job) } : errorReply(404, 'not_found', `job ${params.id} not found`);
      }),
    },
    { method: 'POST', path: '/api/v1/jobs/:id/pause', reply: ({ params }) => update(params.id, { status: 'paused', pauseReason: 'user', etaSeconds: null }) },
    { method: 'POST', path: '/api/v1/jobs/:id/resume', reply: ({ params }) => update(params.id, { status: 'queued', pauseReason: null }) },
    { method: 'POST', path: '/api/v1/jobs/:id/cancel', reply: ({ params }) => update(params.id, { status: 'cancelled', finishedAt: '2026-01-15T12:00:00Z' }) },
    {
      method: 'POST',
      path: '/api/v1/jobs/:id/retry',
      reply: ({ params }) => update(params.id, { status: 'queued', attempt: 0, errorCode: null, errorMessage: null, finishedAt: null }),
    },
    {
      method: 'PUT',
      path: '/api/v1/jobs/:id/priority',
      reply: ({ params, body }) => update(params.id, { priority: (body as { priority: number }).priority }),
    },
    {
      method: 'DELETE',
      path: '/api/v1/jobs/:id',
      reply: ({ params }) => {
        s().jobs = s().jobs.filter((j) => j.id !== Number(params.id));
        return { status: 204 };
      },
    },
    {
      method: 'POST',
      path: '/api/v1/jobs/bulk',
      reply: ({ body }) => {
        const { ids, action } = body as { ids: number[]; action: string };
        const succeeded: number[] = [];
        const failed: { id: number; code: string; message: string }[] = [];
        for (const id of ids) {
          const job = s().jobs.find((j) => j.id === id);
          if (!job) failed.push({ id, code: 'not_found', message: `job ${id} not found` });
          else if (action === 'blocklist' && !job.videoPath) failed.push({ id, code: 'bad_request', message: `job ${id} has no video file to blocklist` });
          else {
            if (action === 'cancel') Object.assign(job, { status: 'cancelled' });
            if (action === 'retry') Object.assign(job, { status: 'queued', attempt: 0 });
            if (action === 'remove') s().jobs = s().jobs.filter((j) => j.id !== id);
            succeeded.push(id);
          }
        }
        return { body: { succeeded, failed } };
      },
    },
    { method: 'GET', path: '/api/v1/blocklist', reply: read((request) => paged(request, s().blocklist)) },
    {
      method: 'POST',
      path: '/api/v1/blocklist',
      reply: ({ body }) => {
        const b = body as { videoPath?: string; jobId?: number; language?: string | null; reason: string };
        const job = b.jobId ? s().jobs.find((j) => j.id === b.jobId) : undefined;
        const videoPath = job?.videoPath ?? b.videoPath ?? '';
        if (!videoPath.startsWith('/media/')) return errorReply(422, 'path_not_allowed', 'path is outside the library roots');
        const entry: BlocklistResource = {
          id: s().nextBlocklistId++,
          videoPath,
          language: job?.language ?? b.language ?? null,
          jobId: b.jobId ?? null,
          reason: b.reason,
          createdAt: '2026-01-15T12:00:00Z',
        };
        s().blocklist.unshift(entry);
        return { status: 201, body: entry };
      },
    },
    {
      method: 'DELETE',
      path: '/api/v1/blocklist/:id',
      reply: ({ params }) => {
        s().blocklist = s().blocklist.filter((b) => b.id !== Number(params.id));
        return { status: 204 };
      },
    },
    { method: 'GET', path: '/api/v1/costs/summary', reply: read(() => ({ body: s().summary })) },
    {
      method: 'GET',
      path: '/api/v1/costs/ledger',
      reply: read((request) => {
        const jobId = request.url.searchParams.get('jobId');
        const rows = context.state === 'empty' ? [] : ledger().filter((e) => !jobId || e.jobId === Number(jobId));
        return paged(request, rows);
      }),
    },
  ];
};
