import { ensureConnection, expect, mockCalls, mockContext, test, updateSettings, waitForJob } from '../support/fixtures';

const TITLE = 'Le Dernier Croissant (2022)';

test('budget: a job above the per-job cap pauses, notifies, and finishes after an override', async ({ page, api, demo }) => {
  test.setTimeout(120_000);
  await ensureConnection(api, 'webhook', 'Demo webhook', { url: `${demo.mocks.notify.url}/hook/demo`, method: 'POST' });
  const notify = await mockContext(demo, 'notify');
  const budgets = await updateSettings(api, 'budgets', (b) => (b.jobLimitUsd = 0.001));
  try {
    // The dialog warns before anything is spent.
    await page.goto('/movies/1');
    // Regenerate works whether or not the title has outputs yet (the flows may run alone).
    await page.getByRole('button', { name: 'Regenerate', exact: true }).click();
    const dialog = page.getByRole('dialog');
    await expect(dialog).toContainText('Above the per-job budget of $0.001');
    await expect(dialog.getByRole('switch', { name: /^Replace existing outputs/ })).toBeChecked();
    await dialog.getByRole('button', { name: 'Regenerate', exact: true }).click();
    const job = await waitForJob(api, (j) => j.type === 'generate' && j.title === TITLE && j.status !== 'completed', ['paused']);
    expect(job.pauseReason).toBe('budget_job');

    await page.goto('/activity/queue');
    await expect(page.getByText('Paused: job budget reached').first()).toBeVisible();
    await expect
      .poll(async () => (await mockCalls(notify, 'POST', '/hook/demo')).map((c) => JSON.parse(c.body).event))
      .toContain('budget_cap');

    // Resume past the cap from the job drawer.
    await page.getByRole('link', { name: TITLE }).first().click();
    const drawer = page.getByRole('dialog', { name: TITLE });
    await expect(drawer.getByText('This job reached its budget.', { exact: false })).toBeVisible();
    await drawer.getByRole('button', { name: 'Resume and override budget' }).click();
    await page.getByRole('dialog', { name: 'Resume and override budget' }).getByRole('button', { name: 'Resume and override budget' }).click();
    await waitForJob(api, (j) => j.id === job.id);
  } finally {
    await updateSettings(api, 'budgets', (b) => (b.jobLimitUsd = budgets.jobLimitUsd));
  }
});
