import { capture, expect, mockApi, test, type MockState } from '../mocks/api';
import { base } from '../mocks/base';
import { review, reviewState } from '../mocks/handlers/review';
import { library, mockCovers } from '../mocks/handlers/library';
import { title } from '../mocks/handlers/title';

/** Cue review editor `/cuesets/:id/review` (03-ui.md §5.6) and the states it captures (§13.3). */
const URL = '/cuesets/12/review';
const behaviour = (name: string) => test.skip(name !== 'desktop-dark', 'behaviour, one project is enough');

for (const state of ['default', 'empty', 'error', 'loading'] as MockState[]) {
  test(`review ${state}`, async ({ page }) => {
    await mockApi(page, [[review, state], base]);
    await page.goto(URL);
    await expect(page.locator('[data-page-id="review"]')).toBeVisible();
    if (state === 'default') await expect(page.getByRole('article', { name: 'Cue #14' })).toBeVisible();
    if (state === 'empty') await expect(page.getByText('No cues need review')).toBeVisible();
    if (state === 'error') await expect(page.getByTestId('error-state')).toBeVisible();
    await capture(page, 'review', state);
    if (state === 'default') await capture(page, 'review', state, { fullPage: true, axe: false });
  });
}

// Unspaced tokens edited directly with pinyin inputs, and a right-to-left chip row (Arabic).
for (const [state, id, first] of [
  ['translit', 13, 5],
  ['rtl', 14, 6],
] as const) {
  test(`review ${state}`, async ({ page }) => {
    await mockApi(page, [review, base]);
    await page.goto(`/cuesets/${id}/review`);
    const card = page.getByRole('article', { name: `Cue #${first}` });
    await expect(card.getByRole('textbox', { name: /^Transliteration of token 1/ })).toBeVisible();
    if (state === 'translit') await expect(card.getByRole('textbox', { name: 'Tokens', exact: true })).toHaveValue('你 今天 去 哪儿 ？');
    if (state === 'rtl') await expect(card.getByRole('list', { name: 'Tokens' })).toHaveAttribute('dir', 'rtl');
    await capture(page, 'review', state);
  });
}

test('review all cues', async ({ page }) => {
  await mockApi(page, [review, base]);
  await page.goto(URL);
  await page.getByRole('toolbar').getByText('All', { exact: true }).click();
  await expect(page.getByRole('article', { name: 'Cue #3', exact: true })).toBeVisible();
  await expect(page).toHaveURL(/filter=all/);
  await capture(page, 'review', 'all');
});

test('lesson4: editor shows original and fixed source text', async ({ page }) => {
  await mockApi(page, [review, base]);
  await page.goto(URL);
  const card = page.getByRole('article', { name: 'Cue #37' });
  const subtitle = card.getByRole('region', { name: 'Subtitle' });
  await expect(subtitle.locator('del')).toHaveText(['removed:ou', 'removed:passer']);
  await expect(subtitle.locator('ins')).toHaveText(['added:où', 'added:passé']);
  await expect(card.getByLabel('Source text')).toHaveValue('Je sais pas où il est passé');
  await expect(card.getByText('"passer" corrected to "passé"')).toBeVisible();
  await card.scrollIntoViewIfNeeded();
  await capture(page, 'review', 'source-fixed', { axe: false });
});

