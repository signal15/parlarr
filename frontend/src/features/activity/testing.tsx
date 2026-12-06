import type { ReactElement } from 'react';
import { connectSocket } from '../../api/ws';
import { JobDrawer } from '../../components/JobDrawer';
import { FakeWebSocket, json, renderRoutes, testQueryClient } from '../../test/utils';
import type { CostSummary, JobDetail, JobSummary, LedgerEntry, Page } from './data';
import { handlers } from './events';

/** Invented jobs for the Activity tests (D18: no real titles or paths). */
export function job(overrides: Partial<JobSummary> = {}): JobSummary {
  const id = overrides.id ?? 1;
  return {
    id,
    type: 'generate',
    lane: 'media',
    status: 'running',
    priority: 0,
    title: `Invented Film ${id} (2024)`,
    videoPath: `/media/movies/Invented Film ${id}/Invented Film ${id}.mkv`,
    language: 'fr',
    requestedBy: 'ui',
    attempt: 1,
    maxAttempts: 3,
    currentStage: 'translate',
    progress: 0.4,
    progressMessage: null,
    etaSeconds: 300,
    pauseReason: null,
    errorCode: null,
    errorMessage: null,
    costUsd: 0.12,
    inputTokens: 1200,
    outputTokens: 800,
    cachedTokens: 0,
    createdAt: '2026-01-15T11:00:00Z',
    startedAt: '2026-01-15T11:05:00Z',
    finishedAt: null,
    notBefore: null,
    ...overrides,
  };
}

export function detail(overrides: Partial<JobDetail> = {}): JobDetail {
  return {
    ...job(overrides),
    payload: { videoPath: '/media/movies/Invented Film 1/Invented Film 1.mkv', titleKind: 'movie', titleId: 4 },
    stages: [],
    batches: {},
    warnings: [],
    result: null,
    ...overrides,
  };
}

export const page = <T,>(records: T[], totalRecords = records.length): Page<T> => ({ page: 1, pageSize: 50, totalRecords, records });

export function costSummary(overrides: Partial<CostSummary> = {}): CostSummary {
  return {
    todayUsd: 3.2,
    monthUsd: 41.5,
    totalUsd: 128.75,
    dailyLimitUsd: 25,
    monthlyLimitUsd: 200,
    jobLimitUsd: 5,
    byModel: [{ provider: 'anthropic', model: 'claude-test-model', costUsd: 38.1, inputTokens: 2_400_000, outputTokens: 610_000 }],
    unknownPriceCalls: 0,
    ...overrides,
  };
}

export function ledgerEntry(overrides: Partial<LedgerEntry> = {}): LedgerEntry {
  return {
    id: 1,
    jobId: 1,
    task: 'translation',
    provider: 'anthropic',
    model: 'claude-test-model',
    inputTokens: 5200,
    outputTokens: 2100,
    cachedInputTokens: 1000,
    cacheWriteTokens: 0,
    audioMs: 0,
    costUsd: 0.034,
    createdAt: '2026-01-15T11:30:00Z',
    ...overrides,
  };
}

export const summaryRoute = () => json(costSummary());

/** JSON body of the first recorded request whose path ends with `path` (and has `method`, if given). */
export function sentBody(calls: Request[], path: string, method?: string): Promise<unknown> {
  const call = calls.find((c) => new URL(c.url).pathname.endsWith(path) && (!method || c.method === method));
  if (!call) throw new Error(`no request to ${path}`);
  return call.clone().json();
}

/** Query string of the latest request to `path`. */
export function lastQuery(calls: Request[], path: string): URLSearchParams {
  const call = calls.filter((c) => new URL(c.url).pathname.endsWith(path)).at(-1);
  if (!call) throw new Error(`no request to ${path}`);
  return new URL(call.url).searchParams;
}

/**
 * Renders one Activity page (plus the job drawer) at `path`, with the real socket client wired to
 * Activity's handlers through a fake WebSocket, so tests push events the way the server does.
 */
export function renderActivity(element: ReactElement, path: string) {
  const queryClient = testQueryClient();
  const route = new URL(path, 'http://x').pathname;
  const view = renderRoutes(
    [
      {
        path: route,
        element: (
          <>
            {element}
            <JobDrawer />
          </>
        ),
      },
    ],
    { path, queryClient },
  );
  return view;
}

/** Opens the event socket for `queryClient` (call after stubbing WebSocket with FakeWebSocket). */
export function openSocket(queryClient: ReturnType<typeof testQueryClient>) {
  const close = connectSocket({ queryClient, url: () => 'ws://test/api/v1/ws', handlers: [handlers] });
  FakeWebSocket.last.open();
  return { socket: FakeWebSocket.last, close };
}
