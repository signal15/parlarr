import { capture, errorReply, expect, mockApi, test, type HandlerSet, type MockState } from '../mocks/api';
import { API_KEY, base, shellState } from '../mocks/base';
import { connectionsState, MOCK_ROOTS_WARNING } from '../mocks/fixtures/connections';
import { lockedUsageSchema, settingsState } from '../mocks/fixtures/settings';
import { connections } from '../mocks/handlers/connections';
import { settings } from '../mocks/handlers/settings';
import { system, systemState } from '../mocks/handlers/system';

/** Settings tabs (03-ui.md §2): route slug and sidebar label. */
const TABS: [slug: string, label: string][] = [
  ['general', 'General'],
  ['languages', 'Languages'],
  ['media-management', 'Media Management'],
  ['sources', 'Sources'],
  ['transcription', 'Transcription'],
  ['translation', 'Translation'],
  ['transliteration', 'Transliteration'],
  ['output-style', 'Output & Style'],
  ['connect', 'Connect'],
  ['ui', 'UI'],
];

const STATES: MockState[] = ['default', 'empty', 'error'];

const open = async (page: import('@playwright/test').Page, slug: string, state: MockState = 'default') => {
  const api = await mockApi(page, [[settings, state], [connections, state], base]);
  await page.goto(`/settings/${slug}`);
  await expect(page.locator(`[data-page-id="settings-${slug}"]`)).toBeVisible();
  return api;
};

test.describe('every settings tab', () => {
  for (const [slug, label] of TABS) {
    for (const state of STATES) {
      test(`settings-${slug} ${state}`, async ({ page }, info) => {
        await open(page, slug, state);
        await expect(page.getByRole('heading', { level: 1, name: label })).toBeVisible();
        await expect(page).toHaveTitle(`${label} · Parlarr`);
        if (state === 'error') await expect(page.getByTestId('error-state')).toBeVisible();
        if (state === 'default' && !info.project.use.isMobile) {
          await expect(page.getByRole('navigation', { name: 'Main' }).locator('[aria-current="page"]')).toHaveAttribute('href', `/settings/${slug}`);
        }
        await capture(page, `settings-${slug}`, state);
        if (state === 'default') await capture(page, `settings-${slug}`, state, { fullPage: true, axe: false });
      });
    }
  }
});

test.describe('schema-driven forms', () => {
  test('every section of the mocked schema renders on its tab', async ({ page }) => {
    await open(page, 'general');
    await expect(page.getByRole('heading', { level: 2, name: 'Jobs' })).toBeVisible();
    // The h1 already says General: no second General heading.
    await expect(page.getByRole('heading', { level: 2, name: 'General' })).toHaveCount(0);
    await expect(page.getByLabel('Instance name')).toHaveValue('Parlarr');
    await expect(page.getByText('Host', { exact: true })).toBeVisible();
    await page.goto('/settings/translation');
    await expect(page.getByRole('heading', { level: 2, name: 'Budgets' })).toBeVisible();
    await expect(page.locator('#price-table')).toBeVisible();
  });

  test('a translation server in the local network is noted as free under its URL (issue #10)', async ({ page }) => {
    const api = await mockApi(page, [[settings, 'default'], [connections, 'default'], system, base]);
    systemState(api).status.translationServerLocal = true;
    await page.goto('/settings/translation');
    const note = page.getByTestId('local-server-note');
    await expect(note).toHaveText('Models on this server are treated as free because it is on your network.');
    await note.scrollIntoViewIfNeeded();
    await capture(page, 'settings-translation', 'local-server');
  });

  test('advanced fields appear with "Show advanced"', async ({ page }) => {
    await open(page, 'transcription');
    await expect(page.getByLabel('Endpoint path')).toHaveCount(0);
    await page.getByRole('switch', { name: /advanced/i }).check();
    await expect(page.getByLabel('Endpoint path')).toBeVisible();
  });
});

