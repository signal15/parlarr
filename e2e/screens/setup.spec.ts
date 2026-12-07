import type { Page } from '@playwright/test';
import { capture, errorReply, expect, mockApi, test, type HandlerSet } from '../mocks/api';
import { base, shellState } from '../mocks/base';
import { connectionsState, MOCK_ROOTS_WARNING } from '../mocks/fixtures/connections';
import { settingsState } from '../mocks/fixtures/settings';
import { FAILED_TESTS, setupState } from '../mocks/fixtures/setup';
import { connections } from '../mocks/handlers/connections';
import { settings } from '../mocks/handlers/settings';
import { setup } from '../mocks/handlers/setup';

/** First-run wizard (03-ui.md §5.2, PR-24): every step, its states, resume and the guards. */

type Sets = Parameters<typeof mockApi>[1];
const fresh = (page: Page, extra: Sets = []) => mockApi(page, [...extra, setup, settings, connections, base]);
/** Credentials exist; the wizard starts at `languages`. */
const afterAccount = (page: Page, extra: Sets = []) => mockApi(page, [...extra, [setup, 'empty'], settings, connections, base]);

const next = (page: Page) => page.getByRole('button', { name: 'Save and continue' }).click();
const heading = (page: Page, name: string) => expect(page.getByRole('heading', { level: 2, name })).toBeVisible();

async function createAccount(page: Page) {
  await page.getByLabel('Username').fill('demo');
  await page.getByRole('textbox', { name: 'Password', exact: true }).fill('correct horse');
  await page.getByLabel('Confirm password').fill('correct horse');
  await page.getByRole('button', { name: 'Create account' }).click();
}

async function addLearningLanguage(page: Page, name: string) {
  await page.getByPlaceholder('Add a language…').click();
  await page.getByRole('option', { name: new RegExp(`^${name}`) }).click();
}

async function addSonarr(page: Page) {
  await page.getByRole('button', { name: 'Add Sonarr' }).click();
  const form = page.getByTestId('setup-new-connection');
  await form.getByRole('textbox', { name: 'URL', exact: true }).fill('http://sonarr.lan:8989');
  await form.getByLabel(/API key/).fill('a1b2c3d4e5f60718293a4b5c6d7e8f90');
  return form;
}

/** API requests the page made, as `METHOD /path`, without the boot and widget lookups. */
function calls(api: { requests: { method: () => string; url: () => string }[] }) {
  return api.requests
    .map((r) => `${r.method()} ${new URL(r.url()).pathname.replace('/api/v1', '')}`)
    .filter((call) => !call.startsWith('GET ') && call !== 'POST /settings/translation/models'); // a read
}

