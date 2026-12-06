import { QueryClientProvider } from '@tanstack/react-query';
import { act, renderHook } from '@testing-library/react';
import { createElement, type ReactNode } from 'react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { apiError, FakeWebSocket, json, mockApi, testQueryClient } from '../test/utils';
import { browser, loadSession } from './client';
import { keys } from './keys';
import type { JobDetail, JobSummary, Page } from './shell-types';
import { BACKOFF_SECONDS, connectSocket, invalidateSoon, PING_INTERVAL_MS, socketUrl, useLiveUpdates, type SocketStatus } from './ws';

const job = (id: number, extra: Partial<JobSummary> = {}) => ({ id, progress: 0, currentStage: null, costUsd: 0, ...extra }) as JobSummary;

describe('connectSocket', () => {
  beforeEach(() => {
    vi.useFakeTimers();
    vi.stubGlobal('WebSocket', FakeWebSocket);
    FakeWebSocket.instances = [];
  });
  afterEach(() => {
    vi.useRealTimers();
    vi.unstubAllGlobals();
  });

  const start = (handlers = {}) => {
    const queryClient = testQueryClient();
    const statuses: SocketStatus[] = [];
    const close = connectSocket({ queryClient, url: () => 'ws://test/api/v1/ws?apikey=k', handlers: [handlers], onStatus: (s) => statuses.push(s) });
    return { queryClient, statuses, close };
  };

  it('reconnects with backoff 1, 2, 4, 8, 16, 30, 30 s', () => {
    const { statuses } = start();
    const delays: number[] = [];
    for (let i = 0; i < 7; i++) {
      const before = FakeWebSocket.instances.length;
      FakeWebSocket.last.drop();
      const retry = statuses[statuses.length - 1];
      expect(retry.state).toBe('closed');
      delays.push((retry.retryAt ?? 0) - Date.now());
      vi.advanceTimersByTime((retry.retryAt ?? 0) - Date.now());
      expect(FakeWebSocket.instances.length).toBe(before + 1);
    }
    expect(delays).toEqual([...BACKOFF_SECONDS, 30].map((s) => s * 1000));
  });

  it('resets the backoff after a successful connection', () => {
    const { statuses } = start();
    FakeWebSocket.last.drop();
    vi.advanceTimersByTime(1000);
    FakeWebSocket.last.drop();
    vi.advanceTimersByTime(2000);
    FakeWebSocket.last.open();
    FakeWebSocket.last.drop();
    expect((statuses[statuses.length - 1].retryAt ?? 0) - Date.now()).toBe(1000);
  });

  it('invalidates every query on reconnect (hello after the first) and on resync', () => {
    const { queryClient } = start();
    const invalidate = vi.spyOn(queryClient, 'invalidateQueries');
    FakeWebSocket.last.open();
    FakeWebSocket.last.message('hello', { version: '1' });
    expect(invalidate).not.toHaveBeenCalled();
    FakeWebSocket.last.drop();
    vi.advanceTimersByTime(1000);
    FakeWebSocket.last.open();
    FakeWebSocket.last.message('hello', { version: '1' });
    expect(invalidate).toHaveBeenCalledTimes(1);
    expect(invalidate).toHaveBeenLastCalledWith();
    FakeWebSocket.last.message('resync', { dropped: 12 });
    expect(invalidate).toHaveBeenCalledTimes(2);
  });

  it('pings every 30 s while open and stops when closed', () => {
    const { close } = start();
    const ws = FakeWebSocket.last;
    ws.open();
    vi.advanceTimersByTime(PING_INTERVAL_MS * 2);
    expect(ws.sent).toEqual(['{"type":"ping"}', '{"type":"ping"}']);
    close();
    expect(ws.closed).toBe(true);
    vi.advanceTimersByTime(PING_INTERVAL_MS);
    expect(ws.sent).toHaveLength(2);
  });

  it('stops reconnecting after close()', () => {
    const { close } = start();
    const ws = FakeWebSocket.last;
    close();
    ws.drop();
    vi.advanceTimersByTime(60_000);
    expect(FakeWebSocket.instances).toHaveLength(1);
  });

  it('patches job.progress into cached queue rows and the job detail, once per frame', () => {
    const { queryClient } = start();
    const page: Page<JobSummary> = { page: 1, pageSize: 50, totalRecords: 2, records: [job(1), job(2)] };
    queryClient.setQueryData(keys.queue({ page: 1 }), page);
    queryClient.setQueryData<JobDetail>(keys.job(1), {
      ...job(1),
      payload: {},
      stages: [{ stage: 'translate', position: 4, status: 'pending', progress: 0, message: null, attempt: 1, error: null, startedAt: null, finishedAt: null, data: null }],
      batches: {},
      warnings: [],
      result: null,
    });
    const setQueries = vi.spyOn(queryClient, 'setQueriesData');
    const progress = (overall: number, done: number) => ({
      jobId: 1, status: 'running', stage: 'translate', stageIndex: 4, stageCount: 8, stageProgress: done / 8, overall, message: 'Translating', done, total: 8, etaSeconds: 90, costUsd: 0.12,
    });
    FakeWebSocket.last.message('job.progress', progress(0.4, 2));
    FakeWebSocket.last.message('job.progress', progress(0.5, 3));
    expect(setQueries).not.toHaveBeenCalled();
    vi.advanceTimersByTime(20);
    expect(setQueries).toHaveBeenCalledTimes(1);
    const rows = queryClient.getQueryData<Page<JobSummary>>(keys.queue({ page: 1 }))?.records;
    expect(rows?.[0]).toMatchObject({ progress: 0.5, currentStage: 'translate', progressMessage: 'Translating', etaSeconds: 90, costUsd: 0.12 });
    expect(rows?.[1]).toEqual(job(2));
    const detail = queryClient.getQueryData<JobDetail>(keys.job(1));
    expect(detail?.stages[0]).toMatchObject({ status: 'running', progress: 3 / 8 });
    expect(detail?.batches.translate).toEqual({ total: 8, completed: 3, failed: 0 });
  });

  it('dispatches events to feature handlers', () => {
    const handler = vi.fn();
    const { queryClient } = start({ 'job.created': handler });
    FakeWebSocket.last.message('job.created', { job: { id: 5 } });
    expect(handler).toHaveBeenCalledWith({ job: { id: 5 } }, queryClient);
  });

  it('ignores frames that are not JSON', () => {
    start();
    expect(() => FakeWebSocket.last.onmessage?.({ data: 'not json' })).not.toThrow();
  });

  it('close code 4403 goes to setup', () => {
    const assign = vi.spyOn(browser, 'assign').mockImplementation(() => undefined);
    start();
    FakeWebSocket.last.drop(4403);
    expect(assign).toHaveBeenCalledWith('/setup/account');
    vi.advanceTimersByTime(60_000);
    expect(FakeWebSocket.instances).toHaveLength(1);
  });

  it('close code 4401 refetches the key, then reconnects', async () => {
    mockApi({
      'GET /initialize.json': json({ apiKey: 'n'.repeat(32), urlBase: '', version: '1', instanceName: 'P', theme: 'dark', authMethod: 'forms', setupWizardCompleted: true }),
    });
    start();
    FakeWebSocket.last.drop(4401);
    await vi.waitFor(() => expect(globalThis.fetch).toHaveBeenCalledTimes(1));
    await vi.advanceTimersByTimeAsync(1000);
    expect(FakeWebSocket.instances).toHaveLength(2);
  });

  it.each([
    ['a 5xx', () => apiError(502, 'bad_gateway')],
    ['a network error', () => {
      throw new TypeError('Failed to fetch');
    }],
  ])('close code 4401 with %s from initialize.json reports closed and reconnects with backoff', async (_, handler) => {
    mockApi({ 'GET /initialize.json': handler });
    const { statuses } = start();
    FakeWebSocket.last.open();
    FakeWebSocket.last.drop(4401);
    expect(statuses[statuses.length - 1]).toMatchObject({ state: 'closed', retryAt: null });
    await vi.waitFor(() => expect(statuses[statuses.length - 1].retryAt).not.toBeNull());
    expect(statuses[statuses.length - 1].state).toBe('closed');
    await vi.advanceTimersByTimeAsync(1000);
    expect(FakeWebSocket.instances).toHaveLength(2);
  });

  it('close code 4401 with a 401 from initialize.json goes to login and does not reconnect', async () => {
    const assign = vi.spyOn(browser, 'assign').mockImplementation(() => undefined);
    mockApi({ 'GET /initialize.json': apiError(401, 'unauthorized') });
    start();
    FakeWebSocket.last.drop(4401);
    await vi.waitFor(() => expect(assign).toHaveBeenCalledWith(expect.stringMatching(/^\/login\?returnUrl=/)));
    await vi.advanceTimersByTimeAsync(60_000);
    expect(FakeWebSocket.instances).toHaveLength(1);
  });
});

