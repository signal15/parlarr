import type { Page } from '@playwright/test';
import { capture, expect, mockApi, test, type MockState } from '../mocks/api';
import { base } from '../mocks/base';
import { updateInfo } from '../mocks/fixtures/system';
import { system, systemState } from '../mocks/handlers/system';

/** System pages (03-ui.md §5.12): every state in all four projects, plus behaviour checks. */
const PAGES = [
  ['/system/status', 'system-status'],
  ['/system/tasks', 'system-tasks'],
  ['/system/logs', 'system-logs'],
  ['/system/backup', 'system-backup'],
  ['/system/updates', 'system-updates'],
] as const;

async function open(page: Page, path: string, state: MockState = 'default') {
  // The system set goes first: base serves system/status and system/health too.
  const api = await mockApi(page, [[system, state], base]);
  await page.goto(path);
  await expect(page.getByRole('heading', { level: 1 })).toBeVisible();
  return api;
}

for (const [path, pageId] of PAGES) {
  test(`${pageId}: default state`, async ({ page }) => {
    await open(page, path);
    await expect(page.locator(`[data-page-id="${pageId}"]`)).toBeVisible();
    await capture(page, pageId, 'default', { fullPage: pageId === 'system-status' });
  });

  test(`${pageId}: error state`, async ({ page }) => {
    await open(page, path, 'error');
    await expect(page.getByTestId('error-state').first()).toContainText('e2e0f00dcafe');
    await capture(page, pageId, 'error');
  });
}

for (const [path, pageId] of [
  ['/system/logs', 'system-logs'],
  ['/system/backup', 'system-backup'],
  ['/system/updates', 'system-updates'],
] as const) {
  test(`${pageId}: empty state`, async ({ page }) => {
    await open(page, path, 'empty');
    await capture(page, pageId, 'empty');
  });
}

test('status: health issues first, libass missing is a danger badge, restart asks first', async ({ page }) => {
  const api = await mockApi(page, [system, base]);
  const state = systemState(api);
  state.status = { ...state.status, ffmpeg: { ...state.status.ffmpeg, hasLibass: false } };
  // The backend's ffmpeg health check turns into a warning in this case (api/routes/health.py).
  const libassWarning = 'ffmpeg 7.1.1-1+b1 has no libass: live preview and burn-in tests are unavailable';
  state.health = state.health.map((h) => (h.source === 'ffmpeg' ? { ...h, type: 'warning' as const, message: libassWarning } : h));
  await page.goto('/system/status');
  await expect(page.getByText('libass missing — live preview and burn-in tests unavailable')).toBeVisible();
  const health = page.getByRole('region', { name: 'Health' });
  await expect(health.getByRole('listitem').first()).toContainText('connection:Sonarr');
  await expect(health).toContainText(libassWarning);
  await expect(health).not.toContainText('with libass');
  await expect(health).toContainText('3 issues');
  await capture(page, 'system-status', 'libass-missing');
  await page.getByRole('button', { name: 'Restart' }).first().click();
  const dialog = page.getByRole('dialog', { name: 'Restart Parlarr?' });
  await expect(dialog).toBeVisible();
  await capture(page, 'system-status', 'restart-confirm', { axe: false });
  await dialog.getByRole('button', { name: 'Restart' }).click();
  await expect(dialog).toBeHidden();
  expect(state.restarts).toBe(1);
  api.push('system.shutdown', { restart: true });
  await expect(page.getByText('Parlarr is restarting…')).toBeVisible();
});

test('status: a configured translation model the provider no longer offers is a health warning', async ({ page }) => {
  const api = await mockApi(page, [system, base]);
  const state = systemState(api);
  const message =
    'Translation model claude-example-1 is no longer offered by Anthropic; choose another in Settings → Translation (the newest model of its line is claude-example-2)';
  state.health = [...state.health, { source: 'models', type: 'warning', message }];
  await page.goto('/system/status');
  const health = page.getByRole('region', { name: 'Health' });
  await expect(health).toContainText(message);
  await capture(page, 'system-status', 'model-retired');
});

test('tasks: keyboard "Run now" shows the task running, then finished after task.finished', async ({ page }) => {
  const api = await mockApi(page, [system, base]);
  await page.goto('/system/tasks');
  const run = page.getByRole('button', { name: 'Run Back up the database and settings now' });
  await run.focus();
  await expect(run).toBeFocused();
  await page.keyboard.press('Enter');
  await expect(page.getByLabel('Back up the database and settings is running')).toBeVisible();
  await expect(page.getByText('Task queued.')).toBeVisible();
  await capture(page, 'system-tasks', 'running');
  const state = systemState(api);
  state.tasks = state.tasks.map((t) => (t.name === 'backup' ? { ...t, running: false, lastStatus: 'completed', lastDurationMs: 2_310 } : t));
  api.push('task.finished', { name: 'backup', jobId: 57, status: 'completed' });
  await expect(page.getByLabel('Back up the database and settings is running')).toBeHidden();
  await expect(page.getByRole('button', { name: 'Run Back up the database and settings now' })).toBeEnabled();
});

test('tasks: interval saves on blur and the switch toggles the schedule', async ({ page }) => {
  const api = await mockApi(page, [system, base]);
  await page.goto('/system/tasks');
  const interval = page.getByLabel('Interval of Clean up work folders and job history in minutes');
  await interval.fill('720');
  const saved = page.waitForRequest((r) => r.method() === 'PUT' && r.url().endsWith('/system/tasks/cleanup'));
  await interval.blur();
  expect((await saved).postDataJSON()).toEqual({ intervalMinutes: 720, enabled: true });
  await page.getByRole('switch', { name: 'Run Check for updates on schedule' }).click({ force: true });
  await expect.poll(() => systemState(api).tasks.find((t) => t.name === 'update_check')?.enabled).toBe(false);
});

