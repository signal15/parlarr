import { useQueryClient, type QueryClient, type QueryKey } from '@tanstack/react-query';
import { useEffect, useState } from 'react';
import { ApiError, browser, getApiKey, getUrlBase, refreshSession } from './client';
import { keys } from './keys';
import type { JobDetail, JobProgress, JobSummary, Page, WsMessage } from './shell-types';

/** Server → client message types (02-contracts.md §9 and §14). */
export type EventType =
  | 'hello'
  | 'resync'
  | 'job.created'
  | 'job.updated'
  | 'job.progress'
  | 'job.completed'
  | 'job.failed'
  | 'job.cancelled'
  | 'cost.updated'
  | 'budget.cap_reached'
  | 'task.started'
  | 'task.finished'
  | 'output.written'
  | 'output.deleted'
  | 'cueset.updated'
  | 'library.sync_started'
  | 'library.sync_finished'
  | 'library.item_changed'
  | 'media.imported'
  | 'recommendations.new'
  | 'settings.updated'
  | 'connections.changed'
  | 'system.shutdown';

export type EventHandler = (data: Record<string, unknown>, queryClient: QueryClient) => void;
/** What each `features/*\/events.ts` exports as `handlers` (03-ui.md §1, §8). */
export type EventHandlers = Partial<Record<EventType, EventHandler>>;

export const BACKOFF_SECONDS = [1, 2, 4, 8, 16, 30] as const;
export const PING_INTERVAL_MS = 30_000;
const INVALIDATE_DEBOUNCE_MS = 250;
const CLOSE_UNAUTHORIZED = 4401;
const CLOSE_SETUP_REQUIRED = 4403;

export interface SocketStatus {
  state: 'connecting' | 'open' | 'closed';
  /** When the connection was lost (ms epoch); null while open or before the first connect. */
  closedAt: number | null;
  /** When the next reconnect attempt starts (ms epoch). */
  retryAt: number | null;
}

export interface SocketOptions {
  queryClient: QueryClient;
  url: () => string;
  handlers?: EventHandlers[];
  onStatus?: (status: SocketStatus) => void;
  onMessage?: (message: WsMessage) => void;
}

export function socketUrl(): string {
  const scheme = window.location.protocol === 'https:' ? 'wss' : 'ws';
  const key = encodeURIComponent(getApiKey() ?? '');
  return `${scheme}://${window.location.host}${getUrlBase()}/api/v1/ws?apikey=${key}`;
}

const pendingInvalidations = new Map<string, ReturnType<typeof setTimeout>>();

/** Invalidates `queryKey` once per 250 ms burst (sync and bulk enqueue send many events). */
export function invalidateSoon(queryClient: QueryClient, queryKey: QueryKey): void {
  const id = JSON.stringify(queryKey);
  if (pendingInvalidations.has(id)) return;
  pendingInvalidations.set(
    id,
    setTimeout(() => {
      pendingInvalidations.delete(id);
      void queryClient.invalidateQueries({ queryKey });
    }, INVALIDATE_DEBOUNCE_MS),
  );
}

/** Applies one `job.progress` to cached queue pages and the job detail, without refetching. */
export function applyProgress(queryClient: QueryClient, p: JobProgress): void {
  const patch: Partial<JobSummary> = {
    status: p.status,
    currentStage: p.stage,
    progress: p.overall,
    progressMessage: p.message,
    etaSeconds: p.etaSeconds,
    costUsd: p.costUsd,
  };
  queryClient.setQueriesData<Page<JobSummary>>({ queryKey: keys.queue() }, (page) =>
    page?.records?.some((row) => row.id === p.jobId)
      ? { ...page, records: page.records.map((row) => (row.id === p.jobId ? { ...row, ...patch } : row)) }
      : page,
  );
  queryClient.setQueryData<JobDetail>(keys.job(p.jobId), (job) => {
    if (!job) return job;
    // The stage runs again: an earlier attempt's error no longer applies (issue #14).
    const stages = job.stages.map((s) =>
      s.stage === p.stage ? { ...s, status: 'running', progress: p.stageProgress, message: p.message, error: null } : s,
    );
    const batches =
      p.stage && p.total != null
        ? { ...job.batches, [p.stage]: { failed: job.batches[p.stage]?.failed ?? 0, total: p.total, completed: p.done ?? 0 } }
        : job.batches;
    return { ...job, ...patch, stages, batches };
  });
}

const nextFrame = (cb: () => void) =>
  typeof requestAnimationFrame === 'function' ? requestAnimationFrame(cb) : setTimeout(cb, 16);

/**
 * Opens the event socket and keeps it open: reconnect backoff 1, 2, 4, 8, 16, 30 s, a ping every
 * 30 s, every query invalidated on reconnect and on `resync`, `job.progress` patched into the cache
 * once per animation frame, close code 4401 → refetch the key, 4403 → setup. Returns `close()`.
 */
