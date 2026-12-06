import type { Locator, Page } from '@playwright/test';
import { capture, expect, mockApi, test } from '../mocks/api';
import { base } from '../mocks/base';
import { connections } from '../mocks/handlers/connections';
import { library } from '../mocks/handlers/library';
import { review } from '../mocks/handlers/review';
import { settings } from '../mocks/handlers/settings';

/**
 * Keyboard focus ring on text inputs, textareas, selects and comboboxes (03-ui.md §11, #134):
 * Mantine's input styles drop the outline on focus, global.css puts the 2 px accent ring back.
 */

/** The outline the element shows, and the accent colour resolved the same way. */
async function ring(page: Page, target: Locator) {
  // A key press first: Chromium then treats the focus as keyboard focus (:focus-visible).
  await page.keyboard.press('Shift');
  await target.focus();
  const box = target.locator('xpath=ancestor-or-self::*[contains(@class, "mantine-Input-input")][1]');
  return box.evaluate((el) => {
    const probe = document.createElement('div');
    probe.style.color = 'var(--parlarr-accent)';
    document.body.append(probe);
    const accent = getComputedStyle(probe).color;
    probe.remove();
    const style = getComputedStyle(el);
    return { style: style.outlineStyle, width: style.outlineWidth, offset: style.outlineOffset, color: style.outlineColor, accent };
  });
}

async function expectRing(page: Page, target: Locator) {
  const found = await ring(page, target);
  expect(found, 'focus ring').toMatchObject({ style: 'solid', width: '2px', offset: '2px', color: found.accent });
}

const open = async (page: Page, url: string, handlers: Parameters<typeof mockApi>[1], pageId: string) => {
  await mockApi(page, handlers);
  await page.goto(url);
  await expect(page.locator(`[data-page-id="${pageId}"]`)).toBeVisible();
};

test('settings text input, select and pill input show the ring', async ({ page }) => {
  await open(page, '/settings/general', [settings, connections, base], 'settings-general');
  await expectRing(page, page.getByLabel('Instance name', { exact: true }));
  await capture(page, 'settings-general', 'focus-ring');

  await page.goto('/settings/sources');
  await expect(page.locator('[data-page-id="settings-sources"]')).toBeVisible();
  await expectRing(page, page.locator('[data-field*="rejectTitleKeywords"] input:not([type="hidden"])').first());

  await page.goto('/settings/ui');
  await expect(page.locator('[data-page-id="settings-ui"]')).toBeVisible();
  await expectRing(page, page.getByLabel('Theme', { exact: true }));
  await capture(page, 'settings-ui', 'focus-ring');
});

test('library search shows the ring', async ({ page }) => {
  await open(page, '/movies?view=table', [library, base], 'library-movies');
  await expectRing(page, page.getByRole('textbox', { name: 'Search movies' }));
});

test('review editor textareas show the ring', async ({ page }) => {
  await open(page, '/cuesets/12/review', [review, base], 'review');
  const card = page.getByRole('article', { name: 'Cue #14' });
  await expectRing(page, card.locator('textarea').first());
  await capture(page, 'review', 'focus-ring');
});
