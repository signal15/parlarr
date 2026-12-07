import { notifications } from '@mantine/notifications';
import { fireEvent, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it, vi } from 'vitest';
import { keys } from '../../api/keys';
import { json, mockApi, renderRoutes } from '../../test/utils';
import { handlers as activityHandlers } from '../activity/events';
import { job } from '../activity/testing';
import type { BackupResource, HealthCheck, LogPage, SystemStatus, TaskResource, UpdateInfo } from './api';
import { handlers } from './events';
import { routes } from './routes';

const STATUS: SystemStatus = {
  appName: 'Parlarr',
  version: '0.4.0',
  pythonVersion: '3.14.0',
  platform: 'Linux-6.8-x86_64',
  isDocker: true,
  startTime: '2026-01-15T08:00:00Z',
  uptimeSeconds: 14_400,
  urlBase: '',
  port: 9797,
  configDir: '/config',
  databaseType: 'sqlite',
  databaseVersion: '3.46.1',
  migrationRevision: 'pr09_jobs',
  ffmpeg: { available: true, version: '7.1', hasLibass: true, encoders: ['ass', 'srt'], decoders: ['ass'], filters: ['subtitles'] },
  tesseract: { available: true, version: '5.5.0', languages: ['eng', 'fra'] },
  localWhisperAvailable: false,
  transcriptionLeavesLocalNetwork: null,
  translationServerLocal: false,
  setupWizardCompleted: true,
};

function task(overrides: Partial<TaskResource> = {}): TaskResource {
  return {
    name: 'backup',
    title: 'Back up the database and settings',
    jobType: 'backup',
    intervalMinutes: 10_080,
    enabled: true,
    lastStartedAt: null,
    lastFinishedAt: null,
    lastDurationMs: null,
    lastStatus: null,
    nextRunAt: '2026-01-20T08:00:00Z',
    running: false,
    ...overrides,
  };
}

function render(path: string) {
  return renderRoutes(routes, { path });
}

describe('Status', () => {
  it('lesson8: status page warns when libass is missing', async () => {
    const ffmpeg = { ...STATUS.ffmpeg, hasLibass: false };
    mockApi({ 'GET /api/v1/system/status': json({ ...STATUS, ffmpeg }), 'GET /api/v1/system/health': json([]) });
    render('/system/status');
    expect(await screen.findByText('libass missing — live preview and burn-in tests unavailable')).toBeInTheDocument();
    expect(screen.queryByText('libass available')).not.toBeInTheDocument();
  });

  it('lists health issues first, shows versions and restarts after confirmation', async () => {
    const health: HealthCheck[] = [
      { source: 'disk', type: 'ok', message: '42.0 GiB free on /config; job work folders use 12.0 MiB' },
      { source: 'connection:sonarr', type: 'error', message: 'no response within 8 s' },
      { source: 'ffmpeg', type: 'warning', message: 'ffmpeg 7.1 has no libass' },
    ];
    const { calls } = mockApi({
      'GET /api/v1/system/status': json(STATUS),
      'GET /api/v1/system/health': json(health),
      'POST /api/v1/system/restart': new Response(null, { status: 202, headers: { 'Content-Length': '0' } }),
    });
    render('/system/status');
    expect(await screen.findByText('libass available')).toBeInTheDocument();
    expect(screen.getByText('2 issues')).toBeInTheDocument();
    const items = within(screen.getByRole('region', { name: 'Health' })).getAllByRole('listitem');
    expect(items.map((li) => li.textContent)).toEqual([
      expect.stringContaining('connection:sonarr'),
      expect.stringContaining('ffmpeg'),
      expect.stringContaining('disk'),
    ]);
    expect(screen.getByText('Parlarr 0.4.0')).toBeInTheDocument();
    expect(screen.getByText('SQLite 3.46.1')).toBeInTheDocument();
    await userEvent.click(screen.getByRole('button', { name: 'Show all 2' }));
    expect(screen.getByText('ass, srt')).toBeInTheDocument();

    await userEvent.click(screen.getByRole('button', { name: 'Restart' }));
    const dialog = await screen.findByRole('dialog');
    await userEvent.click(within(dialog).getByRole('button', { name: 'Restart' }));
    await waitFor(() => expect(calls.some((c) => c.method === 'POST' && c.url.endsWith('/system/restart'))).toBe(true));
  });

  it('names the copyright holder in the About card (#109)', async () => {
    mockApi({ 'GET /api/v1/system/status': json(STATUS), 'GET /api/v1/system/health': json([]) });
    render('/system/status');
    const about = await screen.findByRole('region', { name: 'About' });
    expect(within(about).getByText('Copyright © 2026 Snow Automation, LLC')).toBeInTheDocument();
  });

  it('says all good when there are no health entries', async () => {
    mockApi({ 'GET /api/v1/system/status': json(STATUS), 'GET /api/v1/system/health': json([]) });
    render('/system/status');
    expect(await screen.findByText('All good')).toBeInTheDocument();
  });
});