test.describe('saving', () => {
  test('lesson9: remote transcription is configured, saved and tested from the UI', async ({ page }, info) => {
    const api = await open(page, 'transcription');
    await expect(page.getByTestId('settings-transcription-remote-apiKey-status')).toHaveText('Set');
    await page.getByLabel('Model', { exact: true }).fill('large-v3');
    await expect(page.getByText('Unsaved changes').or(page.getByRole('status', { name: 'Unsaved changes' })).first()).toBeVisible();
    await capture(page, 'settings-transcription', 'dirty');
    await page.keyboard.press('ControlOrMeta+s');
    await expect.poll(() => settingsState(api).puts.length).toBe(1);
    const body = settingsState(api).puts[0].body as { remote: Record<string, unknown> };
    expect(body.remote.model).toBe('large-v3');
    expect(body.remote).not.toHaveProperty('apiKey');
    expect(body.remote).not.toHaveProperty('apiKeySet');
    if (info.project.name !== 'desktop-dark') return;
    await page.getByRole('button', { name: 'Test' }).click();
    await expect(page.getByTestId('test-result')).toContainText('Connected to whisper.lan:8080');
    expect(settingsState(api).tests[0].body).not.toHaveProperty('remote.apiKey');
  });

  test('clearing a secret sends an empty string', async ({ page }, info) => {
    test.skip(info.project.name !== 'desktop-dark', 'behaviour only');
    const api = await open(page, 'transcription');
    await page.getByRole('button', { name: 'Clear' }).click();
    await expect(page.getByTestId('settings-transcription-remote-apiKey-status')).toHaveText('Will be cleared');
    await page.getByRole('button', { name: 'Save' }).click();
    await expect.poll(() => settingsState(api).puts.length).toBe(1);
    expect((settingsState(api).puts[0].body as { remote: Record<string, unknown> }).remote.apiKey).toBe('');
    await expect(page.getByTestId('settings-transcription-remote-apiKey-status')).toHaveText('Not set');
  });

  test('a 422 puts the message next to the field and focuses it', async ({ page }) => {
    const api = await open(page, 'transcription');
    settingsState(api).reject = { section: 'transcription', details: [{ loc: ['body', 'remote', 'baseUrl'], msg: 'Enter a URL that starts with http:// or https://', type: 'value_error' }] };
    await page.getByLabel('Server URL', { exact: true }).fill('whisper.lan:8080');
    await page.getByRole('button', { name: 'Save' }).click();
    await expect(page.getByText('Enter a URL that starts with http:// or https://')).toBeVisible();
    await expect(page.getByLabel('Server URL', { exact: true })).toBeFocused();
    await capture(page, 'settings-transcription', 'validation-error');
  });

  test('the privacy notice appears for a public transcription host', async ({ page }) => {
    await open(page, 'transcription');
    await expect(page.getByTestId('privacy-notice')).toHaveCount(0);
    await page.getByLabel('Server URL', { exact: true }).fill('https://api.openai.com');
    await expect(page.getByTestId('privacy-notice')).toContainText('api.openai.com');
    await capture(page, 'settings-transcription', 'privacy-notice');
  });

  test('the privacy notice follows the Test result for a LAN-looking host (#133)', async ({ page }) => {
    const api = await open(page, 'transcription');
    settingsState(api).testResult.transcription = {
      ok: true,
      message: 'Connected to whisper.example.lan:8080.',
      details: { audioLeavesLocalNetwork: true, latencyMs: 182 },
    };
    await page.getByLabel('Server URL', { exact: true }).fill('http://whisper.example.lan:8080');
    await expect(page.getByTestId('privacy-notice')).toHaveCount(0);
    await page.getByRole('button', { name: 'Test' }).click();
    await expect(page.getByTestId('test-result')).toContainText('Audio leaves the local network');
    await expect(page.getByTestId('privacy-notice')).toContainText('whisper.example.lan:8080');
    await capture(page, 'settings-transcription', 'privacy-after-test');
  });

  test('the VAD switch is shown for the local backend only (#133)', async ({ page }) => {
    await open(page, 'transcription');
    await expect(page.getByLabel('Server URL', { exact: true })).toBeVisible();
    await expect(page.getByLabel('Voice activity detection')).toHaveCount(0);
    await page.getByLabel('Backend', { exact: true }).click();
    await page.getByRole('option', { name: 'Local (faster-whisper)' }).click();
    await expect(page.getByLabel('Voice activity detection')).toBeChecked();
    await capture(page, 'settings-transcription', 'local-backend');
  });
});

