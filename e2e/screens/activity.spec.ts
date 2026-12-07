import { capture, expect, mockApi, test, type MockState } from '../mocks/api';
import { base } from '../mocks/base';
import { activity, activityState } from '../mocks/handlers/activity';

/** Activity pages (03-ui.md §2, §5.10) and the states each one captures (§13.3). */
const PAGES: [path: string, pageId: string, heading: string, states: MockState[]][] = [
  ['/activity/queue', 'activity-queue', 'Queue', ['default', 'empty', 'error', 'loading']],
  ['/activity/history', 'activity-history', 'History', ['default', 'empty', 'error']],
  ['/activity/failed', 'activity-failed', 'Failed', ['default', 'empty', 'error']],
  ['/activity/blocklist', 'activity-blocklist', 'Blocklist', ['default', 'empty', 'error']],
  ['/activity/costs', 'activity-costs', 'Costs', ['default', 'empty', 'error']],
];

const EXPECTED: Record<MockState, string | null> = {
  default: null,
  empty: '[data-testid="empty-state"]',
  error: '[data-testid="error-state"]',
  loading: '[data-loading]',
};

for (const [path, pageId, heading, states] of PAGES) {
  test.describe(pageId, () => {
    for (const state of states) {
      test(state, async ({ page }) => {
        await mockApi(page, [[activity, state], base]);
        await page.goto(path);
        await expect(page.locator(`[data-page-id="${pageId}"]`)).toBeVisible();
        await expect(page.getByRole('heading', { level: 1, name: heading })).toBeVisible();
        const marker = EXPECTED[state];
        if (marker) await expect(page.locator(marker).first()).toBeVisible();
        await capture(page, pageId, state);
        if (state === 'default' && pageId !== 'activity-queue') await capture(page, pageId, state, { fullPage: true, axe: false });
      });
    }
  });
}

test('queue: running rows show stage, live bar and ETA; budget pauses show their reason', async ({ page }) => {
  await mockApi(page, [activity, base]);
  await page.goto('/activity/queue');
  const mireille = page.getByRole('link', { name: 'Le Voyage de Mireille (2021)' });
  await expect(mireille).toBeVisible();
  await expect(page.getByText('Paused: daily budget reached')).toBeVisible();
  await expect(page.getByText('Paused: job budget reached')).toBeVisible();
  await expect(page.getByText('$3.20 of $25.00 today').first()).toBeVisible();
  await capture(page, 'activity-queue', 'default', { fullPage: true, axe: false });
});

test('acceptance 1: job.progress moves the bar, stage and ETA without refetching the queue', async ({ page }) => {
  const api = await mockApi(page, [activity, base]);
  await page.goto('/activity/queue');
  await expect(page.getByRole('progressbar', { name: 'Translating, 62%' })).toBeVisible();
  await page.waitForLoadState('networkidle');
  await expect.poll(() => api.socketUrls.length).toBeGreaterThan(0); // events reach open sockets only
  // The sidebar badge (pageSize=1) is refetched on its own schedule; the page's query must not be.
  const queueRequests = () =>
    api.requests.filter((r) => new URL(r.url()).pathname === '/api/v1/queue' && new URL(r.url()).searchParams.get('pageSize') !== '1').length;
  const before = queueRequests();
  for (const [overall, done, eta] of [[0.66, 5, 420], [0.71, 6, 300]] as const) {
    api.push('job.progress', {
      jobId: 101, status: 'running', stage: 'translate', stageIndex: 8, stageCount: 12, stageProgress: done / 9,
      overall, message: `Translating cues ${done * 160}`, done, total: 9, etaSeconds: eta, costUsd: 0.91,
    });
  }
  // Paused job 104 already sits at "Translating, 71%": the second bar is job 101's (table row or card).
  await expect(page.getByRole('progressbar', { name: 'Translating, 71%' })).toHaveCount(2);
  await expect(page.getByText('Translating · batch 6/9')).toBeVisible();
  await expect(page.getByText('~5m 00s').first()).toBeVisible();
  expect(queueRequests()).toBe(before);
});