describe('Tasks', () => {
  it('runs a task now and shows it running, then finished', async () => {
    let current = task();
    const { calls } = mockApi({
      'GET /api/v1/system/tasks': () => json([current]),
      'POST /api/v1/system/tasks/backup/run': () => {
        current = task({ running: true, lastStartedAt: '2026-01-15T11:59:00Z', lastStatus: 'running' });
        return json({ id: 7, created: true, status: 'queued' });
      },
    });
    const { queryClient } = render('/system/tasks');
    await userEvent.click(await screen.findByRole('button', { name: 'Run Back up the database and settings now' }));
    expect(await screen.findByLabelText('Back up the database and settings is running')).toBeInTheDocument();
    expect(calls.filter((c) => c.method === 'POST')).toHaveLength(1);

    current = task({ lastStartedAt: '2026-01-15T11:59:00Z', lastFinishedAt: '2026-01-15T11:59:04Z', lastDurationMs: 4200, lastStatus: 'completed' });
    handlers['task.finished']?.({ name: 'backup', jobId: 7, status: 'completed' }, queryClient);
    expect(await screen.findByText('Completed')).toBeInTheDocument();
    expect(screen.queryByLabelText('Back up the database and settings is running')).not.toBeInTheDocument();
  });

  it('names a task from the catalogue by its name, the server title only as fallback (#134)', async () => {
    mockApi({ 'GET /api/v1/system/tasks': json([task({ title: 'Server title' }), task({ name: 'invented_task', title: 'Invented task' })]) });
    render('/system/tasks');
    expect(await screen.findByRole('button', { name: 'Run Back up the database and settings now' })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Run Invented task now' })).toBeInTheDocument();
    expect(screen.queryByText('Server title')).not.toBeInTheDocument();
  });

  it('saves the interval on blur and the enabled switch at once', async () => {
    const bodies: unknown[] = [];
    mockApi({
      'GET /api/v1/system/tasks': json([task()]),
      'PUT /api/v1/system/tasks/backup': async (request) => {
        const body = (await request.json()) as { intervalMinutes: number; enabled: boolean };
        bodies.push(body);
        return json(task(body));
      },
    });
    render('/system/tasks');
    const input = await screen.findByLabelText('Interval of Back up the database and settings in minutes');
    await userEvent.clear(input);
    await userEvent.type(input, '1440');
    await userEvent.tab();
    await userEvent.click(screen.getByRole('switch', { name: 'Run Back up the database and settings on schedule' }));
    await waitFor(() => expect(bodies).toEqual([{ intervalMinutes: 1440, enabled: true }, { intervalMinutes: 1440, enabled: false }]));
  });
});

describe('Logs', () => {
  const page: LogPage = {
    page: 1,
    pageSize: 50,
    totalRecords: 2,
    records: [
      {
        ts: '2026-01-15T10:01:00Z',
        level: 'error',
        logger: 'parlarr.pipeline.runner',
        message: 'Batch 2 failed',
        requestId: '3f9c2a1b7d4e',
        jobId: 41,
        stage: 'translate',
        exception: 'Traceback (most recent call last):\nTimeoutError',
      },
      { ts: '2026-01-15T10:00:00Z', level: 'info', logger: 'parlarr.api', message: 'Started', requestId: null, jobId: null, stage: null, exception: null },
    ],
  };

  it('filters by level, text and job id through the query string', async () => {
    const { calls } = mockApi({ 'GET /api/v1/system/logs': json(page) });
    render('/system/logs?jobId=41');
    expect(await screen.findByText('Batch 2 failed')).toBeInTheDocument();
    const params = () => new URL(calls[calls.length - 1].url).searchParams;
    expect(params().get('jobId')).toBe('41');

    await userEvent.click(screen.getByPlaceholderText('All levels'));
    await userEvent.click(await screen.findByRole('option', { name: 'Error' }));
    await waitFor(() => expect(params().get('level')).toBe('error'));
    await userEvent.type(screen.getByLabelText('Search'), 'timeout');
    await waitFor(() => expect(params().get('search')).toBe('timeout'));
    expect(params().get('jobId')).toBe('41');
  });

  it('expands an entry to show its exception and request id', async () => {
    mockApi({ 'GET /api/v1/system/logs': json(page) });
    render('/system/logs');
    await userEvent.click(await screen.findByRole('button', { name: 'Batch 2 failed' }));
    expect(screen.getByText(/TimeoutError/)).toBeInTheDocument();
    expect(screen.getByText('3f9c2a1b7d4e')).toBeInTheDocument();
  });

  it('lists log files with download links', async () => {
    mockApi({
      'GET /api/v1/system/logs/files': json([{ name: 'parlarr.log', size: 2048, modifiedAt: '2026-01-15T11:00:00Z' }]),
    });
    render('/system/logs?tab=files');
    const link = await screen.findByRole('link', { name: 'Download parlarr.log' });
    expect(link).toHaveAttribute('href', '/api/v1/system/logs/files/parlarr.log');
    expect(link).toHaveAttribute('download', 'parlarr.log');
    expect(screen.getByText('2 KiB')).toBeInTheDocument();
  });

  it('offers to clear filters when nothing matches', async () => {
    mockApi({ 'GET /api/v1/system/logs': json({ page: 1, pageSize: 50, totalRecords: 0, records: [] }) });
    render('/system/logs?level=error');
    expect(await screen.findByText('No log entries match')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Clear filters' })).toBeInTheDocument();
  });
});

describe('Backup', () => {
  const backup: BackupResource = { name: 'parlarr_backup_20260114_030000.zip', size: 524_288, createdAt: '2026-01-14T03:00:00Z', kind: 'scheduled' };
  const staged = { restartRequired: true, message: 'The backup is staged; restart Parlarr to apply it.' };

  it('warns that backups contain secrets and restores after confirmation', async () => {
    const { calls } = mockApi({
      'GET /api/v1/system/backups': json([backup]),
      [`POST /api/v1/system/backups/${backup.name}/restore`]: json(staged),
    });
    render('/system/backup');
    expect(await screen.findByText('Backups contain secrets')).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'Settings → General' })).toHaveAttribute('href', '/settings/general');
    await userEvent.click(await screen.findByRole('button', { name: `Restore ${backup.name}` }));
    const dialog = await screen.findByRole('dialog');
    expect(dialog).toHaveTextContent('This replaces the current configuration');
    await userEvent.click(within(dialog).getByRole('button', { name: 'Restore' }));
    expect(await screen.findByText(staged.message)).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Restart' })).toBeInTheDocument();
    expect(calls.filter((c) => c.method === 'POST')).toHaveLength(1);
  });

  it('uploads a zip as multipart form data', async () => {
    const { spy } = mockApi({
      'GET /api/v1/system/backups': json([]),
      'POST /api/v1/system/backups/upload': json(staged),
    });
    render('/system/backup');
    expect(await screen.findByText('No backups yet')).toBeInTheDocument();
    const file = new File(['PK'], 'mine.zip', { type: 'application/zip' });
    fireEvent.change(screen.getByTestId('restore-file'), { target: { files: [file] } });
    expect(await screen.findByText(staged.message)).toBeInTheDocument();
    const [, init] = spy.mock.calls.find(([url]) => String(url).endsWith('/system/backups/upload')) ?? [];
    expect(init?.body).toBeInstanceOf(FormData);
    expect((init?.body as FormData).get('file')).toBe(file);
    // The browser adds the multipart Content-Type with its boundary; the client must not set one.
    expect(init?.headers).not.toHaveProperty('Content-Type');
  });

  it('creates and deletes backups', async () => {
    let list: BackupResource[] = [];
    const created: BackupResource = { ...backup, name: 'parlarr_backup_20260115_120000_manual.zip', kind: 'manual' };
    const { calls } = mockApi({
      'GET /api/v1/system/backups': () => json(list),
      'POST /api/v1/system/backups': () => {
        list = [created];
        return json(created);
      },
      [`DELETE /api/v1/system/backups/${created.name}`]: () => {
        list = [];
        return new Response(null, { status: 204 });
      },
    });
    render('/system/backup');
    await userEvent.click((await screen.findAllByRole('button', { name: 'Back up now' }))[0]);
    expect(await screen.findByText(created.name)).toBeInTheDocument();
    expect(screen.getByText('Manual')).toBeInTheDocument();
    await userEvent.click(screen.getByRole('button', { name: `Delete ${created.name}` }));
    await userEvent.click(within(await screen.findByRole('dialog')).getByRole('button', { name: 'Delete' }));
    expect(await screen.findByText('No backups yet')).toBeInTheDocument();
    expect(calls.map((c) => c.method)).toContain('DELETE');
  });
});