test.describe('keyboard', () => {
  test('a field is reachable with Tab, changed with the keyboard and saved with Ctrl/Cmd+S', async ({ page }, info) => {
    test.skip(info.project.name !== 'desktop-dark', 'behaviour only');
    const api = await open(page, 'ui');
    await page.getByRole('heading', { level: 1, name: 'UI' }).click();
    await page.keyboard.press('Tab');
    await expect(page.getByLabel('Theme', { exact: true })).toBeFocused();
    await page.keyboard.press('ArrowDown');
    await page.keyboard.press('ArrowDown');
    await page.keyboard.press('Enter');
    // Enter used to commit the old value now and then (#107): a deferred highlight sync in the
    // select ran between ArrowDown and Enter. Patched in frontend/patches; covered by a component
    // test in SettingsPage.test.tsx. The form must hold the edit before the shortcut saves it.
    await expect(page.getByLabel('Theme', { exact: true })).toHaveValue('Light');
    await expect(page.getByRole('status', { name: 'Unsaved changes' })).toBeVisible();
    await page.keyboard.press('ControlOrMeta+s');
    await expect.poll(() => settingsState(api).puts.length).toBe(1);
    expect(settingsState(api).puts[0].body.theme).toBe('light');
  });
});

test.describe('unsaved-change guard', () => {
  test('in-app navigation asks before discarding edits', async ({ page }, info) => {
    test.skip(!!info.project.use.isMobile, 'the sidebar is a drawer on mobile; the guard is the same');
    await open(page, 'ui');
    await page.getByLabel('Relative dates').uncheck();
    const nav = page.getByRole('navigation', { name: 'Main' });
    await nav.getByRole('link', { name: 'General' }).click();
    const dialog = page.getByRole('dialog', { name: 'Discard unsaved changes?' });
    await expect(dialog).toBeVisible();
    if (info.project.name === 'desktop-dark' || info.project.name === 'desktop-light') await capture(page, 'settings-ui', 'unsaved-guard');
    await page.keyboard.press('Escape');
    await expect(dialog).toBeHidden();
    await expect(page).toHaveURL(/\/settings\/ui$/);
    await nav.getByRole('link', { name: 'General' }).click();
    await page.getByRole('button', { name: 'Discard changes' }).click();
    await expect(page).toHaveURL(/\/settings\/general$/);
  });

  test('closing the tab with edits asks first (beforeunload)', async ({ page }, info) => {
    test.skip(info.project.name !== 'desktop-dark', 'behaviour only');
    await open(page, 'ui');
    await page.getByLabel('Relative dates').uncheck();
    const dialog = new Promise<string>((resolve) =>
      page.once('dialog', (d) => {
        resolve(d.type());
        void d.dismiss();
      }),
    );
    await page.close({ runBeforeUnload: true });
    expect(await dialog).toBe('beforeunload');
  });
});

test.describe('security', () => {
  test('API key is masked, revealed on demand and regenerated after confirmation', async ({ page }, info) => {
    test.skip(info.project.name !== 'desktop-dark', 'behaviour only');
    await open(page, 'general');
    const key = page.locator('#settings-api-key');
    await expect(key).not.toHaveValue(API_KEY);
    await page.getByRole('button', { name: 'Show', exact: true }).click();
    await expect(key).toHaveValue(API_KEY);
    await page.getByRole('button', { name: 'Regenerate' }).click();
    await expect(page.getByRole('dialog', { name: 'Regenerate the API key?' })).toBeVisible();
    await page.getByRole('dialog').getByRole('button', { name: 'Regenerate' }).click();
    await expect(page.getByRole('dialog')).toBeHidden();
  });

  test('a wrong current password is shown on that field', async ({ page }, info) => {
    test.skip(info.project.name !== 'desktop-dark', 'behaviour only');
    await open(page, 'general');
    await page.getByLabel('Username').fill('demo');
    await page.getByLabel('Current password').fill('wrong-password');
    await page.getByRole('button', { name: 'Change login' }).click();
    await expect(page.getByText('The current password is incorrect')).toBeVisible();
  });
});

