import { capture, expect, mockApi, test } from '../mocks/api';
import { base, shellState } from '../mocks/base';

test('login: native form, username focused, same-origin returnUrl kept', async ({ page }) => {
  await mockApi(page, [base]);
  await page.goto('/login?returnUrl=%2Factivity%2Fqueue');
  await expect(page.locator('[data-page-id="login"]')).toBeVisible();
  await expect(page.getByRole('heading', { level: 1, name: 'Parlarr' })).toBeVisible();
  await expect(page.getByLabel('Username')).toBeFocused();
  const form = page.locator('form');
  await expect(form).toHaveAttribute('method', 'post');
  await expect(form).toHaveAttribute('action', '/login');
  await expect(page.locator('input[name="returnUrl"]')).toHaveValue('/activity/queue');
  await expect(page).toHaveTitle('Log in · Parlarr');
  await capture(page, 'login', 'default');
});

test('login: error=1 shows the alert and moves focus to it', async ({ page }) => {
  await mockApi(page, [base]);
  await page.goto('/login?error=1');
  const alert = page.getByRole('alert');
  await expect(alert).toHaveText('Incorrect username or password');
  await expect(alert).toBeFocused();
  await capture(page, 'login', 'error');
});

test('login: rate limited message', async ({ page }) => {
  await mockApi(page, [base]);
  await page.goto('/login?error=rate_limited');
  await expect(page.getByRole('alert')).toHaveText('Too many attempts. Try again in 5 minutes.');
});

test('login: off-site returnUrl is dropped', async ({ page }) => {
  await mockApi(page, [base]);
  await page.goto('/login?returnUrl=%2F%2Fevil.example%2F');
  await expect(page.locator('[data-page-id="login"]')).toBeVisible();
  await expect(page.locator('input[name="returnUrl"]')).toHaveCount(0);
});

test('login: before setup it sends the user to the account step', async ({ page }) => {
  const api = await mockApi(page, [base]);
  shellState(api).setupRequired = true;
  shellState(api).wizardCompleted = false;
  await page.goto('/login');
  await expect(page).toHaveURL('/setup/account');
});
