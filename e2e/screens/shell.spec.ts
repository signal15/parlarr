import { capture, expect, mockApi, test } from '../mocks/api';
import { API_KEY, base, shellState } from '../mocks/base';
import { activity } from '../mocks/handlers/activity';
import { recommendationsMocks } from '../mocks/handlers/recommendations';
import { system } from '../mocks/handlers/system';

/**
 * Every page of the route map (03-ui.md §2) with its page id; PR-04 ships placeholders. Built pages
 * have their own specs (Activity: activity.spec.ts; Settings tabs: settings.spec.ts; Library and
 * title detail: library.spec.ts, title.spec.ts; cue review: review.spec.ts).
 */
const PAGES: [path: string, pageId: string][] = [
  ['/recommendations', 'recommendations'],
  ['/recommendations/add', 'recommendations-add'],
  ['/recommendations/rules', 'recommendations-rules'],
  ['/system/status', 'system-status'],
  ['/system/tasks', 'system-tasks'],
  ['/system/logs', 'system-logs'],
  ['/system/backup', 'system-backup'],
  ['/system/updates', 'system-updates'],
];

const SIDEBAR_GROUPS: [group: string, items: string[]][] = [
  ['Library', ['Movies', 'Series']],
  ['Recommendations', ['Recommended', 'Add manually', 'Rules']],
  ['Activity', ['Queue', 'History', 'Failed', 'Blocklist', 'Costs']],
  [
    'Settings',
    ['General', 'Languages', 'Media Management', 'Sources', 'Transcription', 'Translation', 'Transliteration', 'Output & Style', 'Connect', 'UI'],
  ],
  ['System', ['Status', 'Tasks', 'Logs', 'Backup', 'Updates']],
];

test.describe('every route renders inside the shell', () => {
  for (const [path, pageId] of PAGES) {
    test(`${pageId} (${path})`, async ({ page }, info) => {
      await mockApi(page, [activity, base, system, recommendationsMocks]);
      await page.goto(path);
      await expect(page.locator(`[data-page-id="${pageId}"]`)).toBeVisible();
      await expect(page.getByRole('heading', { level: 1 })).toBeVisible();
      if (!info.project.use.isMobile && !/\/\d/.test(path)) {
        await expect(page.getByRole('navigation', { name: 'Main' }).locator('[aria-current="page"]')).toHaveAttribute('href', path);
      }
      await expect(page).toHaveTitle(/· Parlarr$/);
      await capture(page, pageId, 'default');
    });
  }
});

test('redirects: / → movies, section roots → first page', async ({ page }) => {
  await mockApi(page, [activity, base]);
  for (const [from, to] of [
    ['/', '/movies'],
    ['/activity', '/activity/queue'],
    ['/settings', '/settings/general'],
    ['/system', '/system/status'],
  ]) {
    await page.goto(from);
    await expect(page).toHaveURL(to);
  }
});

test('unknown path shows the 404 page with the path and a way back', async ({ page }) => {
  await mockApi(page, [base]);
  await page.goto('/no/such/page');
  await expect(page.locator('[data-page-id="not-found"]')).toBeVisible();
  await expect(page.getByText('/no/such/page')).toBeVisible();
  await capture(page, 'not-found', 'default');
  await page.getByRole('link', { name: 'Go to Movies' }).click();
  await expect(page).toHaveURL('/movies');
});

test('boot error shows the API message, request id and Retry', async ({ page }) => {
  const api = await mockApi(page, [base]);
  shellState(api).bootError = true;
  await page.goto('/movies');
  await expect(page.getByTestId('error-state')).toContainText('e2e0f00dcafe');
  await capture(page, 'shell', 'error');
  shellState(api).bootError = false;
  await page.getByRole('button', { name: 'Retry' }).click();
  await expect(page.locator('[data-page-id="library-movies"]')).toBeVisible();
});

test('theme toggle applies at once, saves ui.theme and survives a reload', async ({ page, theme }) => {
  const api = await mockApi(page, [base]);
  const other = theme === 'dark' ? 'light' : 'dark';
  await page.goto('/movies');
  const html = page.locator('html');
  await expect(html).toHaveAttribute('data-mantine-color-scheme', theme);
  const saved = page.waitForRequest((r) => r.method() === 'PUT' && r.url().endsWith('/api/v1/settings/ui'));
  await page.getByRole('button', { name: `Switch to ${other} theme` }).click();
  await expect(html).toHaveAttribute('data-mantine-color-scheme', other);
  expect((await saved).postDataJSON()).toMatchObject({ theme: other, timeFormat: '24h' });
  expect(shellState(api).ui.theme).toBe(other);
  await page.reload();
  await expect(page.locator('[data-page-id="library-movies"]')).toBeVisible();
  await expect(html).toHaveAttribute('data-mantine-color-scheme', other);
});