test('acceptance 1 and 3: save an edit, then re-render the outputs', async ({ page }, info) => {
  behaviour(info.project.name);
  const api = await mockApi(page, [review, base]);
  await page.goto(URL);
  await expect(page.getByTestId('out-of-date')).toBeVisible();
  const card = page.getByRole('article', { name: 'Cue #14' });
  await card.getByLabel('Natural translation').fill('You coming with us tonight?');
  await expect(card.getByText('Unsaved')).toBeVisible();
  await card.getByRole('button', { name: 'Save' }).click();
  await expect(card.getByText('Edited')).toBeVisible();
  await expect(card.getByText('Low confidence')).toHaveCount(0);
  expect(reviewState(api).puts.at(-1)).toMatchObject({ index: 14, body: { natural: 'You coming with us tonight?' } });
  // The saved cue stays on the page although it left the review filter.
  await expect(page.getByTestId('review-counters')).toHaveText('4 flagged · 2 edited');
  await page.getByLabel('Layout').first().click();
  await page.getByRole('option', { name: 'Inline and columns' }).click();
  await page.getByRole('button', { name: 'Re-render' }).click();
  await expect(page.getByText('Re-render queued')).toBeVisible();
  expect(reviewState(api).renders).toEqual([{ layout: 'both' }]);
});

test('lesson6: a gloss pointing at a missing token is refused on its field', async ({ page }) => {
  await mockApi(page, [review, base]);
  await page.goto(URL);
  const card = page.getByRole('article', { name: 'Cue #52' });
  await card.getByLabel('Source text').fill("C'est pas grave , on prendra");
  // The two removed words take their glosses' token links with them.
  await expect(card.getByText('Pick the token this gloss translates')).toHaveCount(2);
  await expect(card.getByRole('button', { name: 'Save' })).toBeDisabled();
  await card.scrollIntoViewIfNeeded();
  await capture(page, 'review', 'validation', { axe: false });
});

test('keyboard: j / k between cards, Ctrl+Enter saves, Esc reverts', async ({ page }, info) => {
  behaviour(info.project.name);
  const api = await mockApi(page, [review, base]);
  await page.goto(URL);
  await expect(page.getByRole('article', { name: 'Cue #14' })).toBeVisible();
  await page.keyboard.press('j');
  await expect(page.getByRole('article', { name: 'Cue #14' })).toBeFocused();
  await page.keyboard.press('j');
  const second = page.getByRole('article', { name: 'Cue #37' });
  await expect(second).toBeFocused();
  await capture(page, 'review', 'keyboard', { axe: false });
  const natural = second.getByLabel('Natural translation');
  await natural.fill('No idea where he went');
  await page.keyboard.press('Escape');
  await expect(natural).toHaveValue("I don't know where he went");
  await natural.fill('No idea where he went');
  await page.keyboard.press('Control+Enter');
  await expect(second.getByText('Edited')).toBeVisible();
  expect(reviewState(api).puts.map((p) => p.index)).toEqual([37]);
});

// Every project: the guard dialog is a screen of its own, and the race of #149 showed on several.
test('title detail opens the editor and Back returns; unsaved edits ask first', async ({ page }) => {
  const api = await mockApi(page, [review, title, library, base]);
  await mockCovers(page, api);
  await page.goto('/movies/1');
  await page.getByRole('link', { name: 'Review 23 flagged cues' }).click();
  await expect(page).toHaveURL(URL);
  // Filter changes replace the history entry, so Back still returns to the title.
  await page.getByRole('toolbar').getByText('All', { exact: true }).click();
  await expect(page).toHaveURL(/filter=all/);
  // Wait for the "All" view itself: until it loads, the flagged view's cards are still on screen,
  // and an edit typed into one of them is lost when the fresh cards replace it.
  await expect(page.getByRole('article', { name: 'Cue #3', exact: true })).toBeVisible();
  await page.getByRole('article', { name: 'Cue #14' }).getByLabel('Natural translation').fill('Coming tonight?');
  // The card arms the guard from its change handler; the page then shows that it is armed.
  await expect(page.locator('[data-guard-armed]')).toHaveCount(1);
  await page.getByRole('button', { name: 'Back to title' }).click();
  await expect(page.getByRole('dialog', { name: 'Discard unsaved cue edits?' })).toBeVisible();
  await capture(page, 'review', 'unsaved', { axe: false });
  await page.getByRole('button', { name: 'Discard edits' }).click();
  await expect(page).toHaveURL('/movies/1');
});