test('setup: a fresh instance goes through every step and calls the endpoints in order', async ({ page }) => {
  const api = await fresh(page);
  await page.goto('/setup');
  await expect(page).toHaveURL('/setup/account');
  await expect(page.getByLabel('Username')).toBeFocused();
  await capture(page, 'setup-account', 'default');
  await createAccount(page);

  // languages
  await expect(page).toHaveURL('/setup/languages');
  await heading(page, 'Your languages');
  await expect(page.getByRole('heading', { level: 2, name: 'Your languages' })).toBeFocused();
  await capture(page, 'setup-languages', 'empty');
  await addLearningLanguage(page, 'French');
  await addLearningLanguage(page, 'Japanese');
  await capture(page, 'setup-languages', 'default');
  await next(page);

  // library
  await expect(page).toHaveURL('/setup/library');
  await heading(page, 'Connect your library');
  await capture(page, 'setup-library', 'empty');
  const form = await addSonarr(page);
  await form.getByRole('button', { name: 'Test' }).click();
  await expect(form.getByTestId('test-result')).toContainText('Sonarr 4.0.15 answered');
  await capture(page, 'setup-library', 'add-connection');
  await form.getByRole('button', { name: 'Save' }).click();
  await expect(page.getByTestId('setup-connection')).toContainText('Sonarr');
  await expect(page.getByTestId('setup-root-folder')).toHaveCount(5);
  // A mapped folder Parlarr cannot read names both paths; a read-only one says so.
  await expect(page.getByText(/Sonarr uses \/anime, and a path mapping turns it into \/media\/anime/)).toBeVisible();
  await expect(page.getByText('Parlarr cannot write here')).toBeVisible();
  await page.getByRole('button', { name: 'Use as library root' }).first().click();
  await expect(page.getByTestId('setup-root-folder').first()).toContainText('Library root');
  await expect(page.locator('input[value="/media/tv"]')).toBeVisible();
  await capture(page, 'setup-library', 'default');
  await capture(page, 'setup-library', 'default', { fullPage: true, axe: false });
  await next(page);

  // transcription: a server outside the LAN shows the privacy notice
  await expect(page).toHaveURL('/setup/transcription');
  await heading(page, 'Speech recognition');
  await page.getByRole('textbox', { name: 'Server URL' }).fill('https://api.example-whisper.com');
  await expect(page.getByTestId('privacy-notice')).toContainText('api.example-whisper.com');
  await page.getByRole('button', { name: 'Test' }).click();
  await expect(page.getByTestId('test-result')).toContainText('Connected to api.example-whisper.com');
  await capture(page, 'setup-transcription', 'default');
  await capture(page, 'setup-transcription', 'default', { fullPage: true, axe: false });
  await next(page);

  // translation
  await expect(page).toHaveURL('/setup/translation');
  await heading(page, 'Translation model');
  await page.getByLabel(/API key/).fill('sk-ant-invented-0000');
  await page.getByRole('button', { name: 'Test' }).click();
  await expect(page.getByTestId('test-result')).toContainText('answered in 0.8 s');
  await capture(page, 'setup-translation', 'default');
  await capture(page, 'setup-translation', 'default', { fullPage: true, axe: false });
  await next(page);

  // finish
  await expect(page).toHaveURL('/setup/finish');
  await heading(page, 'Ready to go');
  const summary = page.getByTestId('setup-summary');
  await expect(summary).toContainText('English → French, Japanese');
  await expect(summary).toContainText('Sonarr · 1 library root');
  await expect(summary).toContainText('Remote server · api.example-whisper.com · whisper-1');
  await expect(page.getByLabel('API key')).toHaveValue('•'.repeat(32));
  await page.getByRole('button', { name: 'Show' }).first().click();
  await expect(page.getByLabel('API key')).toHaveValue('0123456789abcdef0123456789abcdef');
  await page.getByRole('button', { name: 'Hide' }).first().click();
  await expect(page.getByLabel('Start a library sync now')).toBeChecked();
  await capture(page, 'setup-finish', 'default');
  await page.getByRole('button', { name: 'Finish setup' }).click();
  await expect(page).toHaveURL('/movies');

  expect(calls(api)).toEqual([
    'POST /setup/credentials',
    'PUT /settings/languages',
    'POST /connections/test',
    'POST /connections',
    'PUT /settings/media_management',
    'POST /settings/media_management/test', // the library roots check behind the save warning
    'POST /settings/transcription/test',
    'PUT /settings/transcription',
    'POST /settings/translation/test',
    'PUT /settings/translation',
    'PUT /settings/budgets',
    'POST /setup/complete',
    'POST /library/sync',
  ]);
  const puts = settingsState(api).puts;
  expect(puts.find((p) => p.section === 'languages')?.body.learningLanguages).toEqual([
    { code: 'fr', transliteration: true, scheme: null },
    { code: 'ja', transliteration: true, scheme: null },
  ]);
  expect(puts.find((p) => p.section === 'media_management')?.body.libraryRoots).toEqual(['/media/tv']);
  const translation = puts.find((p) => p.section === 'translation')?.body as { anthropic: { apiKey: string } };
  expect(translation.anthropic.apiKey).toBe('sk-ant-invented-0000');
  expect(connectionsState(api).writes.find((w) => w.path === '/connections')?.body).toMatchObject({ kind: 'sonarr', name: 'Sonarr', config: { baseUrl: 'http://sonarr.lan:8989' } });
  expect(setupState(api).syncs).toHaveLength(1);
  expect(shellState(api).wizardCompleted).toBe(true);
  expect(await page.evaluate(() => localStorage.getItem('parlarr.setup.progress'))).toBeNull();
});