test('every API request carries X-Api-Key from initialize.json', async ({ page }) => {
  const api = await mockApi(page, [activity, base]);
  await page.goto('/activity/queue');
  await expect(page.locator('[data-page-id="activity-queue"]')).toBeVisible();
  await page.waitForLoadState('networkidle');
  const keyed = api.requests.filter((r) => new URL(r.url()).pathname.startsWith('/api/v1/') && !r.url().includes('/setup/'));
  expect(keyed.length).toBeGreaterThan(2);
  for (const request of keyed) expect(request.headers()['x-api-key'], request.url()).toBe(API_KEY);
});

test('no session: initialize.json 401 goes to the login page with returnUrl', async ({ page }) => {
  const api = await mockApi(page, [base]);
  shellState(api).authenticated = false;
  await page.goto('/system/logs?level=error');
  await expect(page).toHaveURL(`/login?returnUrl=${encodeURIComponent('/system/logs?level=error')}`);
  await expect(page.locator('[data-page-id="login"]')).toBeVisible();
});

test('fresh instance: every page redirects to the setup account step', async ({ page }) => {
  const api = await mockApi(page, [base]);
  shellState(api).setupRequired = true;
  shellState(api).wizardCompleted = false;
  await page.goto('/settings/general');
  await expect(page).toHaveURL('/setup/account');
});

test('sidebar badges: queue count and health issues', async ({ page }, info) => {
  test.skip(!!info.project.use.isMobile, 'sidebar is a drawer on mobile');
  const api = await mockApi(page, [activity, base]);
  shellState(api).health = [{ source: 'ffmpeg', type: 'error', message: 'libass missing' }];
  await page.goto('/activity/queue');
  const nav = page.getByRole('navigation', { name: 'Main' });
  await expect(nav.getByRole('link', { name: 'Queue 6' })).toBeVisible();
  await nav.getByRole('button', { name: 'System' }).click();
  await expect(nav.getByRole('link', { name: 'Status 1' })).toBeVisible();
  await expect(nav.getByText('Version 0.1.0')).toBeVisible();
  // Outside Activity and System both groups are collapsed: the counts move to the group headers.
  await page.goto('/movies');
  await expect(nav.getByRole('button', { name: 'Activity 6' })).toHaveAttribute('aria-expanded', 'false');
  await expect(nav.getByRole('button', { name: 'System 1' })).toHaveAttribute('aria-expanded', 'false');
  await capture(page, 'shell', 'badges');
});

test('keyboard: skip link first, every sidebar item reachable with a visible focus ring', async ({ page }, info) => {
  test.skip(!!info.project.use.isMobile, 'keyboard walk runs on desktop; mobile uses the drawer');
  await mockApi(page, [activity, base, recommendationsMocks]);
  await page.goto('/movies');
  await expect(page.locator('[data-page-id="library-movies"]')).toBeVisible();

  await page.keyboard.press('Tab');
  await expect(page.getByRole('link', { name: 'Skip to content' })).toBeFocused();

  const focused = () =>
    page.evaluate(() => {
      const el = document.activeElement as HTMLElement;
      const style = getComputedStyle(el);
      return { text: el.innerText.trim(), tag: el.tagName, ring: style.outlineStyle !== 'none' && parseFloat(style.outlineWidth) >= 2 };
    });
  const nav = page.getByRole('navigation', { name: 'Main' });

  for (const [group, items] of SIDEBAR_GROUPS) {
    // Reach the group header by Tab, open it with Enter (navigates to its first page).
    for (let i = 0; i < 60 && !(await nav.getByRole('button', { name: group }).evaluate((el) => el === document.activeElement)); i++) {
      await page.keyboard.press('Tab');
    }
    const header = await focused();
    expect(header.ring, `${group} focus ring`).toBe(true);
    if ((await nav.getByRole('button', { name: group }).getAttribute('aria-expanded')) !== 'true') {
      await page.keyboard.press('Enter');
      // The route change moves focus to the new page's h1; wait for it before refocusing below.
      await expect(page.getByRole('heading', { level: 1 })).toBeFocused();
    }
    await expect(nav.getByRole('button', { name: group })).toHaveAttribute('aria-expanded', 'true');
    // Walk into the group: focus is on the header or (after navigation) on the page heading.
    await nav.getByRole('button', { name: group }).focus();
    const seen: string[] = [];
    for (let i = 0; i < items.length; i++) {
      await page.keyboard.press('Tab');
      const item = await focused();
      expect(item.ring, `${item.text} focus ring`).toBe(true);
      seen.push(item.text.replace(/\s+\d+$/, ''));
    }
    expect(seen).toEqual(items);
  }
  // The ring on the focused sidebar row must be drawn whole (the scroll viewport clips outside it).
  // Focus is on the last System item; walk back to the active one (Status).
  for (let i = 0; i < 4; i++) await page.keyboard.press('Shift+Tab');
  const status = nav.getByRole('link', { name: 'Status' });
  await expect(status).toBeFocused();
  // Polled: the 0.01 ms reduced-motion transition is still running right after the key press.
  await expect.poll(() => status.evaluate((el) => getComputedStyle(el).outlineOffset)).toBe('-2px');
  await capture(page, 'shell', 'keyboard-focus');
});

