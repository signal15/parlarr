import { request } from '@playwright/test';
import { PASSWORD, USERNAME, expect, test } from '../support/fixtures';

test('auth: log out, a wrong password is refused, the right one logs in again', async ({ page }) => {
  await page.goto('/movies');
  await page.getByRole('button', { name: 'Account' }).click();
  await page.getByRole('menuitem', { name: 'Log out' }).click();
  await expect(page).toHaveURL(/\/login/);

  await page.getByLabel('Username').fill(USERNAME);
  await page.getByRole('textbox', { name: 'Password', exact: true }).fill('not-the-password');
  await page.getByRole('button', { name: 'Log in' }).click();
  await expect(page.getByRole('alert')).toHaveText('Incorrect username or password');

  await page.getByLabel('Username').fill(USERNAME);
  await page.getByRole('textbox', { name: 'Password', exact: true }).fill(PASSWORD);
  await page.getByRole('button', { name: 'Log in' }).click();
  await expect(page).toHaveURL(/\/movies$/);
});

test('auth: the API refuses requests without the key', async ({ baseURL, api }) => {
  const anonymous = await request.newContext({ baseURL });
  for (const path of ['/api/v1/system/status', '/api/v1/movies', '/api/v1/settings/translation']) {
    const response = await anonymous.get(path);
    expect(response.status(), path).toBe(401);
  }
  expect((await anonymous.get('/api/v1/system/status', { headers: { 'X-Api-Key': 'wrong' } })).status()).toBe(401);
  await anonymous.dispose();
  expect((await api.get('system/status')).status()).toBe(200);
});

test('auth: stored secrets show as set, never their value', async ({ page, api, demo }) => {
  const translation = await (await api.get('settings/translation')).json();
  expect(translation.anthropic.apiKeySet).toBe(true);
  expect(JSON.stringify(translation)).not.toContain(demo.mocks.anthropic.apiKey!);

  await page.goto('/settings/translation');
  const key = page.getByRole('textbox', { name: /API key/ }).first();
  await expect(key).toHaveValue('');
  await expect(key).toHaveAttribute('placeholder', 'Saved — leave empty to keep');
  expect(await page.content()).not.toContain(demo.mocks.anthropic.apiKey!);

  await page.goto('/settings/connect');
  await expect(page.getByText('Sonarr').first()).toBeVisible();
  expect(await page.content()).not.toContain(demo.mocks.sonarr.apiKey!);
});
