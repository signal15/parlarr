import { ensureConnection, expect, mockCalls, mockContext, test, updateSettings, waitForJob } from '../support/fixtures';

const TITLE = 'Le Dernier Croissant (2022)';

test('generate: the top recommendation runs with live progress and writes a colour-coded ASS file', async ({ page, api, demo }) => {
  test.setTimeout(180_000);
  // A media server to refresh after the write (Settings → Connect; set up through the API here).
  await ensureConnection(api, 'jellyfin', 'Jellyfin', { baseUrl: demo.mocks.jellyfin.url, apiKey: demo.mocks.jellyfin.apiKey });
  const anthropic = await mockContext(demo, 'anthropic');
  const radarr = await mockContext(demo, 'radarr');
  const jellyfin = await mockContext(demo, 'jellyfin');
  // Small batches, one at a time, and a slow model: the live progress can be watched batch by batch.
  const translation = await updateSettings(api, 'translation', (t) => Object.assign(t, { batchSize: 5, concurrency: 1 }));
  await anthropic.post('/__mock/latency', { data: { seconds: 1.5 } });

  // The top recommendation explains its score and shows a cost estimate.
  await page.goto('/recommendations');
  const top = page.getByRole('table', { name: 'Recommended' }).locator('tbody tr').first();
  await expect(top.getByRole('link', { name: TITLE })).toBeVisible();
  await expect(top).toContainText(/\$\d+\.\d+ to \$\d+\.\d+/);
  await top.getByRole('button', { name: /^Score \d+ of 100, show why$/ }).click();
  const why = page.getByRole('dialog');
  await expect(why).toContainText(/Why \d+ of 100/);
  for (const factor of ['Language', 'Source quality', 'Cost', 'Popularity', 'Rated 8.4/10']) await expect(why).toContainText(factor);
  await page.keyboard.press('Escape');
  await top.getByRole('button', { name: `Generate ${TITLE}` }).click();
  await expect(page.getByText('1 job queued')).toBeVisible();

  // Activity → Queue: per-stage progress and an ETA, pushed over the WebSocket.
  await page.goto('/activity/queue');
  const row = page.getByRole('row').filter({ has: page.getByRole('link', { name: TITLE }) });
  await expect(row.getByRole('progressbar', { name: /^Translating, \d+%$/ })).toBeVisible({ timeout: 60_000 });
  await expect(row).toContainText(/Translating · batch [1-9]\/\d+/);
  await expect(row).toContainText(/~\d+s/);
  const job = await waitForJob(api, (j) => j.type === 'generate' && j.title === TITLE);
  await updateSettings(api, 'translation', (t) => Object.assign(t, { batchSize: translation.batchSize, concurrency: translation.concurrency }));

  await page.getByRole('link', { name: 'History' }).click();
  await expect(page.getByRole('row').filter({ has: page.getByRole('link', { name: TITLE }) }).first()).toContainText('Completed');

  // Title detail lists the output and what it cost.
  await page.goto('/movies/1');
  await expect(page.getByText(/\.ass$/).first()).toBeVisible();
  await expect(page.getByText(/\$\d+\.\d{2,}/).first()).toBeVisible();

  // The output: Dialogue lines with three \N-separated lines and \c colour tags.
  const outputs = (await (await api.get('outputs', { params: { videoPath: job.videoPath! } })).json()) as { id: number; path: string }[];
  const ass = outputs.find((o) => o.path.endsWith('.ass'));
  expect(ass, 'an .ass output').toBeTruthy();
  const content = await (await api.get(`outputs/${ass!.id}/content`)).text();
  const dialogue = content.split('\n').filter((line) => line.startsWith('Dialogue:'));
  expect(dialogue.length).toBeGreaterThan(10);
  for (const line of dialogue) {
    expect(line.split('\\N').length, line).toBeGreaterThanOrEqual(3);
    expect(line, line).toMatch(/\\c&H[0-9A-Fa-f]{6}&/);
  }

  // Jellyfin was asked to refresh the file, and Radarr to rescan the movie (after its 30 s debounce).
  await expect.poll(async () => (await mockCalls(jellyfin, 'POST', '/Library/Media/Updated')).length).toBeGreaterThan(0);
  await expect
    .poll(async () => (await mockCalls(radarr, 'POST', '/api/v3/command')).map((c) => JSON.parse(c.body).name), { timeout: 45_000 })
    .toContain('RescanMovie');
});