test.describe('connect', () => {
  test('add a Sonarr connection, test it and save it', async ({ page }, info) => {
    const api = await open(page, 'connect', 'empty');
    await page.getByRole('button', { name: 'Add to Library' }).click();
    await page.getByRole('dialog').getByRole('button', { name: 'Sonarr' }).click();
    const dialog = page.getByRole('dialog', { name: 'Add Sonarr' });
    await dialog.getByLabel('URL').fill('http://sonarr.lan:8989');
    await dialog.getByLabel('API key').fill('abcdef0123456789abcdef0123456789');
    await dialog.getByRole('button', { name: 'Test' }).click();
    await expect(dialog.getByTestId('test-result')).toContainText('Sonarr 4.0.15');
    await capture(page, 'settings-connect', 'modal-open');
    await dialog.getByRole('button', { name: 'Save' }).click();
    await expect(dialog).toBeHidden();
    const writes = connectionsState(api).writes;
    expect(writes.map((w) => `${w.method} ${w.path}`)).toEqual(['POST /connections/test', 'POST /connections']);
    expect((writes[1].body.config as Record<string, unknown>).apiKey).toBe('abcdef0123456789abcdef0123456789');
    await expect(page.getByTestId('connection-card')).toHaveCount(1);
    if (info.project.name !== 'desktop-dark') return;
    await page.getByRole('button', { name: 'Webhook' }).click();
    await expect(page.getByLabel('Webhook URL')).toHaveValue(/\?apikey=/);
  });

  test('the Bazarr card shows the post-processing command, hidden while the route 404s', async ({ page }, info) => {
    test.skip(info.project.name !== 'desktop-dark', 'behaviour only');
    const api = await open(page, 'connect');
    const block = page.getByTestId('bazarr-command');
    await expect(block).toContainText('{{subtitles_language_code3}}');
    await expect(block).toContainText('webhook/bazarr?apikey=');
    connectionsState(api).bazarr = null;
    await page.reload();
    await expect(page.getByTestId('connection-card').first()).toBeVisible();
    await expect(page.getByTestId('bazarr-command')).toHaveCount(0);
  });

  test('root folders warn about folders outside the library roots', async ({ page }, info) => {
    test.skip(info.project.name !== 'desktop-dark', 'behaviour only');
    const api = await open(page, 'connect');
    await page.getByRole('button', { name: 'Root folders' }).first().click();
    await expect(page.getByText('Not in library roots')).toHaveCount(4);
    await page.getByRole('button', { name: 'Add to library roots' }).first().click();
    await expect.poll(() => settingsState(api).puts.at(-1)?.body.libraryRoots).toEqual(['/media/movies', '/media/tv', '/media/tv-kids']);
  });

  test('Esc closes the connection editor', async ({ page }, info) => {
    test.skip(info.project.name !== 'desktop-dark', 'behaviour only');
    await open(page, 'connect');
    await page.getByRole('button', { name: 'Edit Sonarr' }).click();
    await expect(page.getByRole('dialog', { name: /Edit Sonarr/ })).toBeVisible();
    await page.keyboard.press('Escape');
    await expect(page.getByRole('dialog')).toBeHidden();
  });
});

