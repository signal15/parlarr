import { mkdirSync } from 'node:fs';
import path from 'node:path';
import { expect, type Page } from '@playwright/test';
import { REPO_ROOT } from './demo';

/**
 * README and docs screenshots (04-testing.md §12.4, 03-ui.md §13.3), written to
 * docs/screenshots/<pageId>.png. Taken only with PARLARR_SCREENSHOTS=1 (scripts/screenshots.ts).
 */
export const SCREENSHOTS = process.env.PARLARR_SCREENSHOTS === '1';

const OUT = path.join(REPO_ROOT, 'docs', 'screenshots');

/**
 * Waits until the page on screen has settled and writes `<pageId>.png`. `fullPage` captures the
 * whole scrollable document instead of the viewport (pages outside the shell, such as the setup
 * wizard steps, grow taller than 900 px and would otherwise be cut off).
 */
export async function capture(
  page: Page,
  pageId: string,
  ready?: () => Promise<void>,
  { fullPage = false }: { fullPage?: boolean } = {},
): Promise<void> {
  await expect(page.locator(`[data-page-id="${pageId}"]`).first()).toBeVisible();
  if (ready) await ready();
  await page.waitForLoadState('networkidle');
  await expect(page.locator('[data-loading]:visible')).toHaveCount(0);
  await page.evaluate(() => document.fonts.ready);
  mkdirSync(OUT, { recursive: true });
  await page.screenshot({ path: path.join(OUT, `${pageId}.png`), animations: 'disabled', caret: 'hide', fullPage });
}

/** Opens `url` with the clock frozen at that moment (the server's timestamps are real) and captures it. */
export async function shoot(page: Page, pageId: string, url: string, ready?: () => Promise<void>): Promise<void> {
  await page.clock.setFixedTime(new Date());
  await page.goto(url);
  await capture(page, pageId, ready);
}
