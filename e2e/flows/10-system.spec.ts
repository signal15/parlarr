import { expect, test, waitForJob } from '../support/fixtures';

test('system: Status shows ffmpeg and libass; Updates answers', async ({ page }) => {
  await page.goto('/system/status');
  await expect(page.getByRole('heading', { level: 1 })).toBeVisible();
  await expect(page.getByText(/ffmpeg/i).first()).toBeVisible();
  await expect(page.getByText(/libass/i).first()).toBeVisible();
  // CI and the Docker image have libass; Homebrew's ffmpeg does not.
  if (process.env.CI) await expect(page.getByText('libass missing', { exact: false })).toHaveCount(0);
  await page.goto('/system/updates');
  await expect(page.getByRole('heading', { level: 1 })).toBeVisible();
});

test('system: a task run from Tasks appears in History', async ({ page, api }) => {
  const tasks = (await (await api.get('system/tasks')).json()) as { name: string; title: string; jobType: string }[];
  const task = tasks.find((t) => t.name === 'recommendations_refresh')!;
  const started = Date.now();
  await page.goto('/system/tasks');
  await page.getByRole('button', { name: `Run ${task.title} now` }).click();
  await expect(page.getByText('Task queued.')).toBeVisible();
  await waitForJob(api, (j) => j.type === task.jobType && Date.parse(j.createdAt) >= started - 2_000);
  await page.goto('/activity/history');
  await expect(page.getByRole('row').filter({ hasText: task.title }).first()).toBeVisible();
});

test('system: the log viewer never shows a configured secret', async ({ page, demo }) => {
  await page.goto('/system/logs');
  await expect(page.getByRole('heading', { level: 1 })).toBeVisible();
  await expect(page.getByTestId('error-state')).toHaveCount(0);
  const secrets = Object.values(demo.mocks).flatMap((m) => (m.apiKey ? [m.apiKey] : []));
  const text = await page.locator('main').innerText();
  for (const secret of secrets) expect(text, 'log viewer').not.toContain(secret);
  await page.getByRole('tab', { name: 'Files' }).click();
  const link = page.getByRole('link', { name: /^Download parlarr\.log/ }).first();
  const download = await (await page.request.get((await link.getAttribute('href'))!)).text();
  expect(download.length).toBeGreaterThan(0);
  for (const secret of secrets) expect(download, 'log file').not.toContain(secret);
});

test('system: a backup can be created and downloaded', async ({ page }) => {
  await page.goto('/system/backup');
  await expect(page.getByText('Backups contain secrets')).toBeVisible();
  await page.getByRole('button', { name: 'Back up now' }).first().click();
  const link = page.getByRole('link', { name: /^Download parlarr_backup_.*_manual\.zip$/ }).first();
  await expect(link).toBeVisible({ timeout: 30_000 });
  const [download] = await Promise.all([page.waitForEvent('download'), link.click()]);
  expect(download.suggestedFilename()).toMatch(/^parlarr_backup_.*_manual\.zip$/);
  const path = await download.path();
  const { readFileSync } = await import('node:fs');
  expect(readFileSync(path).subarray(0, 2).toString()).toBe('PK'); // a zip archive
});

test('system: an unknown address shows the 404 page', async ({ page }) => {
  await page.goto('/no-such-page');
  await expect(page.locator('[data-page-id="not-found"]')).toBeVisible();
});