/** Dialogs, warnings and the loading skeleton, captured at both sizes in both themes (invented data). */
test.describe('dialogs and transient states', () => {
  test('loading skeleton', async ({ page }) => {
    await mockApi(page, [[settings, 'loading'], [connections, 'loading'], base]);
    await page.goto('/settings/general');
    await expect(page.locator('[data-page-id="settings-general"] [data-loading]').first()).toBeVisible();
    await capture(page, 'settings-general', 'loading');
  });

  test('port-forwarder note with the auth health warning', async ({ page, theme }) => {
    const api = await mockApi(page, [[settings, 'default'], [connections, 'default'], base]);
    const refused =
      "clients from 192.168.65.1 still log in: it is a port forwarder (Docker Desktop or the default gateway), so every client it passes on looks local; add it to trusted port forwarders only if Parlarr's port is not reachable from outside your network";
    shellState(api, theme).health = [{ source: 'auth', type: 'warning', message: refused }];
    await page.goto('/settings/general');
    const note = page.getByTestId('local-bypass-note');
    await expect(note).toContainText(refused);
    // The note belongs to the "Authentication required" row of the Security group.
    const row = page.locator('[data-field$="authenticationRequired"]');
    await expect(row.getByTestId('local-bypass-note')).toBeVisible();
    await row.evaluate((element) => element.scrollIntoView({ block: 'center' }));
    await capture(page, 'settings-general', 'forwarder-note');
  });

  test('anonymous usage: what is sent, then turned off and saved', async ({ page }, info) => {
    const api = await open(page, 'general');
    const row = page.locator('[data-field$="anonymousUsage"]');
    const toggle = page.getByRole('switch', { name: 'Send anonymous usage data' });
    await expect(toggle).toBeChecked();
    await expect(row.locator('xpath=ancestor::fieldset[1]/legend')).toHaveText('Privacy');
    const disclosure = row.getByRole('button', { name: 'What is sent' });
    await disclosure.focus();
    await page.keyboard.press('Enter');
    await expect(disclosure).toHaveAttribute('aria-expanded', 'true');
    await expect(row.getByRole('listitem')).toHaveCount(5);
    await expect(row.getByText('The Parlarr version')).toBeVisible();
    await row.evaluate((element) => element.scrollIntoView({ block: 'center' }));
    await capture(page, 'settings-general', 'usage-disclosure');
    if (info.project.name !== 'desktop-dark') return;
    await toggle.focus();
    await page.keyboard.press('Space');
    await expect(toggle).not.toBeChecked();
    await page.getByRole('button', { name: 'Save' }).click();
    await expect.poll(() => settingsState(api).puts.find((p) => p.section === 'general')?.body.anonymousUsage).toBe(false);
  });

  test('anonymous usage turned off by PARLARR_ANONYMOUS_USAGE=false', async ({ page }) => {
    const api = await mockApi(page, [[settings, 'default'], [connections, 'default'], base]);
    settingsState(api).schema = lockedUsageSchema();
    await page.goto('/settings/general');
    const toggle = page.getByRole('switch', { name: 'Send anonymous usage data' });
    await expect(toggle).toBeDisabled();
    await expect(toggle).not.toBeChecked();
    const note = page.getByTestId('usage-locked');
    await expect(note).toHaveText('Turned off by the environment variable PARLARR_ANONYMOUS_USAGE=false.');
    await note.evaluate((element) => element.scrollIntoView({ block: 'center' }));
    await capture(page, 'settings-general', 'usage-locked');
  });

  test('regenerate API key confirmation', async ({ page }) => {
    await open(page, 'general');
    await page.getByRole('button', { name: 'Regenerate' }).click();
    await expect(page.getByRole('dialog', { name: 'Regenerate the API key?' })).toBeVisible();
    await capture(page, 'settings-general', 'regenerate-confirm');
  });

  test('folder picker', async ({ page }) => {
    await open(page, 'media-management');
    await page.getByRole('button', { name: 'Browse for path 1' }).first().click();
    const dialog = page.getByRole('dialog', { name: 'Choose a folder' });
    await expect(dialog).toBeVisible();
    await dialog.getByRole('button', { name: 'Up' }).click();
    await expect(dialog.getByRole('button', { name: /tv-kids/ })).toBeVisible();
    await capture(page, 'settings-media-management', 'folder-picker');
  });

  test('prompt with an unknown variable', async ({ page }) => {
    await open(page, 'translation');
    const prompt = page.getByLabel('System prompt', { exact: true });
    await prompt.press('ControlOrMeta+End');
    await prompt.pressSequentially(' $invented_variable');
    const warning = page.getByText('Not a variable of this template, sent as typed: $invented_variable');
    await expect(warning).toBeVisible();
    await warning.scrollIntoViewIfNeeded();
    await capture(page, 'settings-translation', 'prompt-unknown-variable');
  });

  test('model picker: a list that cannot be fetched, and the list loading', async ({ page }) => {
    let fail = true;
    const models: HandlerSet = () => [
      {
        method: 'POST',
        path: '/api/v1/settings/translation/models',
        reply: () => (fail ? errorReply(502, 'upstream_error', 'the model list could not be fetched: HTTP 401: invalid x-api-key') : 'never'),
      },
    ];
    await mockApi(page, [models, settings, connections, base]);
    await page.goto('/settings/translation');
    await expect(page.getByTestId('model-list-error').first()).toContainText('Model list unavailable (the model list could not be fetched: HTTP 401');
    await capture(page, 'settings-translation', 'model-list-error');
    fail = false;
    await page.getByRole('button', { name: 'Refresh the model list' }).first().click();
    await expect(page.getByRole('combobox', { name: 'Model' }).first().locator('xpath=..').locator('[data-loading]')).toBeVisible();
    await capture(page, 'settings-translation', 'model-list-loading');
  });

  test("model picker: the provider's list, free typing and the price hint", async ({ page }) => {
    await open(page, 'translation');
    const model = page.getByRole('combobox', { name: 'Model' }).first();
    await model.fill('claude-unpriced-preview');
    await expect(page.getByText("claude-unpriced-preview is not in the provider's model list.")).toBeVisible();
    await expect(page.getByTestId('model-no-price')).toBeVisible();
    await model.fill('claude-sonnet');
    await expect(page.getByRole('option', { name: /claude-sonnet-older/ })).toContainText('retires 2027-03-01');
    await expect(page.getByRole('option', { name: /claude-sonnet-oldest/ })).toHaveCount(0); // retired
    await capture(page, 'settings-translation', 'model-list');
    await page.getByRole('option', { name: /claude-sonnet-example/ }).click();
    await expect(model).toHaveValue('claude-sonnet-example');
    await expect(page.getByTestId('model-no-price')).toHaveCount(0); // priced
  });

  test('connection kind picker', async ({ page }) => {
    await open(page, 'connect');
    await page.getByRole('button', { name: 'Add to Library' }).click();
    await expect(page.getByRole('dialog').getByRole('button', { name: 'Sonarr' })).toBeVisible();
    await capture(page, 'settings-connect', 'kind-picker');
  });

  test('notification kind picker with Discord and Telegram', async ({ page }) => {
    const api = await mockApi(page, [[settings, 'default'], [connections, 'default'], base]);
    const kinds = connectionsState(api).kinds ?? [];
    const ntfy = kinds.find((k) => k.kind === 'ntfy');
    if (!ntfy) throw new Error('the connection mocks have no ntfy kind');
    kinds.push({ ...ntfy, kind: 'discord', title: 'Discord' }, { ...ntfy, kind: 'telegram', title: 'Telegram' });
    await page.goto('/settings/connect');
    await page.getByRole('button', { name: 'Add to Notifications' }).click();
    const picker = page.getByRole('dialog', { name: 'Add to Notifications' });
    await expect(picker.getByRole('button', { name: 'Discord' }).locator('.tabler-icon-messages')).toBeVisible();
    await expect(picker.getByRole('button', { name: 'Telegram' }).locator('.tabler-icon-message-circle')).toBeVisible();
    await capture(page, 'settings-connect', 'kind-picker-notifications');
  });

  test('webhook dialog', async ({ page }) => {
    await open(page, 'connect');
    await page.getByRole('button', { name: 'Webhook' }).first().click();
    await expect(page.getByLabel('Webhook URL')).toHaveValue(/\?apikey=/);
    await capture(page, 'settings-connect', 'webhook-dialog');
  });

  test('root folders dialog with warnings', async ({ page }) => {
    await open(page, 'connect');
    await page.getByRole('button', { name: 'Root folders' }).first().click();
    await expect(page.getByText('Not in library roots')).toHaveCount(4);
    await expect(page.getByText('Parlarr cannot write here')).toBeVisible();
    await capture(page, 'settings-connect', 'root-folders');
  });

  test('saving library roots Parlarr cannot use leaves a warning', async ({ page }) => {
    const api = await open(page, 'media-management');
    settingsState(api).testResult.media_management = MOCK_ROOTS_WARNING;
    await page.getByLabel('Also write SRT').click();
    await page.getByRole('button', { name: 'Save' }).click();
    await expect(page.getByText('Parlarr cannot use every library root')).toBeVisible();
    await expect(page.getByText(MOCK_ROOTS_WARNING.message)).toBeVisible();
    await capture(page, 'settings-media-management', 'roots-warning');
  });
});
