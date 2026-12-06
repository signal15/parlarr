import { expect, mockContext, test, updateSettings, waitForJob } from '../support/fixtures';

const TITLE = 'El Faro de Papel (2021)';

test('failures: a failing model fails the job with its error; Retry completes once the model recovers', async ({ page, api, demo }) => {
  test.setTimeout(150_000);
  const anthropic = await mockContext(demo, 'anthropic');
  // No request retries and one attempt per job, so the failure shows at once (not after backoffs).
  const translation = await updateSettings(api, 'translation', (t) => (t.retries = 0));
  const jobs = await updateSettings(api, 'jobs', (j) => (j.maxAttempts = 1));
  try {
    await anthropic.post('/__mock/faults', { data: { match: 'POST /v1/messages', kind: 'status', status: 500, times: null } });
    const started = Date.now();
    await page.goto('/movies/2');
    // Regenerate works whether or not the title has outputs yet (the flows may run alone).
    await page.getByRole('button', { name: 'Regenerate', exact: true }).click();
    const dialog = page.getByRole('dialog');
    await expect(dialog.getByRole('switch', { name: /^Replace existing outputs/ })).toBeChecked();
    await dialog.getByRole('button', { name: 'Regenerate', exact: true }).click();
    const failed = await waitForJob(api, (j) => j.type === 'generate' && j.title === TITLE && Date.parse(j.createdAt) >= started - 2_000, ['failed']);
    expect(failed.errorCode).toBeTruthy();

    // Activity → Failed shows the error code and message.
    await page.goto('/activity/failed');
    const row = page.getByRole('row').filter({ has: page.getByRole('link', { name: TITLE }) }).first();
    await expect(row).toBeVisible();
    await row.getByRole('link', { name: TITLE }).click();
    const drawer = page.getByRole('dialog', { name: TITLE });
    await expect(drawer.getByText(failed.errorCode!).first()).toBeVisible();
    await expect(drawer.getByText(failed.errorMessage!, { exact: false }).first()).toBeVisible();
    await page.keyboard.press('Escape');

    // The model recovers; Retry resumes the job.
    await anthropic.post('/__mock/reset');
    await anthropic.post('/__mock/latency', { data: { seconds: 0.3 } });
    await row.getByRole('button', { name: `Retry: ${TITLE}` }).click();
    await waitForJob(api, (j) => j.id === failed.id);
  } finally {
    await updateSettings(api, 'translation', (t) => (t.retries = translation.retries));
    await updateSettings(api, 'jobs', (j) => (j.maxAttempts = jobs.maxAttempts));
  }

  // Costs and the blocklist (the remaining Activity pages).
  await page.goto('/activity/costs');
  await expect(page.getByRole('heading', { level: 1 })).toBeVisible();
  await expect(page.getByText(/\$\d+\.\d{2,}/).first()).toBeVisible();
  await page.goto('/activity/blocklist');
  await expect(page.getByRole('heading', { level: 1 })).toBeVisible();
});