test('setup: reloading mid-wizard returns to the same step with the saved values', async ({ page }) => {
  await afterAccount(page);
  await page.goto('/setup');
  await expect(page).toHaveURL('/setup/languages');
  await addLearningLanguage(page, 'Spanish');
  await next(page);
  await expect(page).toHaveURL('/setup/library');
  await page.reload();
  await expect(page).toHaveURL('/setup/library');
  await heading(page, 'Connect your library');
  // A later step cannot be opened before this one is done or skipped.
  await page.goto('/setup/finish');
  await expect(page).toHaveURL('/setup/library');
  // Earlier steps stay reachable from the stepper (by keyboard too) and show what was saved.
  await page.getByRole('button', { name: 'Languages' }).focus();
  await page.keyboard.press('Enter');
  await expect(page).toHaveURL('/setup/languages');
  await expect(page.getByRole('button', { name: 'Remove Spanish' })).toBeVisible();
});

test('setup: the account step works from the keyboard alone', async ({ page }) => {
  await fresh(page);
  await page.goto('/setup/account');
  await expect(page.getByLabel('Username')).toBeFocused();
  await page.keyboard.type('demo');
  await page.keyboard.press('Tab');
  await page.keyboard.type('correct horse');
  // Tab past the show-password toggle to the confirmation field.
  await page.getByLabel('Confirm password').focus();
  await page.keyboard.type('correct horse');
  await page.keyboard.press('Enter');
  await expect(page).toHaveURL('/setup/languages');
  await expect(page.getByRole('heading', { level: 2, name: 'Your languages' })).toBeFocused();
  // The heading takes focus as soon as the step opens, while its settings may still be loading
  // (#107). Until they arrive nothing after the heading is focusable (Next is disabled), so Tab
  // would leave the page: wait for the loaded step, then Tab must reach its first field. The
  // native-language select fetches GET /languages only once the form renders and stays disabled
  // (so Tab skips it) until that answers, so wait for the field itself too.
  await expect(page.getByRole('button', { name: 'Save and continue' })).toBeEnabled();
  await expect(page.getByLabel('Native language')).toBeEnabled();
  await page.keyboard.press('Tab');
  await expect(page.getByLabel('Native language')).toBeFocused();
});

test('setup: skipped steps say where to finish them; no sync without a server', async ({ page }) => {
  const api = await afterAccount(page);
  await page.goto('/setup/languages');
  await addLearningLanguage(page, 'German');
  await next(page);
  for (const name of ['Connect your library', 'Speech recognition', 'Translation model']) {
    await heading(page, name);
    await page.getByRole('button', { name: 'Skip for now' }).click();
  }
  await expect(page).toHaveURL('/setup/finish');
  const summary = page.getByTestId('setup-summary');
  await expect(summary).toContainText('Skipped. You can finish this later in Settings → Connect');
  await expect(summary).toContainText('Skipped. You can finish this later in Settings → Transcription');
  await expect(page.getByLabel('Start a library sync now')).toBeDisabled();
  await expect(page.getByLabel('Start a library sync now')).not.toBeChecked();
  await capture(page, 'setup-finish', 'skipped');
  await page.getByRole('button', { name: 'Finish setup' }).click();
  await expect(page).toHaveURL('/movies');
  expect(calls(api)).toEqual(['PUT /settings/languages', 'POST /setup/complete']);
});

test('setup: anonymous usage data is on by default, explained, and can be turned off from the keyboard', async ({ page }) => {
  const api = await afterAccount(page);
  await page.goto('/setup/languages');
  await addLearningLanguage(page, 'German');
  await next(page);
  for (let i = 0; i < 3; i++) await page.getByRole('button', { name: 'Skip for now' }).click();
  await expect(page).toHaveURL('/setup/finish');
  const toggle = page.getByRole('switch', { name: 'Send anonymous usage data' });
  await expect(toggle).toBeChecked();
  await expect(page.getByText('A daily anonymous ping shows the developer how many people use Parlarr and which versions to support.')).toBeVisible();
  const disclosure = page.getByRole('button', { name: 'What is sent' });
  await disclosure.focus();
  await page.keyboard.press('Enter');
  await expect(disclosure).toHaveAttribute('aria-expanded', 'true');
  await expect(page.getByText('A random installation ID, created once.')).toBeVisible();
  await expect(page.getByText('Whether Parlarr runs in the official Docker image')).toBeVisible();
  await expect(page.getByText(/^Once a day to usage\.parlarr\.app\./)).toBeVisible();
  await toggle.focus();
  await page.keyboard.press('Space');
  await expect(toggle).not.toBeChecked();
  await capture(page, 'setup-finish', 'usage-off');
  // The open list, the reason and the footer under the block, also at 390 px.
  await capture(page, 'setup-finish', 'usage-off', { fullPage: true, axe: false });
  await page.getByRole('button', { name: 'Finish setup' }).click();
  await expect(page).toHaveURL('/movies');
  expect(calls(api)).toEqual(['PUT /settings/languages', 'PUT /settings/general', 'POST /setup/complete']);
  expect(settingsState(api).puts.find((p) => p.section === 'general')?.body.anonymousUsage).toBe(false);
});

