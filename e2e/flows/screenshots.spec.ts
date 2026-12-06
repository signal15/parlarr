import type { APIRequestContext } from '@playwright/test';
import { expect, mockContext, test, updateSettings, waitForJob, type GeneratedFile, type GenerateResponse, type HealthCheck, type JobDetail, type SeriesDetail } from '../support/fixtures';
import { shoot } from '../support/screenshots';

/**
 * README and docs screenshots (04-testing.md §12.4, 03-ui.md §13.3): every main page of the
 * demo instance in the dark theme at 1440x900 and 2x, written to docs/screenshots/<pageId>.png
 * (the setup-<step> pages come from 01-setup.spec.ts). Runs only in the `screenshots` project
 * (PARLARR_SCREENSHOTS=1, via scripts/screenshots.ts), after the flows, whose jobs, outputs and
 * costs fill the pages. Only invented, generated content.
 */

const SETTINGS_TABS = ['general', 'languages', 'media-management', 'sources', 'transcription', 'translation', 'transliteration', 'output-style', 'connect', 'ui'];
const SYSTEM_PAGES = ['status', 'tasks', 'logs', 'backup', 'updates'];

const json = async <T>(api: APIRequestContext, url: string) => (await (await api.get(url)).json()) as T;

test('screenshots: every main page of the demo instance', async ({ page, api, demo, browser, baseURL }) => {
  test.setTimeout(300_000);
  // The set must show what the Docker image shows: a healthy instance (no System warning badge,
  // no libass warning) whose Output & Style preview renders. A host without libass fails here.
  const health = await json<HealthCheck[]>(api, 'system/health');
  expect(health.filter((check) => check.type !== 'ok'), 'health warnings on the demo instance').toEqual([]);
  await page.addInitScript(() => localStorage.setItem('parlarr-color-scheme', 'dark'));

  // A polyglot demo user: titles in German, Russian and Japanese become recommendations too.
  await updateSettings(api, 'languages', (values) => {
    values.learningLanguages = ['fr', 'es', 'de', 'ru', 'ja'].map((code) => ({ code, transliteration: true, scheme: null }));
  });
  // Flags follow the languages at the next sync, recommendations at the refresh after it.
  const synced = Date.now();
  expect((await api.post('library/sync', { data: {} })).ok()).toBeTruthy();
  await waitForJob(api, (j) => j.type === 'library_sync' && Date.parse(j.createdAt) >= synced - 2_000);
  await api.post('system/tasks/recommendations_refresh/run');
  await expect
    .poll(async () => (await json<{ totalRecords: number }>(api, 'recommendations?pageSize=50')).totalRecords, { timeout: 30_000 })
    .toBeGreaterThanOrEqual(2);

  // Library, title pages and the review editor.
  const series = await json<SeriesDetail>(api, 'series/1');
  const episode = series.episodes.find((e) => e.seasonNumber === 1 && e.episodeNumber === 1)!.file!;
  const outputs = await json<GeneratedFile[]>(api, `outputs?videoPath=${encodeURIComponent(episode.path)}`);
  const cueSetId = outputs.find((o) => o.path.endsWith('.ass'))?.cueSetId;
  expect(cueSetId, 'the Hybrid run of the review flow left a cue set').toBeTruthy();
  const posters = async () => {
    const images = page.locator('main img');
    await expect.poll(() => images.evaluateAll((all: HTMLImageElement[]) => all.every((img) => img.complete && img.naturalWidth > 0))).toBe(true);
  };
  await shoot(page, 'library-movies', '/movies', posters);
  await shoot(page, 'library-series', '/series', posters);
  await shoot(page, 'title-movie', '/movies/1', posters);
  await shoot(page, 'title-series', '/series/1', posters);
  await shoot(page, 'title-file', `/series/1/files/${episode.id}`);
  await shoot(page, 'review', `/cuesets/${cueSetId}/review`);

  await shoot(page, 'recommendations', '/recommendations', posters);
  await shoot(page, 'recommendations-add', '/recommendations/add');
  await shoot(page, 'recommendations-rules', '/recommendations/rules');

  // Queue: two new generations held at their translation step, so they show live progress.
  const anthropic = await mockContext(demo, 'anthropic');
  await anthropic.post('/__mock/faults', { data: { match: 'POST /v1/messages', kind: 'hold', times: null } });
  const movies = await json<{ records: { title: string; file: { path: string } | null }[] }>(api, 'movies?pageSize=50');
  const paths = ['Belaya Lodka', 'Der Kleine Uhrmacher'].map((title) => movies.records.find((m) => m.title === title)!.file!.path);
  const queued: GenerateResponse['jobs'] = [];
  for (const [index, language] of ['ru', 'de'].entries()) {
    const response = (await (await api.post('generate', { data: { videoPaths: [paths[index]], language } })).json()) as GenerateResponse;
    queued.push(...response.jobs);
  }
  for (const job of queued) {
    await expect.poll(async () => (await json<JobDetail>(api, `jobs/${job.id}`)).currentStage, { timeout: 60_000 }).toBe('translate');
  }
  await shoot(page, 'activity-queue', '/activity/queue', async () => {
    await expect(page.getByRole('progressbar').first()).toBeVisible();
    for (const [title, language] of [['Belaya Lodka', 'ru'], ['Der Kleine Uhrmacher', 'de']]) {
      await expect(page.getByRole('row').filter({ hasText: title }).getByText(language, { exact: true })).toBeVisible();
    }
  });
  await anthropic.post('/__mock/release');
  await anthropic.post('/__mock/reset');
  for (const job of queued) await waitForJob(api, (j) => j.id === job.id);
  await shoot(page, 'activity-history', '/activity/history?type=generate');

  // Failed: a generation whose model answers 500 (one attempt, no retries).
  const translation = await updateSettings(api, 'translation', (t) => (t.retries = 0));
  const jobs = await updateSettings(api, 'jobs', (j) => (j.maxAttempts = 1));
  const serverError = { type: 'error', error: { type: 'api_error', message: 'Internal server error' } };
  await anthropic.post('/__mock/faults', { data: { match: 'POST /v1/messages', kind: 'status', status: 500, times: null, body: serverError } });
  const tokyo = (await json<{ records: { id: number; title: string }[] }>(api, 'series?pageSize=50')).records.find((s) => s.title === 'Tokyo Bento Club')!;
  const bento = (await json<SeriesDetail>(api, `series/${tokyo.id}`)).episodes[0].file!.path;
  const failed = (await (await api.post('generate', { data: { videoPaths: [bento], language: 'ja' } })).json()) as GenerateResponse;
  await waitForJob(api, (j) => j.id === failed.jobs[0].id, ['failed']);
  await anthropic.post('/__mock/reset');
  await updateSettings(api, 'translation', (t) => (t.retries = translation.retries));
  await updateSettings(api, 'jobs', (j) => (j.maxAttempts = jobs.maxAttempts));
  await shoot(page, 'activity-failed', '/activity/failed');
  await shoot(page, 'activity-blocklist', '/activity/blocklist');
  await shoot(page, 'activity-costs', '/activity/costs');

  const preview = async () => {
    const image = page.getByTestId('preview-image');
    await expect(image, 'the Output & Style live preview rendered (needs ffmpeg with libass)').toBeVisible({ timeout: 30_000 });
    await expect.poll(() => image.evaluate((img: HTMLImageElement) => img.complete && img.naturalWidth > 0)).toBe(true);
  };
  for (const tab of SETTINGS_TABS) await shoot(page, `settings-${tab}`, `/settings/${tab}`, tab === 'output-style' ? preview : undefined);
  for (const name of SYSTEM_PAGES) await shoot(page, `system-${name}`, `/system/${name}`);

  // The login page, in a browser without the session.
  const anonymous = await browser.newContext({ baseURL, colorScheme: 'dark', deviceScaleFactor: 2, viewport: { width: 1440, height: 900 }, reducedMotion: 'reduce' });
  const login = await anonymous.newPage();
  await login.addInitScript(() => localStorage.setItem('parlarr-color-scheme', 'dark'));
  await shoot(login, 'login', '/login');
  await anonymous.close();
});
