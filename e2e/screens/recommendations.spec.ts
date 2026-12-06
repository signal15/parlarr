import type { Page } from '@playwright/test';
import { capture, expect, mockApi, test, type MockState } from '../mocks/api';
import { base } from '../mocks/base';
import { recommendations } from '../mocks/fixtures/recommendations';
import { recommendationsMocks, recommendationsState, servePosters, stateOf } from '../mocks/handlers/recommendations';

/** Recommendations pages (03-ui.md §2, §5.7–5.9) and the states each one captures (§13.3). */
const PAGES: [path: string, pageId: string, heading: string, states: MockState[]][] = [
  ['/recommendations', 'recommendations', 'Recommended', ['default', 'empty', 'error', 'loading']],
  ['/recommendations/rules', 'recommendations-rules', 'Auto-generate rules', ['default', 'empty', 'error']],
  ['/recommendations/add?tab=path', 'recommendations-add', 'Add manually', ['default', 'error']],
];

const EXPECTED: Record<MockState, string | null> = {
  default: null,
  empty: '[data-testid="empty-state"]',
  error: '[data-testid="error-state"]',
  loading: '[data-loading]',
};

async function open(page: Page, path: string, state: MockState = 'default') {
  const api = await mockApi(page, [[recommendationsMocks, state], base]);
  await servePosters(page);
  await page.goto(path);
  return api;
}

const row = (page: Page, title: string) =>
  page.getByRole(test.info().project.use.isMobile ? 'listitem' : 'row').filter({ has: page.getByRole('link', { name: title, exact: true }) });

for (const [path, pageId, heading, states] of PAGES) {
  test.describe(pageId, () => {
    for (const state of states) {
      test(state, async ({ page }) => {
        await open(page, path, state);
        await expect(page.locator(`[data-page-id="${pageId}"]`)).toBeVisible();
        await expect(page.getByRole('heading', { level: 1, name: heading })).toBeVisible();
        const marker = EXPECTED[state];
        if (marker) await expect(page.locator(marker).first()).toBeVisible();
        await capture(page, pageId, state);
        if (state === 'default') await capture(page, pageId, state, { fullPage: true, axe: false });
      });
    }
  });
}

test('recommendations: no learning language leads to Settings', async ({ page }) => {
  const api = await mockApi(page, [[recommendationsMocks, 'empty'], base]);
  recommendationsState({ store: api.store, state: 'empty' }).learning = [];
  await page.goto('/recommendations');
  const link = page.getByRole('link', { name: 'Add a learning language' });
  await expect(link).toHaveAttribute('href', '/settings/languages');
  await capture(page, 'recommendations', 'empty-no-language');
});

test('recommendations: every score opens its explanation (keyboard)', async ({ page }) => {
  await open(page, '/recommendations');
  const shown = Math.round(recommendations()[0].score);
  const score = page.getByRole('button', { name: `Score ${shown} of 100, show why` });
  await score.focus();
  await page.keyboard.press('Enter');
  const dialog = page.getByRole('dialog');
  await expect(dialog.getByText(`Why ${shown} of 100`)).toBeVisible();
  for (const factor of ['Language', 'Source quality', 'Cost', 'Popularity', 'Audio language']) {
    await expect(dialog.getByText(factor, { exact: true })).toBeVisible();
  }
  await expect(dialog.getByText('A full text subtitle track is available.')).toBeVisible();
  await expect(dialog.getByText('30 of 30').first()).toBeVisible();
  await capture(page, 'recommendations', 'breakdown-open');
  await page.keyboard.press('Escape');
  await expect(dialog).toBeHidden();
});

test('acceptance 6: one-click Generate enqueues and the row shows Queued', async ({ page }) => {
  const api = await open(page, '/recommendations');
  const film = row(page, 'La Boulangère de Minuit (2022)');
  await film.getByRole('button', { name: 'Generate La Boulangère de Minuit (2022)' }).click();
  await expect(film.getByText('Queued')).toBeVisible();
  await expect(page.getByText('1 job queued')).toBeVisible();
  expect(stateOf(api).writes.find((w) => w.path === '/library/generate')?.body).toEqual({ movieIds: [11], language: 'fr', priority: 0 });
});

test('recommendations: bulk Generate confirms the estimate and priority', async ({ page }) => {
  const api = await open(page, '/recommendations');
  await page.getByRole('button', { name: 'Select', exact: true }).click();
  await row(page, 'La Boulangère de Minuit (2022)').getByRole('checkbox').check();
  await row(page, 'Kumo no Ressha (2019)').getByRole('checkbox').check();
  await expect(page.getByText('2 titles selected')).toBeVisible();
  await capture(page, 'recommendations', 'bulk-select');
  await page.getByRole('button', { name: 'Generate selected' }).click();
  const dialog = page.getByRole('dialog', { name: 'Generate 2 titles' });
  await expect(dialog.getByText('$1.15')).toBeVisible();
  await dialog.getByText('Low', { exact: true }).click();
  await capture(page, 'recommendations', 'confirm-open');
  await dialog.getByRole('button', { name: 'Generate', exact: true }).click();
  await expect(page.getByText('2 jobs queued')).toBeVisible();
  const generates = stateOf(api).writes.filter((w) => w.path === '/library/generate').map((w) => w.body);
  expect(generates).toEqual([
    { movieIds: [11], seriesIds: [], language: 'fr', priority: -10 },
    { movieIds: [13], seriesIds: [], language: 'ja', priority: -10 },
  ]);
});