describe('Updates', () => {
  const info: UpdateInfo = {
    currentVersion: '0.4.0',
    latestVersion: '0.5.0',
    updateAvailable: true,
    releaseUrl: 'https://github.com/signal15/parlarr/releases/tag/v0.5.0',
    changelogUrl: 'https://github.com/signal15/parlarr/compare/v0.4.0...v0.5.0',
    publishedAt: '2026-01-10T09:00:00Z',
    checkedAt: '2026-01-15T06:00:00Z',
    lastAttemptAt: '2026-01-15T06:00:00Z',
    lastError: null,
  };

  it('shows an available update with release notes and changelog links, and checks now', async () => {
    const { calls } = mockApi({
      'GET /api/v1/system/updates': json(info),
      'GET /api/v1/settings/general': json({ updateCheck: true }),
      'POST /api/v1/system/tasks/update_check/run': json({ id: 9, created: true, status: 'queued' }),
    });
    render('/system/updates');
    expect(await screen.findByText('Update available')).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'Release notes' })).toHaveAttribute('href', info.releaseUrl);
    expect(screen.getByRole('link', { name: 'Changelog' })).toHaveAttribute('href', info.changelogUrl);
    // The "How to update" card uses a generic container icon, never a brand glyph.
    expect(document.querySelector('.tabler-icon-package')).not.toBeNull();
    expect(document.querySelector('[class*="tabler-icon-brand-"]')).toBeNull();
    await userEvent.click(screen.getByRole('button', { name: 'Check now' }));
    await waitFor(() => expect(calls.some((c) => c.url.endsWith('/system/tasks/update_check/run'))).toBe(true));
  });

  it('links the releases page when no release is known (#134)', async () => {
    const releases = 'https://github.com/signal15/parlarr/releases';
    mockApi({
      'GET /api/v1/system/updates': json({ ...info, latestVersion: null, updateAvailable: false, releaseUrl: releases, changelogUrl: null, publishedAt: null }),
      'GET /api/v1/settings/general': json({ updateCheck: true }),
    });
    render('/system/updates');
    expect(await screen.findByRole('link', { name: 'All releases and changelogs' })).toHaveAttribute('href', releases);
    expect(screen.queryByRole('link', { name: 'Release notes' })).not.toBeInTheDocument();
  });

  it('explains that checks are off and links to the setting', async () => {
    mockApi({
      'GET /api/v1/system/updates': json({ ...info, latestVersion: null, updateAvailable: false, releaseUrl: null, changelogUrl: null, publishedAt: null, checkedAt: null }),
      'GET /api/v1/settings/general': json({ updateCheck: false }),
    });
    render('/system/updates');
    expect(await screen.findByText('Update checks are off')).toBeInTheDocument();
    expect(screen.getByText('Not checked yet')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Check now' })).toBeDisabled();
  });

  it('shows a failed check with its message and time, keeping the last result', async () => {
    mockApi({
      'GET /api/v1/system/updates': json({ ...info, lastAttemptAt: '2026-01-15T11:00:00Z', lastError: 'GitHub answered 403 to the release check' }),
      'GET /api/v1/settings/general': json({ updateCheck: true }),
    });
    render('/system/updates');
    const alert = await screen.findByTestId('update-check-failed');
    expect(within(alert).getByText('Last check failed')).toBeInTheDocument();
    expect(alert).toHaveTextContent(/Last attempt .+: GitHub answered 403 to the release check\./);
    expect(alert.querySelector('time')).toHaveAttribute('datetime', '2026-01-15T11:00:00.000Z');
    expect(screen.getByText('Update available')).toBeInTheDocument();
  });

  it('says when no release is published yet instead of up to date', async () => {
    mockApi({
      'GET /api/v1/system/updates': json({ ...info, latestVersion: null, updateAvailable: false, releaseUrl: null, changelogUrl: null, publishedAt: null }),
      'GET /api/v1/settings/general': json({ updateCheck: true }),
    });
    render('/system/updates');
    expect(await screen.findByText('No releases published yet')).toBeInTheDocument();
    expect(screen.queryByText('Up to date')).not.toBeInTheDocument();
    expect(screen.queryByTestId('update-check-failed')).not.toBeInTheDocument();
  });

  it('Check now tracks its job, so a failure gets the finished toast', async () => {
    const show = vi.spyOn(notifications, 'show');
    mockApi({
      'GET /api/v1/system/updates': json(info),
      'GET /api/v1/settings/general': json({ updateCheck: true }),
      'POST /api/v1/system/tasks/update_check/run': json({ id: 41, created: true, status: 'queued' }),
    });
    const { queryClient } = render('/system/updates');
    await userEvent.click(await screen.findByRole('button', { name: 'Check now' }));
    await waitFor(() => expect(show).toHaveBeenCalled());
    show.mockClear();
    activityHandlers['job.failed']?.({ job: job({ id: 41, type: 'update_check', status: 'failed', title: 'Check for updates' }) }, queryClient);
    expect(show).toHaveBeenCalledWith(expect.objectContaining({ title: 'Job failed', message: 'Check for updates' }));
    show.mockRestore();
  });

  it('refreshes on every update-check job change (a retried failure has no task.finished)', () => {
    vi.useFakeTimers();
    const { queryClient } = render('/system/updates');
    const invalidate = vi.spyOn(queryClient, 'invalidateQueries');
    handlers['job.updated']?.({ job: { id: 41, type: 'update_check', status: 'queued' } }, queryClient);
    handlers['job.updated']?.({ job: { id: 42, type: 'backup', status: 'queued' } }, queryClient);
    vi.advanceTimersByTime(1000);
    expect(invalidate.mock.calls.map(([filters]) => JSON.stringify(filters?.queryKey))).toEqual([JSON.stringify(keys.systemUpdates())]);
    vi.useRealTimers();
  });
});