test('logs: filters by level, text and job id; rows expand; files download with the key', async ({ page }) => {
  await mockApi(page, [system, base]);
  await page.goto('/system/logs?jobId=41');
  await expect(page.getByText('Batch 3 of 7 repaired', { exact: false })).toBeVisible();
  await expect(page.getByText('Sonarr at http://sonarr:8989')).toHaveCount(0);
  await page.getByLabel('Clear job filter').click();
  await page.getByPlaceholder('All levels').click();
  await page.getByRole('option', { name: 'Error' }).click();
  await expect(page).toHaveURL(/level=error/);
  // Keyboard (the sticky table header covers rows that Playwright scrolls to the top edge).
  await page.getByRole('button', { name: /Sonarr at http:\/\/sonarr:8989/ }).focus();
  await page.keyboard.press('Enter');
  await expect(page.getByText('httpx2.ConnectTimeout: timed out')).toBeVisible();
  await capture(page, 'system-logs', 'expanded');
  await page.getByRole('textbox', { name: 'Search', exact: true }).fill('no such text anywhere');
  await expect(page.getByText('No log entries match')).toBeVisible();
  await page.getByRole('tab', { name: 'Files' }).click();
  const link = page.getByRole('link', { name: 'Download parlarr.log.1' });
  await expect(link).toHaveAttribute('href', /\/api\/v1\/system\/logs\/files\/parlarr\.log\.1\?apikey=/);
  await capture(page, 'system-logs', 'files');
});

test('backup: secrets warning, back up now, restore with confirmation, then restart', async ({ page }) => {
  const api = await mockApi(page, [system, base]);
  await page.goto('/system/backup');
  await expect(page.getByText('Backups contain secrets')).toBeVisible();
  await page.getByRole('button', { name: 'Back up now' }).first().click();
  await expect(page.getByText('parlarr_backup_20260115_120000_manual.zip').first()).toBeVisible();
  const restore = page.getByRole('button', { name: 'Restore parlarr_backup_20260112_030000.zip' });
  await restore.click();
  const dialog = page.getByRole('dialog', { name: 'Restore this backup?' });
  await expect(dialog).toContainText('This replaces the current configuration');
  await capture(page, 'system-backup', 'restore-confirm', { axe: false });
  await dialog.getByRole('button', { name: 'Restore' }).click();
  await expect(page.getByText('The backup is staged; restart Parlarr to apply it.')).toBeVisible();
  await capture(page, 'system-backup', 'restore-staged');
  await page.getByRole('button', { name: 'Restart' }).first().click();
  await page.getByRole('dialog', { name: 'Restart Parlarr?' }).getByRole('button', { name: 'Restart' }).click();
  await expect.poll(() => systemState(api).restarts).toBe(1);
});

test('backup: restore from file uploads the zip', async ({ page }) => {
  await mockApi(page, [system, base]);
  await page.goto('/system/backup');
  const upload = page.waitForRequest((r) => r.method() === 'POST' && r.url().endsWith('/system/backups/upload'));
  await page.getByTestId('restore-file').setInputFiles({ name: 'parlarr_backup_old.zip', mimeType: 'application/zip', buffer: Buffer.from('PK\u0005\u0006') });
  expect((await upload).headers()['content-type']).toMatch(/^multipart\/form-data; boundary=/);
});

test('updates: without a known release the page links all releases and their changelogs', async ({ page }) => {
  await open(page, '/system/updates', 'empty');
  await expect(page.getByRole('link', { name: 'All releases and changelogs' })).toHaveAttribute('href', 'https://github.com/signal15/parlarr/releases');
});

test('updates: available update links release notes and changelog; checks now; disabled shows the setting', async ({ page }) => {
  const api = await mockApi(page, [system, base]);
  await page.goto('/system/updates');
  await expect(page.getByText('Update available')).toBeVisible();
  await expect(page.getByRole('link', { name: 'Changelog' })).toHaveAttribute('href', 'https://github.com/signal15/parlarr/compare/v0.1.0...v0.2.0');
  const check = page.waitForRequest((r) => r.method() === 'POST' && r.url().endsWith('/system/tasks/update_check/run'));
  await page.getByRole('button', { name: 'Check now' }).first().click();
  await check;
  systemState(api).updateCheck = false;
  await page.reload();
  await expect(page.getByText('Update checks are off')).toBeVisible();
  await capture(page, 'system-updates', 'disabled');
});

test('updates: a failed check shows its message and time; no release is not "up to date"', async ({ page }) => {
  const api = await mockApi(page, [system, base]);
  systemState(api).updates = updateInfo({ lastAttemptAt: '2026-01-15T11:30:00Z', lastError: 'GitHub answered 403 to the release check' });
  await page.goto('/system/updates');
  await expect(page.getByTestId('update-check-failed')).toContainText('GitHub answered 403 to the release check');
  await capture(page, 'system-updates', 'check-failed');
  systemState(api).updates = updateInfo({ latestVersion: null, updateAvailable: false, releaseUrl: null, changelogUrl: null, publishedAt: null });
  await page.reload();
  await expect(page.getByText('No releases published yet')).toBeVisible();
  await expect(page.getByText('Up to date')).toHaveCount(0);
  await capture(page, 'system-updates', 'no-releases');
});
