import { capture, expect, mockApi, test, type MockState } from '../mocks/api';
import { base } from '../mocks/base';
import { library, libraryState, mockCovers } from '../mocks/handlers/library';
import { settings } from '../mocks/handlers/settings';
import { title, titleState } from '../mocks/handlers/title';

/** Title detail pages (03-ui.md §5.4, §5.5) and the states each captures (§13.3). */
const PAGES: [path: string, pageId: string, heading: string, states: MockState[]][] = [
  ['/movies/1', 'title-movie', 'Le Voyage de Mireille', ['default', 'empty', 'error']],
  ['/series/21', 'title-series', 'Rue des Cerisiers Bleus', ['default', 'error']],
  ['/series/21/files/721', 'title-file', 'Rue des Cerisiers Bleus S02E01 · La Boulangère', ['default', 'error']],
];

for (const [path, pageId, heading, states] of PAGES) {
  test.describe(pageId, () => {
    for (const state of states) {
      test(state, async ({ page }) => {
        const api = await mockApi(page, [[title, state], library, base]);
        await mockCovers(page, api);
        await page.goto(path);
        await expect(page.locator(`[data-page-id="${pageId}"]`)).toBeVisible();
        if (state === 'error') {
          await expect(page.getByTestId('error-state')).toBeVisible();
        } else {
          await expect(page.getByRole('heading', { level: 1, name: heading })).toBeVisible();
          // The header meta line centres its items, so the " · " separators sit mid-line, not low like full stops.
          const meta = page.getByTestId('title-meta');
          if (await meta.count()) {
            const centres = await meta.evaluate((el) => [...el.children].map((c) => { const r = c.getBoundingClientRect(); return r.top + r.height / 2; }));
            expect(Math.max(...centres) - Math.min(...centres)).toBeLessThanOrEqual(1);
          }
        }
        await capture(page, pageId, state);
        if (state !== 'error') await capture(page, pageId, state, { fullPage: true, axe: false });
      });
    }
  });
}

test('not found: a removed movie says so and links back', async ({ page }, info) => {
  test.skip(info.project.name !== 'desktop-dark', 'behaviour, one project is enough');
  await mockApi(page, [title, library, base]);
  await page.goto('/movies/999');
  await expect(page.getByText('This movie is no longer in the library')).toBeVisible();
  await page.getByRole('link', { name: 'Back to Movies' }).click();
  await expect(page).toHaveURL('/movies');
});

test('acceptance 4 (lesson1): title detail shows why a track was rejected and the source chain', async ({ page }) => {
  await mockApi(page, [title, library, base]);
  await page.goto('/movies/1');
  const tracks = page.getByRole('region', { name: 'Tracks' });
  await expect(tracks.getByText('Rejected').first()).toBeVisible();
  await expect(tracks.getByText('Marked as forced in the file')).toBeVisible();
  await expect(tracks.getByText('Title contains "Forced"')).toBeVisible();
  await expect(tracks.getByText(/^Provisional/).first()).toBeVisible(); // issue 97: embedded verdicts of the preview
  await expect(tracks.getByText(/^Provisional: only some checks could run/)).toBeVisible(); // the hint is a visible line, not a hover tooltip
  const chain = page.getByTestId('source-chain');
  await expect(chain).toContainText('Primary: Embedded subtitles');
  await expect(chain).toContainText('Fallback: Subtitle file');
  await expect(chain).toContainText('Skipped Bazarr: no Bazarr connection');
  await tracks.scrollIntoViewIfNeeded();
  await capture(page, 'title-movie', 'tracks', { axe: false });
});

