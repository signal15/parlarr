import type { Page } from '@playwright/test';
import { expect, test, updateSettings } from '../support/fixtures';

const save = (page: Page) => page.getByRole('button', { name: 'Save', exact: true }).click();

test('settings: Output & Style layout, palette order and preset with the live preview; they persist', async ({ page, api }) => {
  const status = (await (await api.get('system/status')).json()) as { ffmpeg: { hasLibass: boolean } };
  // CI runners and the Docker image have libass; Homebrew's ffmpeg does not.
  if (process.env.CI) expect(status.ffmpeg.hasLibass, 'libass in CI').toBe(true);
  const preview = async () => {
    if (!status.ffmpeg.hasLibass) return expect(page.getByTestId('preview-unavailable')).toBeVisible();
    const image = page.getByTestId('preview-image');
    await expect(image).toBeVisible();
    await expect.poll(() => image.evaluate((img: HTMLImageElement) => img.complete && img.naturalWidth > 0), { timeout: 20_000 }).toBe(true);
  };
  const before = await updateSettings(api, 'output_style', () => undefined);
  try {
    await page.goto('/settings/output-style');
    await preview();
    await page.getByRole('combobox', { name: 'Layout', exact: true }).click();
    await page.getByRole('option', { name: /^Column/ }).click();
    await page.getByRole('radiogroup', { name: 'Preview layout' }).getByText('Column', { exact: true }).click();
    await expect(page.getByRole('radio', { name: 'Column' })).toBeChecked();
    const preset = page.getByRole('button', { name: 'Preset: Parlarr (colour-blind safe)' });
    const custom = page.getByRole('button', { name: 'Presets', exact: true });
    // A custom order (the default with its first two colours swapped) warns and persists.
    await page.getByRole('button', { name: /^Preset/ }).click();
    await page.getByRole('menuitem', { name: /Parlarr/ }).click();
    await expect(preset).toBeVisible();
    await page.getByRole('button', { name: 'Move colour 1 down' }).click();
    await expect(custom).toBeVisible();
    await expect(page.getByTestId('palette-warning').first()).toContainText('look alike');
    await preview();
    await save(page);
    await expect(page.getByRole('button', { name: 'Save', exact: true })).toBeDisabled();
    await page.reload();
    await expect(page.getByRole('combobox', { name: 'Layout', exact: true })).toHaveValue(/^Column/);
    await expect(custom).toBeVisible();
    // The preset restores the colour-blind-safe default.
    await custom.click();
    await page.getByRole('menuitem', { name: /Parlarr/ }).click();
    await expect(preset).toBeVisible();
    await expect(page.getByTestId('palette-warning')).toHaveCount(0);
    await preview();
    await save(page);
    await expect(page.getByRole('button', { name: 'Save', exact: true })).toBeDisabled();
    await page.reload();
    await expect(preset).toBeVisible();
  } finally {
    await updateSettings(api, 'output_style', (values) => Object.assign(values, before));
  }
});

test('settings: a learning language added in Languages persists after reload', async ({ page, api }) => {
  const before = await updateSettings(api, 'languages', () => undefined);
  try {
    await page.goto('/settings/languages');
    await page.getByPlaceholder('Add a language…').click();
    await page.getByRole('option', { name: /^German/ }).click();
    await save(page);
    await page.reload();
    await expect(page.getByRole('button', { name: 'Remove German' })).toBeVisible();
    await expect(page.getByRole('button', { name: 'Remove French' })).toBeVisible();
  } finally {
    await updateSettings(api, 'languages', (values) => Object.assign(values, before));
  }
});

test('settings: the Transcription and Translation Test buttons reach the demo servers', async ({ page }) => {
  await page.goto('/settings/transcription');
  await page.getByRole('button', { name: 'Test', exact: true }).click();
  await expect(page.getByTestId('test-result')).toContainText('Test passed');
  await page.goto('/settings/translation');
  await page.getByRole('button', { name: 'Test', exact: true }).click();
  await expect(page.getByTestId('test-result')).toContainText('Test passed');
});

test('settings: leaving a tab with unsaved changes asks first', async ({ page }) => {
  await page.goto('/settings/ui');
  const relative = page.getByRole('switch', { name: /^Relative dates/ });
  await relative.uncheck();
  const nav = page.getByRole('navigation', { name: 'Main' });
  await nav.getByRole('link', { name: 'General' }).click();
  const dialog = page.getByRole('dialog', { name: 'Discard unsaved changes?' });
  await expect(dialog).toBeVisible();
  await page.keyboard.press('Escape');
  await expect(page).toHaveURL(/\/settings\/ui$/);
  await expect(relative).not.toBeChecked();
  await nav.getByRole('link', { name: 'General' }).click();
  await page.getByRole('button', { name: 'Discard changes' }).click();
  await expect(page).toHaveURL(/\/settings\/general$/);
  await page.goto('/settings/ui');
  await expect(relative).toBeChecked();
});

test('settings: every tab opens without an error', async ({ page }) => {
  const tabs = ['general', 'languages', 'media-management', 'sources', 'transcription', 'translation', 'transliteration', 'output-style', 'connect', 'ui'];
  for (const tab of tabs) {
    await page.goto(`/settings/${tab}`);
    await expect(page.locator(`[data-page-id="settings-${tab}"]`)).toBeVisible();
    await expect(page.getByRole('heading', { level: 1 })).toBeVisible();
    await expect(page.getByTestId('error-state')).toHaveCount(0);
  }
});