test('setup: validation keeps each step until it is complete', async ({ page }) => {
  const api = await afterAccount(page);
  await page.goto('/setup/languages');
  await next(page);
  await expect(page.getByText('Add at least one language you are learning.')).toBeVisible();
  await capture(page, 'setup-languages', 'validation-error');
  await addLearningLanguage(page, 'French');
  await next(page);
  await expect(page).toHaveURL('/setup/library');
  await next(page);
  await expect(page.getByText('Add at least one library root, or skip this step for now.')).toBeVisible();
  await page.getByRole('button', { name: 'Add Sonarr' }).click();
  await page.getByTestId('setup-new-connection').getByRole('button', { name: 'Save' }).click();
  await expect(page.getByTestId('setup-new-connection').getByText('Required').first()).toBeVisible();
  await capture(page, 'setup-library', 'validation-error');
  expect(calls(api)).toEqual(['PUT /settings/languages']);
});

test('setup: failed Tests show the reason for Sonarr, transcription and translation', async ({ page }) => {
  const api = await afterAccount(page);
  connectionsState(api).testResult = FAILED_TESTS.connection;
  settingsState(api).testResult.transcription = FAILED_TESTS.transcription;
  settingsState(api).testResult.translation = FAILED_TESTS.translation;
  await page.goto('/setup/languages');
  await addLearningLanguage(page, 'French');
  await next(page);

  const form = await addSonarr(page);
  await form.getByRole('button', { name: 'Test' }).click();
  await expect(form.getByTestId('test-result')).toContainText('401 Unauthorized');
  await expect(form.getByRole('alert')).toContainText('Test failed');
  await capture(page, 'setup-library', 'test-failed');
  await form.getByRole('button', { name: 'Cancel' }).click();
  await page.getByRole('button', { name: 'Skip for now' }).click();

  await page.getByRole('textbox', { name: 'Server URL' }).fill('http://whisper.lan:8080');
  await page.getByRole('button', { name: 'Test' }).click();
  await expect(page.getByTestId('test-result')).toContainText('connection refused');
  await expect(page.getByTestId('privacy-notice')).toHaveCount(0);
  await capture(page, 'setup-transcription', 'test-failed');
  await page.getByRole('button', { name: 'Skip for now' }).click();

  await page.locator('label', { hasText: /^OpenAI-compatible$/ }).click();
  await expect(page.getByRole('textbox', { name: 'API URL' })).toBeVisible();
  await page.locator('label', { hasText: /^Anthropic$/ }).click();
  await page.getByRole('button', { name: 'Test' }).click();
  await expect(page.getByTestId('test-result')).toContainText('authentication_error');
  await capture(page, 'setup-translation', 'test-failed');

  // Issue #100: Save and continue after a failed Test asks first; Cancel stays on the step.
  await next(page);
  const dialog = page.getByRole('dialog', { name: 'Continue without a working connection?' });
  await expect(dialog).toContainText('The test failed. Continue anyway?');
  await capture(page, 'setup-translation', 'confirm-continue');
  await dialog.getByRole('button', { name: 'Cancel' }).click();
  await expect(dialog).toHaveCount(0);
  await expect(page).toHaveURL('/setup/translation');
  await next(page);
  await page.getByRole('dialog').getByRole('button', { name: 'Continue anyway' }).click();
  await expect(page).toHaveURL('/setup/finish');
});

