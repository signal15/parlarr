import { errorReply, type HandlerSet, type MockContext, type MockHandle, type MockRoute } from '../api';
import {
  backups,
  healthChecks,
  logEntries,
  logFiles,
  notChecked,
  systemStatus,
  tasks,
  updateInfo,
  type BackupResource,
  type HealthCheck,
  type LogEntry,
  type SystemStatus,
  type TaskResource,
  type UpdateInfo,
} from '../fixtures/system';

/** What the System handlers serve; specs change it (`systemState(api).updateCheck = false`). */
export interface SystemState {
  status: SystemStatus;
  health: HealthCheck[];
  tasks: TaskResource[];
  logs: LogEntry[];
  backups: BackupResource[];
  updates: UpdateInfo;
  updateCheck: boolean;
  restarts: number;
}

export function systemState(target: Pick<MockContext, 'store'> | Pick<MockHandle, 'store'>, state: MockContext['state'] = 'default'): SystemState {
  const empty = state === 'empty';
  target.store.system ??= {
    status: systemStatus(),
    health: empty ? [] : healthChecks,
    tasks: tasks(),
    logs: empty ? [] : logEntries(),
    backups: empty ? [] : backups(),
    updates: empty ? notChecked : updateInfo(),
    updateCheck: true,
    restarts: 0,
  } satisfies SystemState;
  return target.store.system as SystemState;
}

const LEVELS = ['debug', 'info', 'warning', 'error', 'critical'];

/**
 * System pages (03-ui.md §5.12). Put this set before `base`, which also serves `system/status` and
 * `system/health`, so these replies win. `error` fails the page queries with a 500, `loading` never
 * answers them; mutations always work.
 */
export const system: HandlerSet = (context) => {
  const s = () => systemState(context, context.state);
  const read = (reply: MockRoute['reply']): MockRoute['reply'] => {
    if (context.state === 'error') return () => errorReply();
    if (context.state === 'loading') return () => 'never';
    return reply;
  };
  return [
    { method: 'GET', path: '/api/v1/system/status', reply: read(() => ({ body: s().status })) },
    { method: 'GET', path: '/api/v1/system/health', reply: read(() => ({ body: s().health })) },
    {
      method: 'POST',
      path: '/api/v1/system/restart',
      reply: () => {
        s().restarts += 1;
        return { status: 202, headers: { 'content-length': '0' } };
      },
    },
    { method: 'GET', path: '/api/v1/system/tasks', reply: read(() => ({ body: s().tasks })) },
    {
      method: 'PUT',
      path: '/api/v1/system/tasks/:name',
      reply: ({ params, body }) => {
        const update = body as Pick<TaskResource, 'intervalMinutes' | 'enabled'>;
        s().tasks = s().tasks.map((t) => (t.name === params.name ? { ...t, ...update } : t));
        return { body: s().tasks.find((t) => t.name === params.name) };
      },
    },
    {
      method: 'POST',
      path: '/api/v1/system/tasks/:name/run',
      reply: ({ params }) => {
        s().tasks = s().tasks.map((t) =>
          t.name === params.name ? { ...t, running: true, lastStatus: 'running', lastStartedAt: '2026-01-15T12:00:00Z', lastFinishedAt: null } : t,
        );
        return { body: { id: 57, created: true, status: 'queued' } };
      },
    },
    { method: 'GET', path: '/api/v1/system/logs', reply: read((request) => ({ body: filterLogs(s().logs, request.url.searchParams) })) },
    { method: 'GET', path: '/api/v1/system/logs/files', reply: read(() => ({ body: context.state === 'empty' ? [] : logFiles })) },
    { method: 'GET', path: '/api/v1/system/backups', reply: read(() => ({ body: s().backups })) },
    {
      method: 'POST',
      path: '/api/v1/system/backups',
      reply: () => {
        const created: BackupResource = { name: 'parlarr_backup_20260115_120000_manual.zip', size: 1_241_088, createdAt: '2026-01-15T12:00:00Z', kind: 'manual' };
        s().backups = [created, ...s().backups];
        return { body: created };
      },
    },
    {
      method: 'DELETE',
      path: '/api/v1/system/backups/:name',
      reply: ({ params }) => {
        s().backups = s().backups.filter((b) => b.name !== params.name);
        return { status: 204 };
      },
    },
    {
      method: 'POST',
      path: '/api/v1/system/backups/:name/restore',
      reply: () => ({ body: { restartRequired: true, message: 'The backup is staged; restart Parlarr to apply it.' } }),
    },
    {
      method: 'POST',
      path: '/api/v1/system/backups/upload',
      reply: () => ({ body: { restartRequired: true, message: 'The backup is staged; restart Parlarr to apply it.' } }),
    },
    { method: 'GET', path: '/api/v1/system/updates', reply: read(() => ({ body: s().updates })) },
    { method: 'GET', path: '/api/v1/settings/general', reply: () => ({ body: { updateCheck: s().updateCheck } }) },
  ];
};

function filterLogs(entries: LogEntry[], params: URLSearchParams) {
  const level = params.get('level');
  const search = params.get('search')?.toLowerCase();
  const jobId = params.get('jobId');
  const page = Number(params.get('page') ?? 1);
  const pageSize = Number(params.get('pageSize') ?? 50);
  const matching = entries.filter(
    (e) =>
      (!level || LEVELS.indexOf(e.level) >= LEVELS.indexOf(level)) &&
      (!search || `${e.message} ${e.logger} ${e.exception ?? ''}`.toLowerCase().includes(search)) &&
      (!jobId || e.jobId === Number(jobId)),
  );
  return { page, pageSize, totalRecords: matching.length, records: matching.slice((page - 1) * pageSize, page * pageSize) };
}