test('acceptance 2: pause and priority call the API and show the returned state', async ({ page }, info) => {
  test.skip(info.project.name !== 'desktop-dark', 'behaviour, one project is enough');
  const api = await mockApi(page, [activity, base]);
  await page.goto('/activity/queue');
  const pause = page.waitForRequest((r) => r.method() === 'POST' && r.url().endsWith('/api/v1/jobs/102/pause'));
  await page.getByRole('button', { name: 'Pause: Kanazawa Rain Diary S02E05' }).click();
  await pause;
  await expect(page.getByText('Paused: paused by a user')).toBeVisible();
  await page.getByRole('button', { name: 'More actions: Marée Basse à Saint-Ouen (2019)' }).click();
  await page.getByRole('menuitem', { name: 'Raise priority' }).click();
  await expect.poll(() => activityState(api).jobs.find((j) => j.id === 105)?.priority).toBe(0);
});

test('acceptance 3: budget banner, paused reason and resume with override in the drawer', async ({ page }) => {
  const api = await mockApi(page, [activity, base]);
  await page.goto('/activity/queue');
  await expect(page.getByRole('link', { name: 'El Jardín de las Horas Lentas (2022)' })).toBeVisible();
  await page.waitForLoadState('networkidle');
  await expect.poll(() => api.socketUrls.length).toBeGreaterThan(0); // events reach open sockets only
  activityState(api).summary.todayUsd = 25.18; // the spend that tripped the cap; the strip refetches it
  api.push('budget.cap_reached', { scope: 'daily', limitUsd: 25, spentUsd: 25.18, estimateUsd: 0.6, jobId: 103, jobTitle: 'Rue des Cerisiers Bleus S01E04' });
  await expect(page.getByText('Daily budget reached: $25.18 of $25.00 spent today. “Rue des Cerisiers Bleus S01E04” is paused.')).toBeVisible();
  await expect(page.getByRole('link', { name: 'Budget settings' })).toHaveAttribute('href', '/settings/translation#budgets');
  await expect(page.getByText('$25.18 of $25.00 today')).toBeVisible();
  await capture(page, 'activity-queue', 'budget-paused');

  await page.getByRole('link', { name: 'El Jardín de las Horas Lentas (2022)' }).click();
  const drawer = page.getByRole('dialog', { name: 'El Jardín de las Horas Lentas (2022)' });
  await expect(drawer.getByText('This job reached its budget.', { exact: false })).toBeVisible();
  await capture(page, 'activity-queue', 'budget-paused-drawer');
  const resume = page.waitForRequest((r) => r.url().endsWith('/api/v1/jobs/104/resume'));
  await drawer.getByRole('button', { name: 'Resume and override budget' }).click();
  await page.getByRole('dialog', { name: 'Resume and override budget' }).getByRole('button', { name: 'Resume and override budget' }).click();
  expect((await resume).postDataJSON()).toEqual({ overrideBudget: true });
  await expect(drawer.getByText('Queued').first()).toBeVisible();
});

test('an unknown price names the model and links banner and drawer to the price table (issue #10)', async ({ page }) => {
  const title = 'El Jardín de las Horas Lentas (2022)';
  const api = await mockApi(page, [activity, base]);
  const paused = activityState(api).jobs.find((j) => j.id === 104);
  Object.assign(paused ?? {}, { pauseReason: 'price_unknown', progressMessage: 'No price for invented-chat-8b in the price table' });
  await page.goto('/activity/queue');
  await expect(page.getByRole('link', { name: title })).toBeVisible();
  await page.waitForLoadState('networkidle');
  await expect.poll(() => api.socketUrls.length).toBeGreaterThan(0); // events reach open sockets only
  api.push('budget.cap_reached', { scope: 'price_unknown', limitUsd: null, spentUsd: 0, estimateUsd: null, jobId: 104, jobTitle: title, model: 'invented-chat-8b' });
  await expect(page.getByText(`A job uses invented-chat-8b, which has no price in the price table. “${title}” is paused.`)).toBeVisible();
  await expect(page.getByRole('link', { name: 'Price table' })).toHaveAttribute('href', '/settings/translation#price-table');
  await capture(page, 'activity-queue', 'price-unknown');

  await page.getByRole('link', { name: title }).click();
  const drawer = page.getByRole('dialog', { name: title });
  await expect(drawer.getByText('No price for invented-chat-8b in the price table. Add its price', { exact: false })).toBeVisible();
  await expect(drawer.getByRole('link', { name: 'Open the price table' })).toHaveAttribute('href', '/settings/translation#price-table');
  await capture(page, 'activity-queue', 'price-unknown-drawer');
});

