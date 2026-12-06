import { existsSync, rmSync } from 'node:fs';
import type { APIRequestContext, Page } from '@playwright/test';
import { allJobs, ensureConnection, expect, mockCalls, mockContext, test, waitForJob, type GeneratedFile, type JobDetail, type SeriesDetail } from '../support/fixtures';

// What the whisper mock "hears" instead of the subtitle text on two cues (invented lines). Synthetic
// cue k starts at 1 s + 2 s * k (tests/synth/timeline.py), which is how the editor's cards are found.
const OVERRIDES = { 3: 'Le vieux phare chante pour les mouettes', 9: 'Trois baleines dansent devant la boulangerie' };
const starts = { 3: '00:07.000', 9: '00:19.000' };
const word = { 3: 'mouettes', 9: 'boulangerie' };

async function episodeFile(api: APIRequestContext, number: number) {
  const series = (await (await api.get('series/1')).json()) as SeriesDetail;
  const episode = series.episodes.find((e) => e.seasonNumber === 1 && e.episodeNumber === number);
  expect(episode?.file, `Les Escargots de Minuit S01E0${number} has a file`).toBeTruthy();
  return episode!.file!;
}

async function outputs(api: APIRequestContext, videoPath: string) {
  return (await (await api.get('outputs', { params: { videoPath } })).json()) as GeneratedFile[];
}

/** Episode file page → Generate, or Change source → "Hybrid" → Generate with this source. */
async function generate(page: Page, fileId: number, source?: string) {
  await page.goto(`/series/1/files/${fileId}`);
  await page.getByRole('button', { name: source ? 'Change source' : 'Generate', exact: true }).first().click();
  const dialog = page.getByRole('dialog');
  if (source) {
    await dialog.getByRole('combobox', { name: 'Source' }).click();
    await page.getByRole('option', { name: source }).click();
  }
  await dialog.getByRole('button', { name: source ? 'Generate with this source' : 'Generate', exact: true }).click();
  await expect(page.getByText('1 job queued')).toBeVisible();
}

test('review: Hybrid flags the cues Whisper heard differently; an edit and a re-render change the output', async ({ page, api, demo }) => {
  test.setTimeout(150_000);
  const whisper = await mockContext(demo, 'whisper');
  await whisper.post('/__mock/overrides', { data: { overrides: OVERRIDES } });
  const file = await episodeFile(api, 1);
  // A repeat or a retry starts without the output an earlier run wrote.
  expect((await api.post('outputs/delete', { data: { videoPaths: [file.path] } })).ok()).toBeTruthy();

  await generate(page, file.id, 'Hybrid (subtitles + Whisper)');
  const job = await waitForJob(api, (j) => j.type === 'generate' && j.videoPath === file.path);
  const ass = (await outputs(api, file.path)).find((o) => o.path.endsWith('.ass'))!;
  expect(ass.cueSetId).toBeTruthy();

  // The review editor lists the flagged cues with subtitle, Whisper and final text side by side.
  await page.goto(`/activity/history?job=${job.id}`);
  await page.getByRole('dialog').getByRole('link', { name: 'Review cues' }).click();
  await expect(page).toHaveURL(new RegExp(`/cuesets/${ass.cueSetId}/review`));
  const cueCard = (k: 3 | 9) => page.getByRole('article').filter({ hasText: starts[k] });
  for (const k of [3, 9] as const) {
    const card = cueCard(k);
    await expect(card).toHaveCount(1);
    await expect(card).toContainText('Low confidence');
    await expect(card.getByRole('region', { name: 'Whisper' })).toContainText(word[k]);
    await expect(card.getByRole('region', { name: 'Subtitle' })).not.toContainText(word[k]);
    await expect(card.getByRole('region', { name: 'Subtitle' })).not.toBeEmpty();
    await expect(card.getByRole('region', { name: 'Final' }).getByLabel('Source text')).not.toHaveValue('');
  }

  // Edit one cue, save, re-render: the written file changes.
  const card = cueCard(3);
  await card.getByLabel('Natural translation').fill('The old lighthouse sings for the gulls.');
  await card.getByRole('button', { name: 'Save' }).click();
  await expect(card.getByText('Edited')).toBeVisible();
  await page.getByRole('button', { name: 'Re-render' }).click();
  await expect(page.getByText('Re-render queued')).toBeVisible();
  await expect
    .poll(async () => (await outputs(api, file.path)).find((o) => o.id === ass.id)?.sha256, { timeout: 30_000 })
    .not.toBe(ass.sha256);

  // Re-render in both layouts (once the first render job has finished): an inline and a column
  // file are written next to the video. The column layout needs Noto Sans: the Docker image and CI
  // install it (fonts-noto-core); a workstation without it ends here.
  const fonts = (await (await api.get('style/fonts')).json()) as { family: string; available: boolean }[];
  const noto = fonts.some((f) => f.family === 'Noto Sans' && f.available);
  if (process.env.CI) expect(noto, 'Noto Sans in CI').toBe(true);
  if (!noto) {
    test.info().annotations.push({ type: 'not checked', description: 'Noto Sans is not installed: no column layout' });
    return;
  }
  const active = async () => (await allJobs(api)).filter((j) => j.videoPath === file.path && ['queued', 'running'].includes(j.status)).length;
  await expect.poll(active, { timeout: 30_000 }).toBe(0);
  await page.getByLabel('Layout').first().click();
  await page.getByRole('option', { name: 'Inline and columns' }).click();
  await page.getByRole('button', { name: 'Re-render' }).click();
  await expect(page.getByText('Re-render queued').first()).toBeVisible();
  await expect
    .poll(async () => (await outputs(api, file.path)).filter((o) => o.path.endsWith('.ass')).map((o) => o.layout), { timeout: 30_000 })
    .toEqual(expect.arrayContaining(['inline', 'column']));
});