test('donate: pinned below the scrolling navigation, keyboard reachable, opens PayPal in a new tab (#210, #94)', async ({ page }, info) => {
  const mobile = !!info.project.use.isMobile;
  await mockApi(page, [base]);
  // A short viewport, so the navigation has to scroll above the footer.
  await page.setViewportSize(mobile ? { width: 390, height: 480 } : { width: 1440, height: 360 });
  await page.goto('/movies');
  await expect(page.locator('[data-page-id="library-movies"]')).toBeVisible();
  if (mobile) await page.getByRole('button', { name: 'Open navigation' }).click();
  const nav = page.getByRole('navigation', { name: 'Main' });
  const donate = nav.getByRole('link', { name: 'Donate with PayPal (opens in a new tab)' });
  await expect(donate).toBeInViewport({ ratio: 1 });
  await expect(donate).toHaveText('Donate');
  await expect(donate).toHaveAttribute('href', 'https://www.paypal.com/donate/?hosted_button_id=MSQPHLCM9CEUJ');
  await expect(donate).toHaveAttribute('target', '_blank');
  await expect(donate).toHaveAttribute('rel', 'noopener noreferrer');

  // The navigation scrolls; its last row, scrolled into view, is not covered by the footer.
  expect(await nav.locator('.mantine-ScrollArea-viewport').evaluate((el) => el.scrollHeight > el.clientHeight), 'navigation scrolls').toBe(true);
  const last = nav.getByRole('button', { name: 'System' });
  await last.scrollIntoViewIfNeeded();
  await expect(last).toBeInViewport({ ratio: 1 });
  const uncovered = await last.evaluate((el) => {
    const r = el.getBoundingClientRect();
    return el.contains(document.elementFromPoint(r.x + r.width / 2, r.bottom - 2));
  });
  expect(uncovered, 'last nav row is not covered').toBe(true);
  const below = await donate.evaluate((el) => {
    const list = el.closest('nav')?.querySelector('.mantine-ScrollArea-root')?.getBoundingClientRect();
    return !!list && el.getBoundingClientRect().top >= list.bottom - 1;
  });
  expect(below, 'Donate sits below the navigation').toBe(true);

  // The heart and the label line up with the nav icon and label column above.
  const columns = async (row: typeof donate) =>
    row.evaluate((el) => {
      const icon = el.querySelector('svg')!.getBoundingClientRect();
      return { icon: icon.x + icon.width / 2, label: el.querySelector('span')!.getBoundingClientRect().x };
    });
  const [d, n] = [await columns(donate), await columns(last)];
  expect(Math.abs(d.icon - n.icon), 'heart centred under the nav icons').toBeLessThanOrEqual(0.5);
  expect(Math.abs(d.label - n.label), 'label starts at the nav label column').toBeLessThanOrEqual(0.5);

  // Tab order: the last nav row, then (on mobile) Log out, then Donate, with the ring drawn inside the row.
  await last.focus();
  await page.keyboard.press('Tab');
  if (mobile) {
    await expect(nav.getByRole('link', { name: 'Log out' })).toBeFocused();
    await page.keyboard.press('Tab');
  }
  await expect(donate).toBeFocused();
  await expect.poll(() => donate.evaluate((el) => getComputedStyle(el).outlineOffset)).toBe('-2px');
  expect(await donate.evaluate((el) => getComputedStyle(el).outlineStyle)).toBe('solid');
  await capture(page, 'shell', 'donate-focus');

  await page.context().route('https://www.paypal.com/**', (route) => route.fulfill({ contentType: 'text/html', body: '<title>PayPal</title>' }));
  const popup = page.waitForEvent('popup');
  await page.keyboard.press('Enter');
  const tab = await popup;
  expect(tab.url()).toBe('https://www.paypal.com/donate/?hosted_button_id=MSQPHLCM9CEUJ');
  await tab.close();
  await expect(page).toHaveURL('/movies');
});