test('recommendations: filters go to the API and the URL', async ({ page }) => {
  const api = await open(page, '/recommendations');
  const mobile = test.info().project.use.isMobile;
  if (mobile) {
    await page.getByRole('button', { name: 'Filters', exact: true }).click(); // below sm the filters sit in a popover
    await capture(page, 'recommendations', 'filters-open');
  }
  await page.locator('label[for$="-series"]').click();
  if (mobile) await expect(page.getByRole('button', { name: 'Filters (1 active)' })).toBeVisible();
  await expect(page).toHaveURL(/kind=series/);
  await expect(page.getByRole('link', { name: 'Les Escargots de Minuit', exact: true })).toBeVisible();
  await expect(page.getByRole('link', { name: 'La Boulangère de Minuit (2022)' })).toBeHidden();
  const last = api.requests.filter((r) => new URL(r.url()).pathname === '/api/v1/recommendations').at(-1);
  expect(new URL(last?.url() ?? '').searchParams.get('kind')).toBe('series');
});

test('rules: add a rule with a preview, then delete it', async ({ page }) => {
  const api = await open(page, '/recommendations/rules');
  await page.getByRole('button', { name: 'Add rule' }).first().click();
  const dialog = page.getByRole('dialog', { name: 'Add rule' });
  await dialog.getByRole('button', { name: 'Save' }).click();
  await expect(dialog.getByText('Enter a name.')).toBeVisible();
  await dialog.getByLabel('Name').fill('Spanish evenings');
  await dialog.getByLabel('Tags').fill('learn');
  await dialog.getByLabel('Tags').press('Enter');
  await dialog.getByRole('button', { name: 'Preview' }).click();
  await expect(dialog.getByText('4 files match now · Estimated cost $2.41')).toBeVisible();
  await capture(page, 'recommendations-rules', 'editor-open');
  await dialog.getByRole('button', { name: 'Save' }).click();
  await expect(dialog).toBeHidden();
  const saved = stateOf(api).writes.find((w) => w.method === 'POST' && w.path === '/rules')?.body as Record<string, unknown>;
  expect(saved).toMatchObject({ name: 'Spanish evenings', tags: ['learn'], onImport: true, episodeScope: 'new_only', maxItemsPerRun: 20 });
  expect(stateOf(api).writes.filter((w) => w.path === '/rules')).toHaveLength(1); // the preview saved nothing
  const ruleRow = page.getByRole(test.info().project.use.isMobile ? 'listitem' : 'row').filter({ hasText: 'Spanish evenings' });
  await expect(ruleRow).toBeVisible();
  if (test.info().project.use.isMobile) {
    await ruleRow.getByRole('button', { name: 'Actions' }).click();
    await page.getByRole('menuitem', { name: 'Delete' }).click();
  } else {
    await ruleRow.getByRole('button', { name: 'Delete' }).click();
  }
  await page.getByRole('dialog', { name: 'Delete rule' }).getByRole('button', { name: 'Delete rule' }).click();
  await expect(ruleRow).toBeHidden();
});

test('rules: the enabled switch saves the whole rule', async ({ page }) => {
  const api = await open(page, '/recommendations/rules');
  const toggle = page.getByRole('switch', { name: 'Enable Weekend films' });
  await toggle.click({ force: true });
  await expect.poll(() => stateOf(api).writes.find((w) => w.method === 'PUT')?.body).toMatchObject({ name: 'Weekend films', enabled: true, kinds: ['movie'] });
  await expect(toggle).toBeChecked();
});

test('add manually: search the library by title', async ({ page }) => {
  await open(page, '/recommendations/add');
  await page.getByRole('searchbox', { name: 'Search the library' }).fill('minuit');
  await expect(page.getByRole('link', { name: /^La Boulangère de Minuit/ })).toHaveAttribute('href', '/movies/11');
  await expect(page.getByRole('link', { name: /^Les Escargots de Minuit/ })).toHaveAttribute('href', '/series/21');
  await capture(page, 'recommendations-add', 'search');
});

test('add manually: an empty search says so', async ({ page }) => {
  await open(page, '/recommendations/add', 'empty');
  await page.getByRole('searchbox', { name: 'Search the library' }).fill('zzz');
  await expect(page.getByText('No titles match "zzz".')).toBeVisible();
  await capture(page, 'recommendations-add', 'empty');
});

test('add manually: pick files by path and generate', async ({ page }) => {
  const api = await open(page, '/recommendations/add?tab=path');
  await page.getByRole('button', { name: 'media' }).click();
  await page.getByRole('button', { name: 'films' }).click();
  await page.getByRole('checkbox', { name: 'Select La Boulangère de Minuit (2022).mkv' }).check();
  await page.getByRole('checkbox', { name: 'Select Le Jardin Suspendu (2017).mkv' }).check();
  await expect(page.getByText('2 files selected')).toBeVisible();
  await expect(page.getByText('Estimated cost $0.84 · 21m 40s')).toBeVisible();
  await page.getByRole('combobox', { name: 'Language' }).click();
  await page.getByRole('option', { name: 'French' }).click();
  await capture(page, 'recommendations-add', 'selected');
  await page.getByRole('button', { name: 'Generate' }).click();
  await expect(page.getByText('2 jobs queued')).toBeVisible();
  expect(stateOf(api).writes.find((w) => w.path === '/generate')?.body).toEqual({
    videoPaths: ['/media/films/La Boulangère de Minuit (2022).mkv', '/media/films/Le Jardin Suspendu (2017).mkv'],
    regenerate: false,
    language: 'fr',
    layout: null,
  });
});
