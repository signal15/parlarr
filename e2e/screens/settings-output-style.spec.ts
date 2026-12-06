import type { Page } from '@playwright/test';
import { capture, errorReply, expect, mockApi, test, type HandlerSet, type MockHandle } from '../mocks/api';
import { base } from '../mocks/base';
import { connections } from '../mocks/handlers/connections';
import { settings } from '../mocks/handlers/settings';
import { settingsState } from '../mocks/fixtures/settings';

/** Settings → Output & Style (PR-21): palette and font widgets and the live preview. */

const PAGE = 'settings-output-style';
const VIDEO = '/media/movies/Invented Film (2021)/Invented Film (2021).mkv';

/**
 * The file browser lists one invented film inside the library. Like the backend, it offers `/`
 * besides the library root unless the picker asks for `libraryOnly` (issue #133).
 */
const videoFiles: HandlerSet = () => [
  {
    method: 'GET',
    path: '/api/v1/filesystem',
    reply: ({ url }) => {
      const path = url.searchParams.get('path') ?? '';
      const root = { name: '/media/movies', path: '/media/movies', type: 'directory', size: null };
      const libraryOnly = url.searchParams.get('libraryOnly') === 'true';
      if (libraryOnly && path && !path.startsWith('/media/movies')) return errorReply(403, 'path_not_allowed', 'The path is outside the library roots');
      if (!path) return { body: { path: null, parent: null, entries: libraryOnly ? [root] : [{ ...root, name: '/', path: '/' }, root] } };
      if (path === '/media/movies')
        return { body: { path, parent: libraryOnly ? null : '/media', entries: [{ name: 'Invented Film (2021)', path: '/media/movies/Invented Film (2021)', type: 'directory', size: null }] } };
      return { body: { path, parent: '/media/movies', entries: [{ name: 'Invented Film (2021).mkv', path: VIDEO, type: 'video', size: 4_812_000_000 }] } };
    },
  },
];

/** No library roots are configured, so the video picker has nothing to offer. */
const noRoots: HandlerSet = () => [{ method: 'GET', path: '/api/v1/filesystem', reply: () => ({ body: { path: null, parent: null, entries: [] } }) }];

const noLibass: HandlerSet = () => [
  { method: 'POST', path: '/api/v1/style/preview', reply: () => errorReply(503, 'libass_unavailable', 'The preview needs ffmpeg built with libass; see System → Status') },
];

async function open(page: Page, extra: HandlerSet[] = []): Promise<MockHandle> {
  const api = await mockApi(page, [...extra, settings, connections, base]);
  await page.goto('/settings/output-style');
  await expect(page.locator(`[data-page-id="${PAGE}"]`)).toBeVisible();
  return api;
}

/** Waits until the preview image has decoded. */
async function previewShown(page: Page) {
  const image = page.getByTestId('preview-image');
  await expect(image).toBeVisible();
  await expect.poll(() => image.evaluate((img: HTMLImageElement) => img.complete && img.naturalWidth > 0)).toBe(true);
}

const previewBodies = (api: MockHandle) =>
  api.requests.filter((r) => r.url().endsWith('/api/v1/style/preview')).map((r) => r.postDataJSON() as Record<string, unknown> & { style: Record<string, unknown> });

test('preview of the saved style on the neutral background', async ({ page }) => {
  const api = await open(page);
  await previewShown(page);
  expect(previewBodies(api)[0]).toMatchObject({ layout: 'inline', language: 'fr', videoPath: null });
  await expect(page.getByTestId('palette-check')).toContainText('Neighbouring colours stay distinct');
  await capture(page, PAGE, 'preview');
  await capture(page, PAGE, 'preview', { fullPage: true, axe: false });
});

test('changing a setting updates the preview within one debounce interval; saving persists output_style', async ({ page }) => {
  const api = await open(page);
  await previewShown(page);
  const before = previewBodies(api).length;
  await page.getByLabel('Source size', { exact: true }).fill('64');
  const started = Date.now();
  await expect.poll(() => previewBodies(api).slice(before).some((b) => b.style.sourceSize === 64), { timeout: 3000 }).toBe(true);
  expect(Date.now() - started).toBeLessThan(1500); // 600 ms debounce plus rendering slack
  await page.keyboard.press('ControlOrMeta+s');
  await expect.poll(() => settingsState(api).puts.filter((p) => p.section === 'output_style').length).toBe(1);
  expect(settingsState(api).puts.find((p) => p.section === 'output_style')?.body.sourceSize).toBe(64);
  await page.reload();
  await expect(page.getByLabel('Source size', { exact: true })).toHaveValue('64');
});

test('column layout from the keyboard', async ({ page }) => {
  const api = await open(page);
  await previewShown(page);
  const inline = page.getByRole('radio', { name: 'Inline' });
  await inline.focus();
  await page.keyboard.press('ArrowRight');
  await expect(page.getByRole('radio', { name: 'Column' })).toBeChecked();
  await expect.poll(() => previewBodies(api).at(-1)?.layout, { timeout: 3000 }).toBe('column');
  await previewShown(page);
  await capture(page, PAGE, 'column');
});

test('a custom palette with neighbours too close under deuteranopia shows a warning', async ({ page }) => {
  await open(page);
  await page.getByLabel('Colour 1', { exact: true }).fill('#FF0000');
  await page.getByLabel('Colour 2', { exact: true }).fill('#00AA00');
  await expect(page.getByTestId('palette-warning').first()).toContainText('Colours 1 and 2 look alike with deuteranopia');
  await page.getByLabel('Colour 2', { exact: true }).blur();
  await page.getByRole('group', { name: 'Word palette' }).scrollIntoViewIfNeeded();
  await capture(page, PAGE, 'palette-warning');
});

