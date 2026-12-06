import type { Page } from '@playwright/test';
import { capture, errorReply, expect, mockApi, test, type HandlerSet, type MockHandle } from '../mocks/api';
import { base } from '../mocks/base';
import { MOCK_LANGUAGES, settingsState } from '../mocks/fixtures/settings';
import { connections } from '../mocks/handlers/connections';
import { settings } from '../mocks/handlers/settings';

/** Settings → Transliteration (PR-23): line B per learning language and the live preview. */

const PAGE = 'settings-transliteration';

const LANGUAGES = [
  ...MOCK_LANGUAGES,
  { code: 'he', name: 'Hebrew', nativeName: 'עברית', iso639_2b: 'heb', iso639_3: 'heb', script: 'Hebrew', rtl: true, needsTransliteration: true },
  { code: 'hi', name: 'Hindi', nativeName: 'हिन्दी', iso639_2b: 'hin', iso639_3: 'hin', script: 'Devanagari', rtl: false, needsTransliteration: true },
  { code: 'th', name: 'Thai', nativeName: 'ไทย', iso639_2b: 'tha', iso639_3: 'tha', script: 'Thai', rtl: false, needsTransliteration: true },
  { code: 'el', name: 'Greek', nativeName: 'ελληνικά', iso639_2b: 'gre', iso639_3: 'ell', script: 'Greek', rtl: false, needsTransliteration: true },
];
const scheme = (id: string, name: string, description: string, language: string) => ({ id, name, description, languages: [language] });
const LLM = scheme('llm.default', 'LLM', 'The translation model romanises each token; no library cross-check.', '*');
const entry = (language: string, name: string, schemes: ReturnType<typeof scheme>[], missingExtra: string | null = null) => ({
  language,
  name,
  needsTransliteration: schemes.length > 0,
  available: schemes.length > 0 && schemes[0].id !== 'llm.default',
  missingExtra,
  defaultScheme: schemes[0]?.id ?? null,
  schemes,
});
const INDIC = ['IAST', 'ISO 15919', 'Harvard-Kyoto', 'ITRANS'];
const SCHEMES = [
  entry('ar', 'Arabic', [
    scheme('ar.ala_lc', 'ALA-LC', 'Library of Congress romanisation with macrons and dots (ṣabāḥ al-khayr).', 'ar'),
    scheme('ar.practical', 'Practical', 'Plain Latin letters for learners, sun letters assimilated (sabah al-khayr).', 'ar'),
  ]),
  entry('he', 'Hebrew', [
    scheme('he.sbl', 'SBL', 'SBL Handbook general-purpose style in modern pronunciation (boqer tov, ts, q).', 'he'),
    scheme('he.practical', 'Practical', 'Israeli everyday romanisation (boker tov, tz, k, no final h).', 'he'),
  ]),
  entry('ja', 'Japanese', [
    scheme('ja.hepburn', 'Hepburn', 'Modified Hepburn romanisation (Tōkyō, shinbun).', 'ja'),
    scheme('ja.kunrei', 'Kunrei-shiki', 'ISO 3602 romanisation (Tôkyô, sinbun).', 'ja'),
    scheme('ja.hiragana', 'Hiragana', 'Readings in hiragana instead of romaji.', 'ja'),
    scheme('ja.katakana', 'Katakana', 'Readings in katakana instead of romaji.', 'ja'),
  ]),
  entry(
    'hi',
    'Hindi',
    ['indic.iast', 'indic.iso15919', 'indic.hk', 'indic.itrans'].map((id, i) => scheme(id, INDIC[i], `${INDIC[i]} with Hindi schwa deletion (namaste, samajhnā).`, 'hi')),
  ),
  entry('th', 'Thai', [LLM], 'translit'),
  entry('el', 'Greek', [LLM]),
  entry('fr', 'French', []),
  entry('ko', 'Korean', [scheme('ko.rr', 'Revised Romanization', 'Revised Romanization by pronunciation (hangugeo).', 'ko')]),
  entry('ru', 'Russian', [scheme('cyrillic.bgn_pcgn', 'BGN/PCGN', 'English-friendly romanisation (zh, kh, ya).', 'ru')]),
];
const LEARNING = [
  { code: 'ar', transliteration: true, scheme: null },
  { code: 'ja', transliteration: true, scheme: 'ja.hepburn' },
  { code: 'hi', transliteration: true, scheme: 'indic.iso15919' },
  { code: 'th', transliteration: true, scheme: null },
  { code: 'he', transliteration: false, scheme: null },
  { code: 'fr', transliteration: true, scheme: null },
];
/** What the backend writes for the tab's sample lines (computed with the adapters). */
const AR = 'صباح الخير، أين المحطة؟';
const HI = 'नमस्ते, आप कैसे हैं?';
const LINES: Record<string, { text: string; tokens: string[]; translit: string[] }> = {
  'ar|ar.ala_lc': { text: AR, tokens: ['صباح', 'الخير،', 'أين', 'المحطة؟'], translit: ['ṣabāḥ', 'al-khayr,', 'ayna', 'al-maḥaṭṭah?'] },
  'ar|ar.practical': { text: AR, tokens: ['صباح', 'الخير،', 'أين', 'المحطة؟'], translit: ['sabah', 'al-khayr,', 'ayna', 'al-mahatta?'] },
  'ja|ja.hepburn': { text: 'こんにちは、駅はどこですか？', tokens: ['こんにちは', '、', '駅', 'は', 'どこ', 'です', 'か', '？'], translit: ['konnichiwa', ',', 'eki', 'wa', 'doko', 'desu', 'ka', '?'] },
  'hi|indic.iso15919': { text: HI, tokens: ['नमस्ते,', 'आप', 'कैसे', 'हैं?'], translit: ['namastē,', 'āp', 'kaisē', 'haiṁ?'] },
  'hi|indic.iast': { text: HI, tokens: ['नमस्ते,', 'आप', 'कैसे', 'हैं?'], translit: ['namaste,', 'āp', 'kaise', 'haiṃ?'] },
  'th|llm.default': { text: 'สวัสดีครับ ห้องน้ำอยู่ที่ไหน', tokens: ['สวัสดี', 'ครับ', 'ห้องน้ำ', 'อยู่', 'ที่ไหน'], translit: ['sawatdi', 'khrap', 'hongnam', 'yu', 'thinai'] },
  'he|he.sbl': { text: 'בוקר טוב, איפה התחנה?', tokens: ['בוקר', 'טוב,', 'איפה', 'התחנה?'], translit: ['boqer', 'tov,', 'eifo', 'hatakhanah?'] },
};