test('acceptance 5: Generate, Regenerate and Change source send the documented requests', async ({ page }, info) => {
  test.skip(info.project.name !== 'desktop-dark', 'behaviour, one project is enough');
  const api = await mockApi(page, [title, library, base]);
  await page.goto('/movies/1');
  const sent = () => libraryState(api).sent;

  await page.getByRole('button', { name: 'Generate', exact: true }).click();
  let dialog = page.getByRole('dialog', { name: 'Generate: Le Voyage de Mireille' });
  await expect(dialog.getByText('Estimate unavailable.')).toBeVisible();
  await capture(page, 'title-movie', 'generate-dialog'); // before any toast appears
  await dialog.getByRole('button', { name: 'Generate' }).click();
  await expect(page.getByText('1 job queued')).toBeVisible();
  expect(sent().at(-1)).toMatchObject({ path: '/api/v1/library/generate', body: { movieIds: [1], onlyMissing: true, regenerate: false } });

  await page.getByRole('button', { name: 'Regenerate', exact: true }).click();
  dialog = page.getByRole('dialog', { name: 'Regenerate: Le Voyage de Mireille' });
  await expect(dialog.getByRole('switch', { name: /Replace existing outputs/ })).toBeChecked();
  await dialog.getByRole('button', { name: 'Regenerate' }).click();
  await expect.poll(() => sent().at(-1)?.body).toMatchObject({ movieIds: [1], regenerate: true });

  await page.getByRole('button', { name: 'Change source' }).click();
  dialog = page.getByRole('dialog', { name: 'Change source: Le Voyage de Mireille' });
  await dialog.getByRole('combobox', { name: 'Source' }).click();
  await page.getByRole('option', { name: 'Subtitle file' }).click();
  await dialog.getByRole('combobox', { name: 'Track' }).click();
  await page.getByRole('option', { name: 'Sidecar · fr.srt' }).click();
  await dialog.getByRole('button', { name: 'Generate with this source' }).click();
  await expect.poll(() => sent().at(-1)?.path).toBe('/api/v1/generate');
  expect(sent().at(-1)?.body).toMatchObject({
    videoPaths: ['/media/movies/Le Voyage de Mireille (2021)/Le Voyage de Mireille (2021).mkv'],
    source: 'sidecar',
    track: { origin: 'sidecar', path: '/media/movies/Le Voyage de Mireille (2021)/Le Voyage de Mireille (2021).fr.srt' },
  });
});

test('acceptance 6: Change layout stores the override and re-renders the current cue set', async ({ page }, info) => {
  test.skip(info.project.name !== 'desktop-dark', 'behaviour, one project is enough');
  const api = await mockApi(page, [title, library, base]);
  await page.goto('/movies/1');
  await page.getByRole('button', { name: 'Change layout' }).click();
  const dialog = page.getByRole('dialog', { name: 'Change layout' });
  await dialog.getByRole('radio', { name: /Inline and columns/ }).check();
  await capture(page, 'title-movie', 'change-layout');
  await dialog.getByRole('button', { name: 'Save and re-render' }).click();
  await expect(page.getByText('Re-render queued')).toBeVisible();
  expect(libraryState(api).sent.find((r) => r.path === '/api/v1/movies/1')?.body).toEqual({ layoutOverride: 'both' });
  expect(titleState(api).renders).toEqual([{ cueSetId: 12, body: { layout: 'both' } }]);
});

test('re-probe, delete output and edit overrides', async ({ page }, info) => {
  test.skip(info.project.name !== 'desktop-dark', 'behaviour, one project is enough');
  // settings: the Overrides modal reads the global source order (PR-18).
  const api = await mockApi(page, [[title, 'empty'], library, settings, base]);
  await page.goto('/movies/1');
  await expect(page.getByText('Not probed yet. Re-probe to read the tracks and judge them.')).toBeVisible();
  await page.getByRole('button', { name: 'Re-probe' }).first().click();
  await expect(page.getByText('Marked as forced in the file')).toBeVisible();
  expect(titleState(api).probes).toHaveLength(1);

  await page.getByRole('button', { name: 'Edit overrides' }).click();
  const dialog = page.getByRole('dialog', { name: /Overrides/ });
  await dialog.getByRole('combobox', { name: 'Language to learn' }).fill('Spanish');
  await page.getByRole('option', { name: 'Spanish (es)' }).click();
  await dialog.getByRole('button', { name: 'Save' }).click();
  await expect(dialog).toBeHidden();
  expect(libraryState(api).sent.at(-1)?.body).toEqual({ languageOverride: 'es', layoutOverride: 'column', sourcePriorityOverride: null });
  await expect(page.getByText('Learning Spanish')).toBeVisible();
});

test('outputs: deleting one asks first; the series page lists seasons and episodes', async ({ page }, info) => {
  test.skip(info.project.name !== 'desktop-dark', 'behaviour, one project is enough');
  await mockApi(page, [title, library, base]);
  await page.goto('/movies/1');
  const outputs = page.getByRole('region', { name: 'Outputs' });
  await outputs.getByRole('button', { name: /Delete Le Voyage de Mireille \(2021\)\.fr\.learn\.ass/ }).click();
  const confirm = page.getByRole('dialog', { name: 'Delete output' });
  await expect(confirm).toContainText('Le Voyage de Mireille (2021).fr.learn.ass');
  await confirm.getByRole('button', { name: 'Delete' }).click();
  await expect(page.getByText('Output deleted')).toBeVisible();

  await page.goto('/series/21');
  await expect(page.getByText('0 / 5 generated')).toBeVisible();
  await page.getByRole('button', { name: 'Expand all' }).click();
  await expect(page.getByRole('link', { name: 'Details of episode 1' }).first()).toBeVisible();
  // Each episode shows its own text track: S02E03 is forced-only (#134).
  const row = page.getByRole('row').filter({ has: page.getByRole('link', { name: 'Details of episode 3' }) });
  await expect(row.filter({ hasText: 'Forced only' })).toHaveCount(1);
  await page.goto('/series/21/files/721');
  await expect(page.getByTestId('file-badges')).toContainText('Full text track');
});