test('presets: the colour-blind-safe default is marked and restores a reordered palette', async ({ page }) => {
  await open(page);
  const preset = page.getByRole('button', { name: 'Preset: Parlarr (colour-blind safe)' });
  await expect(preset).toBeVisible();
  await expect(page.getByTestId('palette-warning')).toHaveCount(0);
  // Only the default's own order keeps neighbours apart: swapping two colours warns.
  await page.getByRole('button', { name: 'Move colour 1 down' }).click();
  await expect(page.getByTestId('palette-warning').first()).toContainText('Colours 2 and 3 look alike with deuteranopia');
  await page.getByRole('button', { name: 'Presets' }).click();
  await expect(page.getByRole('menuitem')).toHaveCount(1);
  await expect(page.getByRole('menuitem', { name: /Parlarr/ })).toContainText('Colour-blind safe');
  await capture(page, PAGE, 'presets', { axe: false });
  await page.getByRole('menuitem', { name: /Parlarr/ }).click();
  await expect(preset).toBeVisible();
  await expect(page.getByTestId('palette-warning')).toHaveCount(0);
});

test('fonts per script list the installed families', async ({ page }) => {
  await open(page);
  const family = page.getByRole('textbox', { name: 'Font family, row 1' }).or(page.locator('input[aria-label="Font family, row 1"]')).first();
  await family.click();
  await expect(page.getByRole('option', { name: 'Noto Sans Thai (not installed)' })).toHaveAttribute('data-combobox-disabled', 'true');
  await page.getByRole('option', { name: 'Noto Sans', exact: true }).click();
  await expect(family).toHaveValue('Noto Sans');
});

test('preview on a frame of a title picked in the file browser', async ({ page }) => {
  const api = await open(page, [videoFiles]);
  await previewShown(page);
  await page.locator('label', { hasText: 'Video frame' }).click(); // the radio input itself is visually hidden
  const dialog = page.getByRole('dialog', { name: 'Choose a video' });
  // Only the library roots are offered, never `/` (issue #133).
  await expect(dialog.getByText('/media/movies')).toBeVisible();
  await expect(dialog.getByText('/', { exact: true })).toHaveCount(0);
  await expect(dialog.getByLabel('Video path')).toHaveAttribute('placeholder', 'Library roots');
  await capture(page, PAGE, 'video-picker');
  await dialog.getByText('/media/movies').click();
  await dialog.getByText('Invented Film (2021)', { exact: true }).click();
  await dialog.getByText('Invented Film (2021).mkv').click();
  await expect(dialog).toBeHidden();
  await expect.poll(() => previewBodies(api).at(-1)?.videoPath, { timeout: 3000 }).toBe(VIDEO);
  await previewShown(page);
  await expect(page.getByRole('slider', { name: 'Preview position' })).toHaveAttribute('aria-valuemax', '6312');
  await capture(page, PAGE, 'video');
});

test('video picker: a path outside the library roots is a limit with a way back, not an error', async ({ page }) => {
  await open(page, [videoFiles]);
  await previewShown(page);
  await page.locator('label', { hasText: 'Video frame' }).click();
  const dialog = page.getByRole('dialog', { name: 'Choose a video' });
  await dialog.getByLabel('Video path').fill('/');
  await dialog.getByLabel('Video path').press('Enter');
  await expect(dialog.getByText('That path is outside the configured library roots.')).toBeVisible();
  await expect(dialog.getByRole('button', { name: 'Retry' })).toHaveCount(0);
  await capture(page, PAGE, 'video-picker-refused');
  await dialog.getByRole('button', { name: 'Show library roots' }).click();
  await expect(dialog.getByText('/media/movies')).toBeVisible();
  await expect(dialog.getByLabel('Video path')).toHaveValue('');
});

test('video picker without library roots says where to add one', async ({ page }) => {
  await open(page, [noRoots]);
  await previewShown(page);
  await page.locator('label', { hasText: 'Video frame' }).click();
  const dialog = page.getByRole('dialog', { name: 'Choose a video' });
  await expect(dialog.getByText('No library roots are set. Add one under Settings → Media Management to pick a video.')).toBeVisible();
  await capture(page, PAGE, 'video-picker-empty');
});

test('lesson8: without libass the preview explains why and links to System → Status', async ({ page }) => {
  await open(page, [noLibass]);
  const alert = page.getByTestId('preview-unavailable');
  await expect(alert).toContainText('needs ffmpeg built with libass');
  await expect(alert.getByRole('link', { name: 'Check System → Status' })).toHaveAttribute('href', '/system/status');
  await capture(page, PAGE, 'no-libass');
});

test('below lg the preview is a collapsible panel above the form', async ({ page }, info) => {
  test.skip(!info.project.use.isMobile, 'from lg up the preview is a sticky column');
  await open(page);
  await previewShown(page);
  const toggle = page.getByRole('button', { name: 'Hide preview' });
  await expect(toggle).toHaveAttribute('aria-expanded', 'true');
  await toggle.click();
  await expect(page.getByTestId('preview-image')).toBeHidden();
  await expect(page.getByRole('button', { name: 'Show preview' })).toHaveAttribute('aria-expanded', 'false');
  await capture(page, PAGE, 'collapsed');
});
