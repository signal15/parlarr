import type { Page } from '@playwright/test';
import { expect, test, waitForJob } from '../support/fixtures';

const card = (page: Page, title: string) => page.getByTestId('poster-grid').locator(':scope > div').filter({ hasText: title });

test('library: a sync imports the invented titles with posters and flags', async ({ page, api }) => {
  await page.goto('/movies');
  const started = Date.now();
  await page.getByRole('button', { name: 'Sync library', exact: true }).click();
  await waitForJob(api, (job) => job.type === 'library_sync' && Date.parse(job.createdAt) >= started - 2_000);

  for (const title of ['Le Dernier Croissant', 'El Faro de Papel', 'Der Kleine Uhrmacher', 'Belaya Lodka', 'The Quiet Lighthouse']) {
    const poster = card(page, title).getByRole('img', { name: title });
    await expect(poster).toBeVisible();
    // The generated 500x750 artwork, through Parlarr's cover proxy.
    await expect.poll(() => poster.evaluate((img: HTMLImageElement) => img.naturalWidth)).toBe(500);
  }
  // Non-native titles carry source badges and the Foreign flag; the English one is never flagged.
  await expect(card(page, 'Le Dernier Croissant').getByTestId('title-badges')).toContainText('Full text track');
  await expect(card(page, 'Le Dernier Croissant').getByTestId('title-badges')).toContainText('Foreign');
  await expect(card(page, 'El Faro de Papel').getByTestId('title-badges')).toContainText('Needs Whisper');
  await expect(card(page, 'The Quiet Lighthouse').getByTestId('title-badges')).not.toContainText('Foreign');

  await page.goto('/series');
  await expect(card(page, 'Les Escargots de Minuit').getByTestId('title-badges')).toContainText('Learning');
  await expect(card(page, 'Tokyo Bento Club').getByTestId('title-badges')).toContainText('Image only');

  // Series detail lists the season and its episodes.
  await card(page, 'Les Escargots de Minuit').getByRole('link').first().click();
  await expect(page).toHaveURL(/\/series\/1$/);
  await expect(page.getByRole('heading', { level: 1, name: 'Les Escargots de Minuit' })).toBeVisible();
  await expect(page.getByRole('cell', { name: 'La Pluie', exact: true })).toBeVisible();
  await expect(page.getByRole('cell', { name: 'Le Phare', exact: true })).toBeVisible();
});

test('library: Recommendations → Add manually finds a title by name', async ({ page }) => {
  await page.goto('/recommendations/add');
  await page.getByRole('searchbox', { name: 'Search the library' }).fill('uhrmacher');
  await page.getByRole('link', { name: /Der Kleine Uhrmacher/ }).first().click();
  await expect(page).toHaveURL(/\/movies\/\d+$/);
  await expect(page.getByRole('heading', { level: 1, name: 'Der Kleine Uhrmacher' })).toBeVisible();
});

test('library: search, filters and the three views', async ({ page }) => {
  await page.goto('/movies');
  await page.getByRole('textbox', { name: 'Search movies' }).fill('faro');
  await expect(page).toHaveURL(/search=faro/);
  await expect(page.getByTestId('poster-grid').locator(':scope > div')).toHaveCount(1);
  await expect(card(page, 'El Faro de Papel')).toBeVisible();
  await page.getByRole('textbox', { name: 'Search movies' }).fill('');

  await page.getByRole('button', { name: 'Filter', exact: true }).click();
  await page.getByRole('button', { name: 'Learning language' }).click();
  await expect(page.getByTestId('poster-grid').locator(':scope > div')).toHaveCount(2);
  await expect(card(page, 'The Quiet Lighthouse')).toHaveCount(0);
  await page.getByRole('button', { name: 'Clear filters' }).first().click();
  await expect(page.getByTestId('poster-grid').locator(':scope > div')).toHaveCount(5);

  await page.locator('label').filter({ hasText: 'Table' }).click();
  await expect(page).toHaveURL(/view=table/);
  const table = page.getByRole('table', { name: 'Movies' });
  await expect(table.locator('tbody tr')).toHaveCount(5);
  await expect(table).toContainText('Belaya Lodka');

  await page.locator('label').filter({ hasText: 'Overview' }).click();
  await expect(page).toHaveURL(/view=overview/);
  await expect(page.getByTestId('overview-list')).toContainText('An invented film (Le Dernier Croissant).');

  await page.reload();
  await expect(page.getByTestId('overview-list')).toBeVisible();
  await page.locator('label').filter({ hasText: 'Posters' }).click();
  await expect(page.getByTestId('poster-grid')).toBeVisible();
});
