import { capture, expect, mockApi, test, type MockState } from '../mocks/api';
import { base, shellState } from '../mocks/base';
import { library, libraryState, mockCovers } from '../mocks/handlers/library';
import { title } from '../mocks/handlers/title';

/** Movies and Series (03-ui.md §5.3, §6) and the states each captures (§13.3). */
const PAGES: [path: string, pageId: string, heading: string][] = [
  ['/movies', 'library-movies', 'Movies'],
  ['/series', 'library-series', 'Series'],
];

const MARKER: Record<MockState, string | null> = {
  default: '[data-testid="poster-grid"]',
  empty: '[data-testid="empty-state"]',
  error: '[data-testid="error-state"]',
  loading: '[data-loading]',
};

for (const [path, pageId, heading] of PAGES) {
  test.describe(pageId, () => {
    for (const state of ['default', 'empty', 'error', 'loading'] as MockState[]) {
      test(state, async ({ page }) => {
        const api = await mockApi(page, [[library, state], base]);
        await mockCovers(page, api);
        await page.goto(path);
        await expect(page.getByRole('heading', { level: 1, name: heading })).toBeVisible();
        await expect(page.locator(MARKER[state] as string).first()).toBeVisible();
        if (state === 'empty') await expect(page.getByRole('link', { name: path === '/movies' ? 'Connect Radarr' : 'Connect Sonarr' })).toBeVisible();
        await capture(page, pageId, state);
      });
    }

    for (const view of ['table', 'overview'] as const) {
      test(`${view} view`, async ({ page }) => {
        const api = await mockApi(page, [library, base]);
        await mockCovers(page, api);
        await page.goto(`${path}?view=${view}`);
        const list = view === 'table' ? page.getByRole('table', { name: heading }).or(page.getByRole('list', { name: heading })) : page.getByTestId('overview-list');
        await expect(list).toBeVisible(); // the table becomes cards below sm
        await capture(page, pageId, view);
        await capture(page, pageId, view, { fullPage: true, axe: false });
      });
    }

    test('bulk-select and filters-open', async ({ page }) => {
      const api = await mockApi(page, [library, base]);
      await mockCovers(page, api);
      await page.goto(path);
      await page.getByRole('button', { name: 'Select', exact: true }).click();
      const items = page.getByRole('checkbox');
      await items.nth(0).click();
      await items.nth(2).click();
      await expect(page.getByText(path === '/movies' ? '2 movies selected' : '2 series selected')).toBeVisible();
      await capture(page, pageId, 'bulk-select');
      await page.getByRole('button', { name: 'Done selecting' }).click();
      await page.getByRole('button', { name: 'Filter' }).click();
      await expect(page.getByRole('button', { name: 'Out of date' })).toBeVisible();
      await capture(page, pageId, 'filters-open', { axe: false });
    });
  });
}

test('acceptance 3: the view switch persists and filters and search narrow the list', async ({ page }, info) => {
  test.skip(info.project.name !== 'desktop-dark', 'behaviour, one project is enough');
  const api = await mockApi(page, [library, base]);
  await page.goto('/movies');
  await expect(page.getByTestId('poster-grid')).toBeVisible();
  const saved = page.waitForRequest((r) => r.method() === 'PUT' && r.url().endsWith('/api/v1/settings/ui'));
  await page.locator('label').filter({ hasText: 'Table' }).click();
  await expect(page).toHaveURL(/view=table/);
  expect((await saved).postDataJSON()).toMatchObject({ libraryView: 'table' });
  expect(shellState(api).ui.libraryView).toBe('table');
  await expect(page.getByRole('table', { name: 'Movies' })).toBeVisible();
  await page.goto('/movies'); // no ?view=: the stored choice wins
  await expect(page.getByRole('table', { name: 'Movies' })).toBeVisible();
  expect(await page.evaluate(() => localStorage.getItem('parlarr.view.movies'))).toBe('"table"');

  const rows = page.getByRole('table', { name: 'Movies' }).locator('tbody tr');
  await expect(rows).toHaveCount(12);
  await page.getByRole('button', { name: 'Filter' }).click();
  await page.getByRole('button', { name: 'Out of date' }).click();
  await expect(page).toHaveURL(/generation=out_of_date/);
  await expect(rows).toHaveCount(1);
  await expect(rows.first()).toContainText('Les Chaussettes de Clémence');
  await page.keyboard.press('Escape');
  await page.getByRole('button', { name: 'Remove filter Generation' }).click();
  await expect(rows).toHaveCount(12);
  await page.getByRole('textbox', { name: 'Search movies' }).fill('bicy');
  await expect(page).toHaveURL(/search=bicy/);
  await expect(rows).toHaveCount(1);
  await expect(rows.first()).toContainText('La Bicyclette Rouge');
  await page.getByRole('button', { name: 'Clear filters' }).first().click();
  await expect(rows).toHaveCount(12);
});