export function connectSocket(options: SocketOptions): () => void {
  const { queryClient, handlers = [] } = options;
  let socket: WebSocket | null = null;
  let attempt = 0;
  let hellos = 0;
  let stopped = false;
  let retryTimer: ReturnType<typeof setTimeout> | undefined;
  let pingTimer: ReturnType<typeof setInterval> | undefined;
  let closedAt: number | null = null;
  let progress = new Map<number, JobProgress>();
  let frameQueued = false;

  const flushProgress = () => {
    frameQueued = false;
    const batch = progress;
    progress = new Map();
    for (const p of batch.values()) applyProgress(queryClient, p);
  };

  const dispatch = (message: WsMessage) => {
    const { type, data } = message;
    if (type === 'hello' && ++hellos > 1) void queryClient.invalidateQueries();
    if (type === 'resync') void queryClient.invalidateQueries();
    if (type === 'job.progress') {
      const p = data as unknown as JobProgress;
      progress.set(p.jobId, p);
      if (!frameQueued) {
        frameQueued = true;
        nextFrame(flushProgress);
      }
    }
    for (const set of handlers) set[type as EventType]?.(data, queryClient);
    options.onMessage?.(message);
  };

  const scheduleReconnect = () => {
    const delay = BACKOFF_SECONDS[Math.min(attempt, BACKOFF_SECONDS.length - 1)] * 1000;
    attempt += 1;
    options.onStatus?.({ state: 'closed', closedAt, retryAt: Date.now() + delay });
    retryTimer = setTimeout(open, delay);
  };

  function open() {
    if (stopped) return;
    options.onStatus?.({ state: 'connecting', closedAt, retryAt: null });
    const ws = new WebSocket(options.url());
    socket = ws;
    ws.onopen = () => {
      attempt = 0;
      closedAt = null;
      options.onStatus?.({ state: 'open', closedAt: null, retryAt: null });
      pingTimer = setInterval(() => ws.send(JSON.stringify({ type: 'ping' })), PING_INTERVAL_MS);
    };
    ws.onmessage = (event: MessageEvent) => {
      let message: WsMessage;
      try {
        message = JSON.parse(String(event.data)) as WsMessage;
      } catch {
        return; // not one of ours
      }
      if (message && typeof message.type === 'string') dispatch({ type: message.type, data: message.data ?? {} });
    };
    ws.onclose = (event: CloseEvent) => {
      clearInterval(pingTimer);
      if (stopped || socket !== ws) return;
      closedAt ??= Date.now();
      if (event.code === CLOSE_SETUP_REQUIRED) {
        browser.assign(`${getUrlBase()}/setup/account`);
        return;
      }
      if (event.code === CLOSE_UNAUTHORIZED) {
        // The key changed (regenerated elsewhere): fetch the new one. A 401 there has already sent
        // the browser to the login page; any other failure (network, 5xx) retries with backoff.
        options.onStatus?.({ state: 'closed', closedAt, retryAt: null });
        refreshSession().then(scheduleReconnect, (error: unknown) => {
          if (!(error instanceof ApiError && error.status === 401)) scheduleReconnect();
        });
        return;
      }
      scheduleReconnect();
    };
  }

  open();
  return () => {
    stopped = true;
    clearTimeout(retryTimer);
    clearInterval(pingTimer);
    socket?.close();
  };
}

const featureHandlers: EventHandlers[] = Object.values(
  import.meta.glob<{ handlers: EventHandlers }>('../features/*/events.ts', { eager: true }),
).map((mod) => mod.handlers);

export interface LiveState {
  status: SocketStatus;
  /** A `library.sync_started` without its `library.sync_finished`. */
  syncing: boolean;
  /** Set by `system.shutdown`. */
  shutdown: { restart: boolean } | null;
}

/**
 * The shell's socket (the shell renders only after the API key is known). Reloads the page when
 * the server comes back from a restart with a different version (03-ui.md §3.6). Feature code
 * reacts to events through `features/*\/events.ts` handlers, not through this hook.
 */
export function useLiveUpdates(): LiveState {
  const queryClient = useQueryClient();
  const [state, setState] = useState<LiveState>({
    status: { state: 'connecting', closedAt: null, retryAt: null },
    syncing: false,
    shutdown: null,
  });

  useEffect(() => {
    let version: string | null = null;
    return connectSocket({
      queryClient,
      url: socketUrl,
      handlers: featureHandlers,
      onStatus: (status) => setState((s) => ({ ...s, status })),
      onMessage: (message) => {
        const { type, data } = message;
        if (type === 'hello') {
          const helloVersion = String(data.version ?? '');
          if (version !== null && helloVersion !== version) browser.reload();
          version = helloVersion;
          // A sync cut short by a restart or a dropped socket never sends sync_finished.
          setState((s) => ({ ...s, shutdown: null, syncing: false }));
        } else if (type === 'system.shutdown') {
          setState((s) => ({ ...s, shutdown: { restart: Boolean(data.restart) } }));
        } else if (type === 'library.sync_started' || type === 'library.sync_finished') {
          setState((s) => ({ ...s, syncing: type === 'library.sync_started' }));
        } else if (type === 'settings.updated' && data.section === 'ui') {
          invalidateSoon(queryClient, keys.settings('ui'));
        }
      },
    });
  }, [queryClient]);

  return state;
}
