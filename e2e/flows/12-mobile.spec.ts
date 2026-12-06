import { expect, expectNoHorizontalScroll, test } from '../support/fixtures';

test('mobile: the navigation drawer, the Queue and a title page fit 390 px with their actions in reach', async ({ page }) => {
  await page.goto('/movies');
  await expect(page.getByRole('heading', { level: 1, name: 'Movies' })).toBeVisible();
  await expectNoHorizontalScroll(page);

  // The sidebar is a drawer: open it, pick Activity (it opens the Queue), and it closes.
  await page.getByRole('button', { name: 'Open navigation' }).click();
  const nav = page.getByRole('navigation', { name: 'Main' });
  await nav.getByRole('button', { name: 'Activity' }).click();
  await expect(page).toHaveURL(/\/activity\/queue/);
  await expect(nav).not.toBeInViewport();
  await expect(page.getByRole('heading', { level: 1, name: 'Queue' })).toBeVisible();
  await expectNoHorizontalScroll(page);

  // Title detail: the generate action is visible and opens its dialog.
  await page.goto('/movies/1');
  await expect(page.getByRole('heading', { level: 1, name: 'Le Dernier Croissant' })).toBeVisible();
  await expectNoHorizontalScroll(page);
  const action = page.getByRole('button', { name: /^(Generate|Regenerate)$/ }).first();
  await expect(action).toBeInViewport();
  await action.click();
  await expect(page.getByRole('dialog')).toBeVisible();
  await expectNoHorizontalScroll(page);
  await page.keyboard.press('Escape');

  await page.goto('/recommendations');
  await expect(page.getByRole('heading', { level: 1 })).toBeVisible();
  await expectNoHorizontalScroll(page);
});
