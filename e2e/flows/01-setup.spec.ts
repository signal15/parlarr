import { execFileSync } from 'node:child_process';
import type { Page } from '@playwright/test';
import { AUTH_FILE, REPO_ROOT } from '../support/demo';
import { PASSWORD, USERNAME, configDir, expect, test } from '../support/fixtures';
import { SCREENSHOTS, capture } from '../support/screenshots';

const next = (page: Page) => page.getByRole('button', { name: 'Save and continue' }).click();

/**
 * In screenshot runs (scripts/screenshots.ts), the filled-in step as docs/screenshots/setup-<step>.png.
 * Full page, because the taller steps (library, transcription, translation) exceed the viewport.
 */
const shot = async (page: Page, step: string) => {
  if (SCREENSHOTS) await capture(page, `setup-${step}`, undefined, { fullPage: true });
};

async function addArr(page: Page, kind: 'Sonarr' | 'Radarr', url: string, apiKey: string) {
  await page.getByRole('button', { name: `Add ${kind}` }).click();
  const form = page.getByTestId('setup-new-connection');
  await form.getByRole('textbox', { name: 'URL', exact: true }).fill(url);
  await form.getByLabel(/API key/).fill(apiKey);
  await form.getByRole('button', { name: 'Test' }).click();
  await expect(form.getByTestId('test-result')).toContainText(kind);
  await form.getByRole('button', { name: 'Save' }).click();
  await expect(page.getByTestId('setup-connection').filter({ hasText: kind })).toBeVisible();
}

test('setup: a fresh demo goes through the wizard, shows the API key and logs in afterwards', async ({ page, demo, browser, baseURL }) => {
  // Before the wizard is finished every page leads to setup.
  for (const path of ['/', '/movies', '/settings/general', '/activity/queue']) {
    await page.goto(path);
    await expect(page).toHaveURL(/\/setup\/account$/);
  }

  await page.getByLabel('Username').fill(USERNAME);
  await page.getByRole('textbox', { name: 'Password', exact: true }).fill(PASSWORD);
  await page.getByLabel('Confirm password').fill(PASSWORD);
  await shot(page, 'account');
  await page.getByRole('button', { name: 'Create account' }).click();

  // Languages: native English (default), learning French and Spanish.
  await expect(page).toHaveURL(/\/setup\/languages$/);
  for (const name of ['French', 'Spanish']) {
    await page.getByPlaceholder('Add a language…').click();
    await page.getByRole('option', { name: new RegExp(`^${name}`) }).click();
  }
  await shot(page, 'languages');
  await next(page);

  // Library: Sonarr and Radarr from demo.json, each tested before saving.
  await expect(page).toHaveURL(/\/setup\/library$/);
  await addArr(page, 'Sonarr', demo.mocks.sonarr.url, demo.mocks.sonarr.apiKey!);
  await addArr(page, 'Radarr', demo.mocks.radarr.url, demo.mocks.radarr.apiKey!);
  // Both apps report <media>/tv and <media>/movies; the demo's media root covers all four.
  await expect(page.getByTestId('setup-root-folder').filter({ hasText: 'Library root' })).toHaveCount(4);
  await shot(page, 'library');
  await next(page);

  // Transcription: the whisper mock on the loopback address, so no "audio leaves the LAN" notice.
  await expect(page).toHaveURL(/\/setup\/transcription$/);
  await page.getByRole('textbox', { name: 'Server URL' }).fill(demo.mocks.whisper.url);
  await page.getByRole('button', { name: 'Test' }).click();
  await expect(page.getByTestId('test-result')).toContainText('Test passed');
  await expect(page.getByTestId('test-result')).toContainText(/Audio leaves the local network\s*No/);
  await expect(page.getByTestId('privacy-notice')).toHaveCount(0);
  await shot(page, 'transcription');
  await next(page);

  // Translation: Anthropic, its base URL (an advanced field, issue #100) pointing at the mock.
  await expect(page).toHaveURL(/\/setup\/translation$/);
  const baseUrl = page.getByRole('textbox', { name: 'API URL' });
  await expect(baseUrl).toHaveCount(0);
  await page.getByRole('switch', { name: 'Show advanced' }).check();
  await baseUrl.fill(demo.mocks.anthropic.url);
  // A wrong key fails the Test, so Save and continue asks first: Cancel stays on the step,
  // Continue anyway saves the settings as they are and moves on.
  await page.getByLabel(/API key/).fill('not-the-demo-key');
  await page.getByRole('button', { name: 'Test' }).click();
  await expect(page.getByTestId('test-result')).toContainText('authentication_error');
  const confirm = page.getByRole('dialog', { name: 'Continue without a working connection?' });
  await next(page);
  await confirm.getByRole('button', { name: 'Cancel' }).click();
  await expect(confirm).toHaveCount(0);
  await expect(page).toHaveURL(/\/setup\/translation$/);
  await next(page);
  await confirm.getByRole('button', { name: 'Continue anyway' }).click();
  await expect(page).toHaveURL(/\/setup\/finish$/);
  // Back to fix the key: the saved non-default URL keeps the advanced field open, and after a
  // passing Test Save and continue goes straight on.
  await page.getByRole('button', { name: 'Back' }).click();
  await expect(page).toHaveURL(/\/setup\/translation$/);
  await expect(baseUrl).toHaveValue(demo.mocks.anthropic.url);
  await page.getByLabel(/API key/).fill(demo.mocks.anthropic.apiKey!);
  await page.getByRole('button', { name: 'Test' }).click();
  await expect(page.getByTestId('test-result')).toContainText('claude-sonnet-5-5 is available');
  await shot(page, 'translation');
  await next(page);
  await expect(confirm).toHaveCount(0);

  // Finish: the key shown is the one `parlarr apikey` prints; sync starts with Finish.
  await expect(page).toHaveURL(/\/setup\/finish$/);
  const key = ((await (await page.request.get('/initialize.json')).json()) as { apiKey: string }).apiKey;
  const cli = execFileSync('uv', ['run', '--locked', 'parlarr', 'apikey'], {
    cwd: REPO_ROOT,
    env: { ...process.env, PARLARR_CONFIG_DIR: configDir() },
  })
    .toString()
    .trim();
  await shot(page, 'finish'); // the API key still masked
  await page.getByRole('button', { name: 'Show' }).first().click();
  await expect(page.getByLabel('API key')).toHaveValue(cli);
  expect(cli).toBe(key);
  await expect(page.getByLabel('Start a library sync now')).toBeChecked();
  await page.getByRole('button', { name: 'Finish setup' }).click();
  await expect(page).toHaveURL(/\/movies$/);

  // Login works afterwards, in a browser without the wizard's cookie.
  const fresh = await browser.newContext({ baseURL });
  const login = await fresh.newPage();
  await login.goto('/movies');
  await expect(login).toHaveURL(/\/login/);
  await login.getByLabel('Username').fill(USERNAME);
  await login.getByRole('textbox', { name: 'Password', exact: true }).fill(PASSWORD);
  await login.getByRole('button', { name: 'Log in' }).click();
  await expect(login).toHaveURL(/\/movies$/);
  await fresh.storageState({ path: AUTH_FILE });
  await fresh.close();
});