test('setup: the Anthropic API URL is an optional advanced field and the Test uses it', async ({ page }) => {
  const api = await afterAccount(page);
  await page.goto('/setup/languages');
  await addLearningLanguage(page, 'French');
  await next(page);
  await page.getByRole('button', { name: 'Skip for now' }).click();
  await page.getByRole('button', { name: 'Skip for now' }).click();

  await heading(page, 'Translation model');
  await expect(page.getByRole('textbox', { name: 'API URL' })).toHaveCount(0);
  await page.getByRole('switch', { name: 'Show advanced' }).check();
  const url = page.getByRole('textbox', { name: 'API URL' });
  await expect(url).toHaveValue('https://api.anthropic.com');
  await url.fill('https://llm-gateway.lan/anthropic');
  await page.getByRole('button', { name: 'Test' }).click();
  await expect(page.getByTestId('test-result')).toContainText('answered in 0.8 s');
  expect(settingsState(api).tests.at(-1)).toMatchObject({ section: 'translation', body: { anthropic: { baseUrl: 'https://llm-gateway.lan/anthropic' } } });
  await capture(page, 'setup-translation', 'advanced');
  await capture(page, 'setup-translation', 'advanced', { fullPage: true, axe: false });
  await next(page);
  await expect(page).toHaveURL('/setup/finish');
});

test('setup: the model field says when the model list is unavailable', async ({ page }) => {
  const models: HandlerSet = () => [
    {
      method: 'POST',
      path: '/api/v1/settings/translation/models',
      reply: () => errorReply(400, 'provider_not_configured', 'the Anthropic provider has no API key'),
    },
  ];
  await afterAccount(page, [models]);
  await allSkipped(page);
  await page.goto('/setup/translation');
  await heading(page, 'Translation model');
  await expect(page.getByTestId('model-list-error')).toContainText('Model list unavailable (the Anthropic provider has no API key)');
  await capture(page, 'setup-translation', 'model-list-error');
});

test('setup: Enter in the connection form saves the connection, not the step', async ({ page }) => {
  const api = await afterAccount(page);
  await page.goto('/setup/languages');
  await addLearningLanguage(page, 'French');
  await page.keyboard.press('Enter');
  await expect(page).toHaveURL('/setup/library');
  const form = await addSonarr(page);
  await form.getByLabel(/API key/).press('Enter');
  await expect(page.getByTestId('setup-connection')).toBeVisible();
  await expect(page).toHaveURL('/setup/library');
  expect(calls(api)).toEqual(['PUT /settings/languages', 'POST /connections']);
});

test('setup: saving library roots Parlarr cannot use warns and still moves on', async ({ page }) => {
  const api = await afterAccount(page);
  settingsState(api).testResult.media_management = MOCK_ROOTS_WARNING;
  await page.goto('/setup/languages');
  await addLearningLanguage(page, 'French');
  await next(page);
  await expect(page).toHaveURL('/setup/library');
  const form = await addSonarr(page);
  await form.getByRole('button', { name: 'Save' }).click();
  await page.getByRole('button', { name: 'Use as library root' }).first().click();
  await next(page);
  await expect(page).toHaveURL('/setup/transcription');
  await expect(page.getByText('Parlarr cannot use every library root')).toBeVisible();
  await expect(page.getByText(MOCK_ROOTS_WARNING.message)).toBeVisible();
  await capture(page, 'setup-library', 'roots-warning');
});

test('setup: loading and error states of a step', async ({ page }) => {
  await afterAccount(page, [[settings, 'loading']]);
  await page.goto('/setup/languages');
  await expect(page.locator('[data-loading]')).toBeVisible();
  await capture(page, 'setup-languages', 'loading', { axe: false });
});

test('setup: a step whose settings fail to load shows the error with Retry', async ({ page }) => {
  await afterAccount(page, [[settings, 'error']]);
  await page.goto('/setup/languages');
  await expect(page.getByRole('button', { name: 'Retry' })).toBeVisible();
  await capture(page, 'setup-languages', 'error');
});

