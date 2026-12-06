import type { APIRequestContext } from '@playwright/test';
import { killDemo, restartDemo, restartFromApi } from '../support/demo';
import { configDir, expect, getApiKey, mockContext, test, updateSettings, waitForJob, type GeneratedFile, type Job, type JobDetail } from '../support/fixtures';

const TITLE = 'El Faro de Papel (2021)';

const detail = async (api: APIRequestContext, id: number) => (await (await api.get(`jobs/${id}`)).json()) as JobDetail;

test('lesson7: resume after restart mid-job (killed, then restarted from the API)', async ({ page, api, demo, baseURL }) => {
  // Two app restarts; on a loaded machine one start alone can take a minute.
  test.setTimeout(360_000);
  // Whisper, then the transcript's cues in batches of 5 (three batches) translated one at a time.
  // The Anthropic mock's gate (kept across restarts) decides where the job stands at each restart:
  // batch 2 is held at the kill, batch 3 at the API restart.
  const translation = await updateSettings(api, 'translation', (t) => Object.assign(t, { batchSize: 5, concurrency: 1 }));
  const anthropic = await mockContext(demo, 'anthropic');
  const gate = async (answer?: number | null) => {
    const response = answer === undefined ? await anthropic.get('/__mock/gate') : await anthropic.post('/__mock/gate', { data: { answer } });
    expect(response.ok(), await response.text()).toBeTruthy();
    return (await response.json()) as { answer: number | null; held: number };
  };
  const held = async () => (await gate()).held;
  await gate(1); // answer batch 1, hold batch 2
  // A repeated run (--repeat-each) starts from an ungenerated title again: drop earlier outputs.
  const earlier = ((await (await api.get('outputs')).json()) as GeneratedFile[]).filter((o) => o.path.includes(`/${TITLE}/`));
  for (const output of earlier) {
    const removed = await api.delete(`outputs/${output.id}`);
    expect(removed.status(), await removed.text()).toBe(200);
    expect(((await removed.json()) as { deleted: string[] }).deleted).toEqual([output.path]);
  }

  await page.goto('/movies/2');
  await page.getByRole('button', { name: 'Generate', exact: true }).first().click();
  await page.getByRole('dialog').getByRole('button', { name: 'Generate', exact: true }).click();
  await expect(page.getByText('1 job queued')).toBeVisible();
  const job = await waitForJob(api, (j) => j.type === 'generate' && j.title === TITLE, ['running']);

  // Translate batches done; must never go backwards across the restarts.
  let highest = 0;
  const translated = async () => {
    const done = (await detail(api, job.id)).batches.translate?.completed ?? 0;
    expect(done, 'translate batches never go backwards').toBeGreaterThanOrEqual(highest);
    highest = done;
    return done;
  };
  const heldAt = async (completed: number, message: string) => {
    await expect.poll(held, { timeout: 90_000, message }).toBe(1);
    await expect.poll(translated, { message: `${message}: batches done` }).toBe(completed);
    const now = await detail(api, job.id);
    expect(now.status).toBe('running');
    expect(now.batches.translate.total).toBe(3);
  };

  await heldAt(1, 'batch 2 held before the kill');
  const transcribed = (await detail(api, job.id)).stages.find((s) => s.stage === 'transcribe')!;
  expect(transcribed.status).toBe('completed');

  // 1. The process dies without any shutdown (SIGKILL) while batch 2 is in flight, then starts
  // again on the same config. The resumed job asks for batch 2 again and meets the kept gate.
  await killDemo(configDir());
  await restartDemo(configDir());
  await page.reload();
  await expect(page.getByRole('heading', { level: 1, name: 'El Faro de Papel' })).toBeVisible({ timeout: 30_000 });
  await heldAt(1, 'batch 2 asked for again after the kill');
  await gate(1); // answer batch 2, hold batch 3
  await heldAt(2, 'batch 3 held before the API restart');

  // 2. A graceful restart from the API (the process re-executes itself) while batch 3 is in
  // flight; the restarted job asks for batch 3 again, held until the gate opens.
  await restartFromApi(baseURL!, await getApiKey(baseURL!), 120_000); // as long as startDemo allows
  await page.reload();
  await heldAt(2, 'batch 3 asked for again after the API restart');
  await gate(null);
  const done = await waitForJob(api, (j) => j.id === job.id, ['completed'], 120_000);
  await translated();

  const after = await detail(api, done.id);
  expect(after.stages.find((s) => s.stage === 'transcribe')?.finishedAt, 'transcribe was not repeated').toBe(transcribed.finishedAt);
  expect(after.batches.translate.completed).toBe(after.batches.translate.total);
  const outputs = (await (await api.get('outputs', { params: { videoPath: done.videoPath! } })).json()) as GeneratedFile[];
  expect(outputs.filter((o) => o.path.endsWith('.ass')), 'output written once').toHaveLength(1);
  const jobs = (await (await api.get('history', { params: { type: 'generate', pageSize: 100 } })).json()) as { records: Job[] };
  // The restarts resumed this job instead of adding one (earlier runs of this flow may have jobs too).
  expect(jobs.records.filter((j) => j.videoPath === done.videoPath && j.id >= job.id).map((j) => [j.id, j.status])).toEqual([[job.id, 'completed']]);

  await updateSettings(api, 'translation', (t) => Object.assign(t, { batchSize: translation.batchSize, concurrency: translation.concurrency }));
  await expect(page.getByRole('heading', { level: 1, name: 'El Faro de Papel' })).toBeVisible();
});