test('source code: a link next to the version opens the repository in a new tab (#112)', async ({ page }, info) => {
  const mobile = !!info.project.use.isMobile;
  await mockApi(page, [base]);
  await page.goto('/movies');
  await expect(page.locator('[data-page-id="library-movies"]')).toBeVisible();
  if (mobile) await page.getByRole('button', { name: 'Open navigation' }).click();
  const nav = page.getByRole('navigation', { name: 'Main' });
  const version = nav.getByText('Version 0.1.0');
  const source = nav.getByRole('link', { name: 'Source code (opens in a new tab)' });
  await expect(source).toBeInViewport({ ratio: 1 });
  await expect(source).toHaveText('Source code');
  await expect(source).toHaveAttribute('href', 'https://github.com/signal15/parlarr');
  await expect(source).toHaveAttribute('target', '_blank');
  await expect(source).toHaveAttribute('rel', 'noopener noreferrer');
  // On the version's row, after it; a 40 px touch target below `sm` (03-ui.md §12).
  const [v, s] = [(await version.boundingBox())!, (await source.boundingBox())!];
  expect(Math.abs(v.y + v.height / 2 - (s.y + s.height / 2)), 'same row as the version').toBeLessThanOrEqual(1);
  expect(s.x, 'after the version').toBeGreaterThan(v.x + v.width);
  if (mobile) expect(s.height, 'touch target').toBeGreaterThanOrEqual(40);
  await capture(page, 'shell', 'source-link');
});

test('search: "/" focuses it and the list rows hand over the term', async ({ page }, info) => {
  await mockApi(page, [base]);
  await page.goto('/movies');
  await expect(page.locator('[data-page-id="library-movies"]')).toBeVisible();
  if (info.project.use.isMobile) {
    await page.getByRole('button', { name: 'Search' }).click();
  } else {
    await page.keyboard.press('/');
  }
  const box = page.getByRole('textbox', { name: 'Search the library' });
  await expect(box).toBeFocused();
  await box.fill('lighthouse');
  await expect(page.getByRole('option', { name: 'Search movies for “lighthouse”' })).toBeVisible();
  await expect(page.getByRole('option', { name: /The Quiet Lighthouse/ })).toBeVisible(); // GET /library/search (PR-16)
  await capture(page, 'shell', 'search-open');
  await page.keyboard.press('ArrowDown');
  await page.keyboard.press('ArrowDown');
  await page.keyboard.press('ArrowDown');
  await page.keyboard.press('Enter');
  await expect(page).toHaveURL('/series?search=lighthouse');
});

test('mobile: the sidebar opens as a drawer and closes on navigation', async ({ page }, info) => {
  test.skip(!info.project.use.isMobile, 'mobile only');
  await mockApi(page, [base]);
  await page.goto('/movies');
  await page.getByRole('button', { name: 'Open navigation' }).click();
  const nav = page.getByRole('navigation', { name: 'Main' });
  await expect(nav.getByRole('link', { name: 'Series' })).toBeVisible();
  await expect(nav.getByRole('link', { name: 'Log out' })).toBeVisible();
  await capture(page, 'shell', 'sidebar-open');
  await nav.getByRole('link', { name: 'Series' }).click();
  await expect(page).toHaveURL('/series');
  await expect(nav).not.toBeInViewport();
});

test('job drawer: ?job=<id> opens it on any page and Esc closes it', async ({ page }) => {
  await mockApi(page, [activity, base]);
  await page.goto('/activity/history?job=91');
  await expect(page.getByRole('dialog', { name: 'Rue des Cerisiers Bleus S01E03' })).toBeVisible();
  await capture(page, 'shell', 'drawer-open');
  await page.keyboard.press('Escape');
  await expect(page).toHaveURL('/activity/history');
  await expect(page.getByRole('dialog')).toHaveCount(0);
});

test('live: system.shutdown shows the restart banner', async ({ page }) => {
  const api = await mockApi(page, [base]);
  await page.goto('/movies');
  await expect(page.locator('[data-page-id="library-movies"]')).toBeVisible();
  await page.waitForLoadState('networkidle');
  api.push('system.shutdown', { restart: true });
  await expect(page.getByText('Parlarr is restarting…')).toBeVisible();
  await capture(page, 'shell', 'restarting');
});

test('works under a URL base: assets, API and WebSocket stay below it', async ({ page }, info) => {
  test.skip(info.project.name !== 'desktop-dark', 'one project is enough');
  const api = await mockApi(page, [base], { urlBase: '/parlarr' });
  await page.goto('/parlarr/settings');
  await expect(page).toHaveURL('/parlarr/settings/general');
  await expect(page.locator('[data-page-id="settings-general"]')).toBeVisible();
  await expect.poll(() => api.socketUrls).toEqual([expect.stringContaining(`/parlarr/api/v1/ws?apikey=${API_KEY}`)]);
  await page.waitForLoadState('networkidle');
  expect(api.requests.length).toBeGreaterThan(2);
  for (const request of api.requests) expect(new URL(request.url()).pathname).toMatch(/^\/parlarr\//);
  await page.getByRole('navigation', { name: 'Main' }).getByRole('link', { name: 'Languages' }).click();
  await expect(page).toHaveURL('/parlarr/settings/languages');
  await capture(page, 'shell', 'url-base');
});