/** Every step after languages marked skipped, so each later step can be opened directly. */
const allSkipped = (page: Page) =>
  page.addInitScript(() =>
    localStorage.setItem('parlarr.setup.progress', JSON.stringify({ languages: 'done', library: 'skipped', transcription: 'skipped', translation: 'skipped' })),
  );

for (const [pageId, name] of [
  ['setup-library', 'Connect your library'],
  ['setup-transcription', 'Speech recognition'],
  ['setup-translation', 'Translation model'],
] as const) {
  test(`setup: ${pageId} shows the error with Retry when its settings fail to load`, async ({ page }) => {
    await afterAccount(page, [[settings, 'error']]);
    await allSkipped(page);
    await page.goto(`/${pageId.replace('-', '/')}`);
    await heading(page, name);
    await expect(page.getByRole('button', { name: 'Retry' })).toBeVisible();
    await expect(page.getByRole('button', { name: 'Save and continue' })).toBeDisabled();
    await capture(page, pageId, 'error');
  });
}

const connectionsFail: HandlerSet = () => [{ method: 'GET', path: '/api/v1/connections', reply: () => errorReply(500) }];

test('setup: the finish step shows the error with Retry instead of a partial summary', async ({ page }) => {
  await afterAccount(page, [connectionsFail]);
  await allSkipped(page);
  await page.goto('/setup/finish');
  await heading(page, 'Ready to go');
  await expect(page.getByRole('button', { name: 'Retry' })).toBeVisible();
  await expect(page.getByTestId('setup-summary')).toHaveCount(0);
  await expect(page.getByRole('button', { name: 'Finish setup' })).toBeDisabled();
  await expect(page.getByRole('button', { name: 'Back' })).toBeEnabled();
  await capture(page, 'setup-finish', 'error');
});

test('setup: the wizard cannot be bypassed while no account exists', async ({ page }) => {
  await fresh(page);
  await page.goto('/movies');
  await expect(page).toHaveURL('/setup/account');
  await page.goto('/setup/finish');
  await expect(page).toHaveURL('/setup/account');
  await page.goto('/setup/nonsense');
  await expect(page).toHaveURL('/setup/account');
});

test('setup: an account without a finished wizard resumes the wizard, not the app', async ({ page }) => {
  await afterAccount(page);
  await page.goto('/movies');
  await expect(page).toHaveURL('/setup/languages');
  await page.goto('/setup/account');
  await expect(page).toHaveURL('/setup/languages');
});

test('setup account: client-side validation before any request', async ({ page }) => {
  const api = await fresh(page);
  await page.goto('/setup/account');
  await page.getByRole('textbox', { name: 'Password', exact: true }).fill('short');
  await page.getByLabel('Confirm password').fill('other');
  await page.getByRole('button', { name: 'Create account' }).click();
  await expect(page.getByText('Enter a username.')).toBeVisible();
  await expect(page.getByText('Use at least 8 characters.')).toBeVisible();
  await expect(page.getByText('The passwords do not match.')).toBeVisible();
  expect(api.requests.some((r) => r.url().endsWith('/setup/credentials'))).toBe(false);
  await capture(page, 'setup-account', 'validation-error');
});

const credentialsFail: HandlerSet = () => [{ method: 'POST', path: '/api/v1/setup/credentials', reply: () => errorReply(500) }];
const wrongHost: HandlerSet = () => [
  { method: 'POST', path: '/api/v1/setup/credentials', reply: () => errorReply(403, 'forbidden', 'Open Parlarr by IP address or localhost to finish setup') },
];

test('setup account: server error shows the message', async ({ page }) => {
  await fresh(page, [credentialsFail]);
  await page.goto('/setup/account');
  await createAccount(page);
  await expect(page.getByRole('alert')).toContainText('Something went wrong on the server');
  await capture(page, 'setup-account', 'error');
});

test('setup account: a 403 because of the host name shows the server message', async ({ page }) => {
  await fresh(page, [wrongHost]);
  await page.goto('/setup/account');
  await createAccount(page);
  await expect(page.getByRole('alert')).toContainText('Open Parlarr by IP address or localhost to finish setup');
});

test('setup: after setup it goes back to the app', async ({ page }) => {
  await mockApi(page, [base]);
  await page.goto('/setup/languages');
  await expect(page).toHaveURL('/movies');
});