test('drawer: a job paused because its model is gone names the model and links the translation settings', async ({ page }) => {
  const api = await mockApi(page, [activity, base]);
  await page.goto('/activity/queue');
  await expect(page.getByRole('link', { name: 'El Jardín de las Horas Lentas (2022)' })).toBeVisible();
  const state = activityState(api);
  const message = 'model claude-example-1 is no longer offered; choose another in Settings → Translation';
  state.jobs = state.jobs.map((j) =>
    j.id === 104 ? { ...j, pauseReason: 'model_unavailable', errorCode: 'model_unavailable', errorMessage: message } : j,
  );
  await page.goto('/activity/queue?job=104');
  const drawer = page.getByRole('dialog', { name: 'El Jardín de las Horas Lentas (2022)' });
  await expect(drawer.getByText(message)).toBeVisible();
  await expect(drawer.getByText('Saving a new model there resumes the job where it stopped.')).toBeVisible();
  await capture(page, 'activity-queue', 'model-paused-drawer');
  await drawer.getByRole('link', { name: 'Open translation settings' }).click();
  await expect(page).toHaveURL('/settings/translation');
});

test('drawer: stages with live bars, batches, warnings, ledger; Esc closes it', async ({ page }) => {
  await mockApi(page, [activity, base]);
  await page.goto('/activity/queue?job=101');
  const drawer = page.getByRole('dialog', { name: 'Le Voyage de Mireille (2021)' });
  await expect(drawer.getByTestId('stage-translate').getByText('batch 4/9')).toBeVisible();
  await expect(drawer.getByRole('table', { name: 'Billed calls' }).or(drawer.getByRole('list', { name: 'Billed calls' }))).toBeVisible();
  await capture(page, 'activity-queue', 'drawer-open');
  await page.keyboard.press('Escape');
  await expect(page).toHaveURL('/activity/queue');
  await expect(page.getByRole('dialog')).toHaveCount(0);
});

test('drawer: a failed job shows its failed stage and error block', async ({ page }) => {
  await mockApi(page, [activity, base]);
  await page.goto('/activity/failed?job=89');
  const drawer = page.getByRole('dialog', { name: 'Marée Basse à Saint-Ouen (2019)' });
  await expect(drawer.getByTestId('stage-transcribe').getByText('Failed')).toBeVisible();
  await expect(drawer.getByText('transcription_failed').first()).toBeVisible();
  await capture(page, 'activity-failed', 'drawer-open');
  // Scroll the drawer to its end: Result, Billed calls, Payload and View logs.
  await drawer.getByRole('link', { name: 'View logs' }).scrollIntoViewIfNeeded();
  await expect(drawer.getByRole('link', { name: 'View logs' })).toBeInViewport();
  await capture(page, 'activity-failed', 'drawer-open-scrolled', { axe: false });
});

test('drawer: a completed job shows every stage done, its result and billed calls', async ({ page }) => {
  await mockApi(page, [activity, base]);
  await page.goto('/activity/history?job=91');
  const drawer = page.getByRole('dialog', { name: 'Rue des Cerisiers Bleus S01E03' });
  await expect(drawer.getByTestId('stage-write').getByText('Completed')).toBeVisible();
  await expect(drawer.getByTestId('job-facts')).toContainText(/· [1-9][\d,]* tokens$/); // from the job's ledger rows
  await capture(page, 'activity-history', 'drawer-open');
  // Scroll the drawer to its end: Result, Billed calls, Payload and View logs.
  await drawer.getByRole('link', { name: 'View logs' }).scrollIntoViewIfNeeded();
  await expect(drawer.getByRole('link', { name: 'View logs' })).toBeInViewport();
  await capture(page, 'activity-history', 'drawer-open-scrolled', { axe: false });
});