describe('invalidateSoon', () => {
  it('coalesces a burst into one invalidation per key', () => {
    vi.useFakeTimers();
    const queryClient = testQueryClient();
    const invalidate = vi.spyOn(queryClient, 'invalidateQueries');
    for (let i = 0; i < 5; i++) invalidateSoon(queryClient, ['movies']);
    invalidateSoon(queryClient, ['series']);
    vi.advanceTimersByTime(250);
    expect(invalidate).toHaveBeenCalledTimes(2);
    vi.useRealTimers();
  });
});

describe('socketUrl', () => {
  it('uses ws:, the URL base and the key in the apikey query', async () => {
    document.querySelector('base')?.setAttribute('href', '/parlarr/');
    mockApi({
      'GET /parlarr/initialize.json': json({ apiKey: 'b'.repeat(32), urlBase: '/parlarr', version: '1', instanceName: 'P', theme: 'dark', authMethod: 'forms', setupWizardCompleted: true }),
    });
    await loadSession();
    expect(socketUrl()).toBe(`ws://${window.location.host}/parlarr/api/v1/ws?apikey=${'b'.repeat(32)}`);
  });
});

describe('useLiveUpdates', () => {
  beforeEach(() => {
    vi.stubGlobal('WebSocket', FakeWebSocket);
    FakeWebSocket.instances = [];
  });
  afterEach(() => vi.unstubAllGlobals());

  const wrapper = ({ children }: { children: ReactNode }) => createElement(QueryClientProvider, { client: testQueryClient() }, children);

  it('tracks connection state, library sync and shutdown, and reloads on a new version', () => {
    const reload = vi.spyOn(browser, 'reload').mockImplementation(() => undefined);
    const { result } = renderHook(() => useLiveUpdates(), { wrapper });
    const ws = FakeWebSocket.last;
    act(() => ws.open());
    expect(result.current.status.state).toBe('open');
    act(() => ws.message('hello', { version: '1.0.0' }));
    act(() => ws.message('library.sync_started', { full: false }));
    expect(result.current.syncing).toBe(true);
    act(() => ws.message('library.sync_finished', { added: 1 }));
    expect(result.current.syncing).toBe(false);
    act(() => ws.message('system.shutdown', { restart: true }));
    expect(result.current.shutdown).toEqual({ restart: true });
    act(() => ws.drop());
    expect(result.current.status.state).toBe('closed');
    expect(result.current.status.closedAt).not.toBeNull();
    act(() => ws.message('hello', { version: '1.0.0' }));
    expect(result.current.shutdown).toBeNull();
    expect(reload).not.toHaveBeenCalled();
    act(() => ws.message('hello', { version: '1.1.0' }));
    expect(reload).toHaveBeenCalled();
  });

  it('clears the sync indicator on the hello after a reconnect (sync_finished was lost)', () => {
    const { result } = renderHook(() => useLiveUpdates(), { wrapper });
    const ws = FakeWebSocket.last;
    act(() => ws.open());
    act(() => ws.message('hello', { version: '1.0.0' }));
    act(() => ws.message('library.sync_started', { full: true }));
    expect(result.current.syncing).toBe(true);
    act(() => ws.drop());
    act(() => ws.message('hello', { version: '1.0.0' }));
    expect(result.current.syncing).toBe(false);
  });
});