test('keyboard: the toolbar opens the generate dialog and Esc closes it', async ({ page }, info) => {
  test.skip(info.project.name !== 'desktop-dark', 'behaviour, one project is enough');
  await mockApi(page, [title, library, base]);
  await page.goto('/movies/1');
  await expect(page.getByTestId('source-chain')).toBeVisible();
  const generate = page.getByRole('button', { name: 'Generate', exact: true });
  for (let i = 0; i < 40 && !(await generate.evaluate((el) => el === document.activeElement)); i++) await page.keyboard.press('Tab');
  await expect(generate).toBeFocused();
  await page.keyboard.press('Enter');
  const dialog = page.getByRole('dialog', { name: 'Generate: Le Voyage de Mireille' });
  await expect(dialog).toBeVisible();
  await page.keyboard.press('Escape');
  await expect(dialog).toBeHidden();
  await expect(generate).toBeFocused();
});

// Capture only, in every project (the behaviour is asserted above in desktop-dark): each overlay
// of title detail, so the shared GenerateDialog and the full-screen modals below sm are reviewable.
test('overlays: generate, change source, change layout, overrides and delete output', async ({ page }) => {
  await mockApi(page, [title, library, settings, base]);
  await page.goto('/movies/1');
  await expect(page.getByTestId('source-chain')).toBeVisible();
  const overlay = async (open: () => Promise<void>, name: string | RegExp, state: string, prepare?: () => Promise<void>) => {
    await open();
    const dialog = page.getByRole('dialog', { name });
    await expect(dialog).toBeVisible();
    await prepare?.();
    // An open Mantine dropdown is a scroll area axe flags (as in filters-open): no axe there.
    await capture(page, 'title-movie', state, { axe: state !== 'overlay-change-source' });
    await dialog.getByRole('button', { name: /Cancel|Close/ }).first().click({ force: true });
    await expect(dialog).toBeHidden();
  };
  // Below sm the toolbar keeps the first actions and moves the rest into its "More" menu.
  const toolbar = (label: string) => async () => {
    const button = page.getByRole('toolbar').getByRole('button', { name: label, exact: true });
    if (await button.isVisible()) return button.click();
    await page.getByRole('toolbar').getByRole('button', { name: 'More' }).click();
    await page.getByRole('menuitem', { name: label }).click();
  };
  await overlay(toolbar('Generate'), 'Generate: Le Voyage de Mireille', 'overlay-generate', async () => {
    await expect(page.getByRole('dialog').getByText('Estimate unavailable.')).toBeVisible();
  });
  await overlay(toolbar('Change source'), 'Change source: Le Voyage de Mireille', 'overlay-change-source', async () => {
    await page.getByRole('dialog').getByRole('combobox', { name: 'Track' }).click();
    await expect(page.getByRole('option', { name: 'Sidecar · fr.srt' })).toBeVisible();
    // Mantine first shows the dropdown at the position it computed while the modal was opening
    // (before the select reached full width) and moves it on the next update: wait for it to settle.
    await expect.poll(() => page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth)).toBeLessThanOrEqual(0);
    // Below sm the selects stack and span the full-screen body instead of half of it.
    const width = page.viewportSize()!.width;
    if (width < 768) expect((await page.getByRole('dialog').getByRole('combobox', { name: 'Track' }).boundingBox())!.width).toBeGreaterThan(width * 0.8);
  });
  await overlay(toolbar('Change layout'), 'Change layout', 'overlay-change-layout');
  await overlay(toolbar('Edit overrides'), /Overrides/, 'overlay-overrides');
  const outputs = page.getByRole('region', { name: 'Outputs' });
  await overlay(() => outputs.getByRole('button', { name: /Delete Le Voyage de Mireille \(2021\)\.fr\.learn\.ass/ }).click(), 'Delete output', 'overlay-delete-output');
});