test('history: filters and bulk select', async ({ page }) => {
  await mockApi(page, [activity, base]);
  await page.goto('/activity/history');
  await expect(page.getByRole('link', { name: 'Rue des Cerisiers Bleus S01E03', exact: true })).toBeVisible();
  await page.getByRole('button', { name: 'Select' }).click();
  await page.getByRole('checkbox', { name: 'Select row' }).nth(0).check();
  await page.getByRole('checkbox', { name: 'Select row' }).nth(2).check();
  await expect(page.getByText('2 jobs selected')).toBeVisible();
  await capture(page, 'activity-history', 'bulk-select');
  await page.keyboard.press('Escape');
  await expect(page.getByText('2 jobs selected')).toHaveCount(0);

  await page.goto('/activity/history?status=failed&since=7d');
  await expect(page.getByRole('link', { name: 'Marée Basse à Saint-Ouen (2019)' })).toBeVisible();
  await expect(page.getByRole('link', { name: 'Rue des Cerisiers Bleus S01E03', exact: true })).toHaveCount(0);
  await capture(page, 'activity-history', 'filtered');
});

test('failed: retry from scratch asks first, then queues the job', async ({ page }, info) => {
  test.skip(info.project.name !== 'desktop-dark', 'behaviour, one project is enough');
  const api = await mockApi(page, [activity, base]);
  await page.goto('/activity/failed');
  await page.getByRole('button', { name: 'Retry from scratch: Les Chaussettes de Clémence (2022)' }).click();
  const retry = page.waitForRequest((r) => r.url().endsWith('/api/v1/jobs/84/retry'));
  await page.getByRole('dialog', { name: 'Retry from scratch' }).getByRole('button', { name: 'Retry from scratch' }).click();
  expect((await retry).postDataJSON()).toEqual({ fromScratch: true });
  await expect.poll(() => activityState(api).jobs.find((j) => j.id === 84)?.status).toBe('queued');
});

test('blocklist: add modal and remove', async ({ page }) => {
  const api = await mockApi(page, [activity, base]);
  await page.goto('/activity/blocklist');
  await expect(page.getByText('Duplicate cut, the theatrical version is enough')).toBeVisible();
  await page.getByRole('button', { name: 'Add' }).first().click();
  const dialog = page.getByRole('dialog', { name: 'Add to blocklist' });
  await dialog.getByRole('textbox', { name: /Video path/ }).fill('/media/movies/Invented Short (2025)/Invented Short (2025).mkv');
  await capture(page, 'activity-blocklist', 'modal-open');
  await dialog.getByRole('button', { name: 'Add to blocklist' }).click();
  await expect(dialog).toHaveCount(0);
  await expect.poll(() => activityState(api).blocklist.length).toBe(5);
  await page.getByRole('button', { name: /^Remove .*Concert pour Quatre Saisons.* from the blocklist$/ }).click();
  await expect.poll(() => activityState(api).blocklist.length).toBe(4);
});

test('keyboard: Tab reaches the toolbar and the first job; Enter opens the drawer, Esc returns focus', async ({ page }, info) => {
  test.skip(!!info.project.use.isMobile, 'keyboard walk runs on desktop');
  await mockApi(page, [activity, base]);
  await page.goto('/activity/queue');
  const first = page.getByRole('link', { name: 'Le Voyage de Mireille (2021)' });
  await expect(first).toBeVisible();
  const heading = page.getByRole('heading', { level: 1, name: 'Queue' });
  const tabTo = async (target: typeof first, key: 'Tab' | 'Shift+Tab') => {
    for (let i = 0; i < 40 && !(await target.evaluate((el) => el === document.activeElement)); i++) await page.keyboard.press(key);
    await expect(target).toBeFocused();
  };
  await heading.focus();
  await tabTo(page.getByRole('button', { name: 'Refresh' }), 'Shift+Tab');
  await heading.focus();
  await tabTo(first, 'Tab');
  await page.keyboard.press('Enter');
  await expect(page.getByRole('dialog', { name: 'Le Voyage de Mireille (2021)' })).toBeVisible();
  await page.keyboard.press('Escape');
  await expect(first).toBeFocused();
});