/** The richer languages, schemes and preview answers of this tab; listed before `settings`. */
const transliteration: HandlerSet = () => [
  { method: 'GET', path: '/api/v1/languages', reply: () => ({ body: LANGUAGES }) },
  { method: 'GET', path: '/api/v1/transliteration/schemes', reply: () => ({ body: SCHEMES }) },
  {
    method: 'POST',
    path: '/api/v1/transliteration/preview',
    reply: ({ body }) => {
      const request = body as { language: string; scheme: string; text: string };
      const known = LINES[`${request.language}|${request.scheme}`];
      if (known?.text === request.text) return { body: { tokens: known.tokens, translit: known.translit } };
      const tokens = request.text.split(/\s+/).filter(Boolean);
      return { body: { tokens, translit: tokens.map((token) => token.toLowerCase()) } };
    },
  },
];

const noModel: HandlerSet = () => [
  {
    method: 'POST',
    path: '/api/v1/transliteration/preview',
    reply: () => errorReply(409, 'provider_not_configured', 'The anthropic provider has no API key'),
  },
];

async function open(page: Page, { learning = LEARNING, extra = [] as HandlerSet[] } = {}): Promise<MockHandle> {
  const api = await mockApi(page, [...extra, transliteration, settings, connections, base]);
  const state = settingsState(api);
  state.values.languages = { ...state.values.languages, learningLanguages: learning };
  await page.goto('/settings/transliteration');
  await expect(page.locator(`[data-page-id="${PAGE}"]`)).toBeVisible();
  return api;
}

const previewBodies = (api: MockHandle) =>
  api.requests.filter((r) => r.url().endsWith('/api/v1/transliteration/preview')).map((r) => r.postDataJSON() as Record<string, unknown>);