test.describe('with Bazarr', () => {
  // Later flows must not wait for Bazarr searches (the demo's Bazarr has no other subtitles).
  test.afterEach(async ({ api }) => {
    const all = (await (await api.get('connections')).json()) as { id: number; kind: string; [key: string]: unknown }[];
    for (const connection of all.filter((c) => c.kind === 'bazarr')) await api.put(`connections/${connection.id}`, { data: { ...connection, enabled: false } });
  });

  test('review: Hybrid on an audio-only episode uses the subtitle Bazarr finds', async ({ page, api, demo }) => {
    test.setTimeout(150_000);
    const bazarr = await mockContext(demo, 'bazarr');
    const id = await ensureConnection(api, 'bazarr', 'Bazarr', { baseUrl: demo.mocks.bazarr.url, apiKey: demo.mocks.bazarr.apiKey });
    const file = await episodeFile(api, 2);
    const subtitle = file.path.replace(/\.mkv$/, '.fr.srt');
    // A repeat or a retry starts where the first run did: the connection enabled (afterEach
    // disables it), no output, and no subtitle next to the video (the Bazarr mock forgets the
    // subtitles its searches found on reset, the file stays).
    const connection = (await (await api.get(`connections/${id}`)).json()) as Record<string, unknown>;
    expect((await api.put(`connections/${id}`, { data: { ...connection, enabled: true } })).ok()).toBeTruthy();
    expect((await api.post('outputs/delete', { data: { videoPaths: [file.path] } })).ok()).toBeTruthy();
    rmSync(subtitle, { force: true });
    await generate(page, file.id);
    const job = await waitForJob(api, (j) => j.type === 'generate' && j.videoPath === file.path);
    const detail = (await (await api.get(`jobs/${job.id}`)).json()) as JobDetail;
    expect(detail.result?.sourceKind, `select: ${JSON.stringify(detail.stages.find((s) => s.stage === 'select')?.data)}`).toBe('hybrid');
    expect((await mockCalls(bazarr, 'PATCH', '/api/episodes/subtitles')).length).toBeGreaterThan(0);
    expect(existsSync(subtitle), 'the subtitle Bazarr wrote').toBeTruthy();
    expect((await outputs(api, file.path)).some((o) => o.path.endsWith('.ass'))).toBeTruthy();
  });
});