test('acceptance 7: badges show every text-track and generation status', async ({ page }, info) => {
  test.skip(info.project.name !== 'desktop-dark', 'behaviour, one project is enough');
  await mockApi(page, [library, base]);
  await page.goto('/movies?view=table');
  const table = page.getByRole('table', { name: 'Movies' });
  for (const label of ['Full text track', 'Forced only', 'Image only', 'No text track', 'Not probed', 'Not generated', 'Queued', 'Generating', 'Generated', 'Out of date', 'Failed']) {
    await expect(table.getByText(label, { exact: true }).first(), label).toBeVisible();
  }
});

test('bulk: generate and set a layout override for the selected movies', async ({ page }, info) => {
  test.skip(info.project.name !== 'desktop-dark', 'behaviour, one project is enough');
  const api = await mockApi(page, [library, base]);
  await page.goto('/movies?view=table');
  await page.getByRole('button', { name: 'Select', exact: true }).click();
  const boxes = page.getByRole('table', { name: 'Movies' }).getByRole('checkbox', { name: 'Select row' });
  for (const i of [0, 1, 2]) await boxes.nth(i).check();
  await page.getByRole('button', { name: 'Set layout override' }).click();
  const dialog = page.getByRole('dialog', { name: 'Set layout override' });
  await dialog.getByRole('combobox', { name: 'Layout' }).click();
  await page.getByRole('option', { name: 'Columns', exact: true }).click();
  await dialog.getByRole('button', { name: 'Save' }).click();
  await expect(page.getByText('3 titles updated')).toBeVisible();
  const put = libraryState(api).sent.find((r) => r.path === '/api/v1/movies/editor');
  expect(put?.body).toEqual({ ids: [8, 9, 5], layoutOverride: 'column' });

  await page.getByRole('region', { name: 'Bulk actions' }).getByRole('button', { name: 'Generate' }).click();
  const generate = page.getByRole('dialog', { name: 'Generate: 3 movies' });
  await expect(generate.getByText('Estimate unavailable.')).toBeVisible();
  await generate.getByRole('button', { name: 'Generate' }).click();
  await expect(page.getByText('1 job queued')).toBeVisible();
  const post = libraryState(api).sent.find((r) => r.path === '/api/v1/library/generate');
  expect(post?.body).toMatchObject({ movieIds: [8, 9, 5], onlyMissing: true, regenerate: false, priority: 0, language: null, layout: null });
});

test('top search opens the title, and Esc leaves select mode', async ({ page }, info) => {
  test.skip(info.project.name !== 'desktop-dark', 'behaviour, one project is enough');
  await mockApi(page, [title, library, base]);
  await page.goto('/series');
  await page.keyboard.press('/');
  await page.getByRole('textbox', { name: 'Search the library' }).fill('mireille');
  await page.getByRole('option', { name: /Le Voyage de Mireille/ }).click();
  await expect(page).toHaveURL('/movies/1');
  await expect(page.getByRole('heading', { level: 1, name: 'Le Voyage de Mireille' })).toBeVisible();
  await page.goto('/movies');
  await expect(page.getByTestId('poster-grid')).toBeVisible();
  await page.keyboard.press('Shift+S');
  await expect(page.getByRole('button', { name: 'Done selecting' })).toBeVisible();
  await page.keyboard.press('Escape');
  await expect(page.getByRole('button', { name: 'Select', exact: true })).toBeVisible();
});

test('keyboard: Tab reaches Sync library, Enter runs it, and a card opens with Enter', async ({ page }, info) => {
  test.skip(info.project.name !== 'desktop-dark', 'behaviour, one project is enough');
  const api = await mockApi(page, [title, library, base]);
  await page.goto('/movies');
  await expect(page.getByTestId('poster-grid')).toBeVisible();
  const sync = page.getByRole('button', { name: 'Sync library', exact: true });
  for (let i = 0; i < 40 && !(await sync.evaluate((el) => el === document.activeElement)); i++) await page.keyboard.press('Tab');
  await expect(sync).toBeFocused();
  await page.keyboard.press('Enter');
  await expect.poll(() => libraryState(api).sent.map((r) => r.path)).toContain('/api/v1/library/sync');
  const card = page.getByRole('link', { name: /Le Voyage de Mireille/ }).first();
  await card.focus();
  await page.keyboard.press('Enter');
  await expect(page).toHaveURL('/movies/1');
});

// Capture only, in every project: the bulk override modal (behaviour is asserted above).
test('overlay: the bulk language override modal', async ({ page }) => {
  const api = await mockApi(page, [library, base]);
  await mockCovers(page, api);
  await page.goto('/movies');
  await page.getByRole('button', { name: 'Select', exact: true }).click();
  await page.getByRole('region', { name: 'Bulk actions' }).getByRole('button', { name: 'Select page' }).click();
  await page.getByRole('button', { name: 'Set language override' }).click();
  await expect(page.getByRole('dialog', { name: 'Set language override' })).toBeVisible();
  await capture(page, 'library-movies', 'overlay-bulk-override');
});