const languagePuts = (api: MockHandle) => settingsState(api).puts.filter((p) => p.section === 'languages');

test('every learning language with its schemes, what writes line B, and the Arabic preview', async ({ page }) => {
  const api = await open(page);
  const block = page.getByTestId('translit-languages');
  await expect(block.getByText('Learning languages')).toBeVisible();
  await expect(page.getByTestId('translit-missing-extra')).toContainText('Thai: the translation model writes line B until the translit extra is installed.');
  const preview = page.getByTestId('translit-preview');
  await expect(preview).toContainText('ṣabāḥ');
  await expect(preview).toHaveAttribute('dir', 'rtl');
  expect(previewBodies(api)[0]).toMatchObject({ language: 'ar', scheme: 'ar.ala_lc', vocalized: 'صَبَاح الْخَيْر، أَيْنَ الْمَحَطَّة؟' });
  await capture(page, PAGE, 'languages');
  await capture(page, PAGE, 'languages', { fullPage: true, axe: false });
});

test('toggles and schemes save from the keyboard; the preview follows', async ({ page }) => {
  const api = await open(page);
  await expect(page.getByTestId('translit-preview')).toContainText('ṣabāḥ');
  const toggle = page.getByRole('switch', { name: 'Line B for Hebrew' });
  await toggle.focus();
  await page.keyboard.press('Space');
  await expect.poll(() => languagePuts(api).length).toBe(1);
  expect(languagePuts(api)[0].body.learningLanguages).toContainEqual({ code: 'he', transliteration: true, scheme: null });

  const arabic = page.getByRole('combobox', { name: 'Scheme for Arabic' });
  await arabic.focus();
  await page.keyboard.press('ArrowDown');
  await page.getByRole('option', { name: 'Practical' }).waitFor();
  await page.keyboard.press('ArrowDown');
  await page.keyboard.press('Enter');
  await expect.poll(() => languagePuts(api).length).toBe(2);
  expect(languagePuts(api)[1].body.learningLanguages).toContainEqual({ code: 'ar', transliteration: true, scheme: 'ar.practical' });
  await expect.poll(() => previewBodies(api).at(-1)?.scheme, { timeout: 3000 }).toBe('ar.practical');
  await expect(page.getByTestId('translit-preview')).toContainText('al-mahatta?');
  await capture(page, PAGE, 'saved');
});

test('a sample line in another language updates live', async ({ page }) => {
  const api = await open(page);
  await expect(page.getByTestId('translit-preview')).toContainText('ṣabāḥ');
  await page.getByRole('combobox', { name: 'Language' }).click();
  await page.getByRole('option', { name: 'Hindi · हिन्दी' }).click();
  await expect(page.getByTestId('translit-preview')).toContainText('namastē,');
  expect(previewBodies(api).at(-1)).toMatchObject({ language: 'hi', scheme: 'indic.iso15919', vocalized: null });
  const before = previewBodies(api).length;
  await page.getByLabel('Sample line', { exact: true }).fill('कल हम समुद्र जाएँगे');
  const started = Date.now();
  await expect.poll(() => previewBodies(api).slice(before).some((b) => b.text === 'कल हम समुद्र जाएँगे'), { timeout: 3000 }).toBe(true);
  expect(Date.now() - started).toBeLessThan(1500); // one 600 ms debounce plus slack
  await page.getByLabel('Sample line', { exact: true }).fill('नमस्ते, आप कैसे हैं?');
  await expect(page.getByTestId('translit-preview')).toContainText('kaisē');
  await page.getByTestId('translit-preview-block').scrollIntoViewIfNeeded();
  await capture(page, PAGE, 'preview-hindi');
});

test('the preview explains a missing translation model', async ({ page }) => {
  await open(page, { extra: [noModel], learning: [{ code: 'el', transliteration: true, scheme: null }] });
  await expect(page.getByTestId('translit-preview-model')).toContainText('No translation model set up');
  await page.getByTestId('translit-preview-block').scrollIntoViewIfNeeded();
  await capture(page, PAGE, 'preview-no-model');
});

test('no learning languages yet', async ({ page }) => {
  await open(page, { learning: [] });
  await expect(page.getByText('No learning languages yet')).toBeVisible();
  await capture(page, PAGE, 'no-languages');
});
