import { readFile } from 'node:fs/promises';
import path from 'node:path';
import { expect, test } from '@playwright/test';

/**
 * The landing page in website/ (issue #122): its header nav keeps all five links on one row,
 * without horizontal scrolling, from a 320 px phone to a desktop. The page is served from the
 * source folder on a made-up origin, so no server is needed. The layout does not depend on the
 * colour scheme, so one project runs it.
 */
const SITE = path.resolve(__dirname, '..', '..', 'website');
const TYPES: Record<string, string> = {
  '.html': 'text/html', '.css': 'text/css', '.js': 'text/javascript', '.woff2': 'font/woff2', '.svg': 'image/svg+xml',
};

test('landing page header nav fits one row', async ({ page }, info) => {
  test.skip(info.project.name !== 'desktop-dark', 'layout only: one project is enough');
  await page.route('http://site.test/**', async (route) => {
    const file = new URL(route.request().url()).pathname.replace(/\/$/, '/index.html');
    const body = await readFile(path.join(SITE, file)).catch(() => null);
    await (body ? route.fulfill({ body, contentType: TYPES[path.extname(file)] }) : route.fulfill({ status: 404 }));
  });
  for (const width of [320, 360, 390, 761, 768, 800, 1024, 1440]) {
    await page.setViewportSize({ width, height: 800 });
    await page.goto('http://site.test/');
    const layout = await page.evaluate(async () => {
      await document.fonts.ready;
      const items = [...document.querySelectorAll('.nav li')];
      return {
        links: items.length,
        rows: new Set(items.map((item) => Math.round(item.getBoundingClientRect().top))).size,
        overflow: document.documentElement.scrollWidth > innerWidth,
      };
    });
    expect(layout, `${width} px`).toEqual({ links: 5, rows: 1, overflow: false });
  }
});
