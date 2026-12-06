import { notifications } from '@mantine/notifications';
import { act, fireEvent, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { apiError, json } from '../../test/utils';
import { MOCK_LANGUAGES } from './fixtures/schema';
import { PREVIEW_DEBOUNCE_MS, SAMPLES } from './tabs/transliteration';
import { renderSettings, settingsServer } from './testUtils';
import type { LanguageSchemes } from './types';

/** PR-23: Settings → Transliteration, per-language line B table and the live preview. */

const LANGUAGES = [
  ...MOCK_LANGUAGES,
  { code: 'th', name: 'Thai', nativeName: 'ไทย', iso639_2b: 'tha', iso639_3: 'tha', script: 'Thai', rtl: false, needsTransliteration: true },
  { code: 'el', name: 'Greek', nativeName: 'ελληνικά', iso639_2b: 'gre', iso639_3: 'ell', script: 'Greek', rtl: false, needsTransliteration: true },
];
const scheme = (id: string, name: string, description = `${name} romanisation`) => ({ id, name, description, languages: [id.split('.')[0]] });
const entry = (language: string, name: string, schemes: ReturnType<typeof scheme>[], extra: Partial<LanguageSchemes> = {}): LanguageSchemes => ({
  language,
  name,
  needsTransliteration: schemes.length > 0,
  available: schemes.length > 0 && schemes[0].id !== 'llm.default',
  missingExtra: null,
  defaultScheme: schemes[0]?.id ?? null,
  schemes,
  ...extra,
});
const LLM = scheme('llm.default', 'LLM', 'The translation model romanises each token.');
const SCHEMES: LanguageSchemes[] = [
  entry('ar', 'Arabic', [scheme('ar.ala_lc', 'ALA-LC', 'Library of Congress romanisation (ṣabāḥ).'), scheme('ar.practical', 'Practical')]),
  entry('ja', 'Japanese', [scheme('ja.hepburn', 'Hepburn'), scheme('ja.kunrei', 'Kunrei-shiki'), scheme('ja.hiragana', 'Hiragana')]),
  entry('th', 'Thai', [LLM], { missingExtra: 'translit' }),
  entry('el', 'Greek', [LLM]),
  entry('fr', 'French', []),
];
const LEARNING = [
  { code: 'ar', transliteration: true, scheme: null },
  { code: 'ja', transliteration: true, scheme: 'ja.hepburn' },
  { code: 'th', transliteration: true, scheme: null },
  { code: 'fr', transliteration: true, scheme: null },
];

interface Setup {
  learning?: typeof LEARNING;
  preview?: (body: Record<string, unknown>) => Response;
  failSave?: boolean;
}

/** The visible input of a Mantine Select (its hidden value input shares the label). */
const select = (label: string) => screen.getAllByLabelText(label)[0];

function setup({ learning = LEARNING, preview, failSave = false }: Setup = {}) {
  const bodies: Record<string, unknown>[] = [];
  const server = settingsServer({
    ...(failSave ? { 'PUT /api/v1/settings/languages': () => apiError(500, 'internal_error', 'Something went wrong') } : {}),
    'GET /api/v1/languages': () => json(LANGUAGES),
    'GET /api/v1/transliteration/schemes': () => json(SCHEMES),
    'POST /api/v1/transliteration/preview': async (request) => {
      const body = (await request.json()) as Record<string, unknown>;
      bodies.push(body);
      if (preview) return preview(body);
      const tokens = String(body.text).split(' ');
      return json({ tokens, translit: tokens.map((_, i) => `${String(body.scheme)}-${i}`) });
    },
  });
  server.values.languages = { ...server.values.languages, learningLanguages: learning };
  renderSettings('transliteration');
  return { server, bodies };
}

beforeEach(() => vi.useFakeTimers({ shouldAdvanceTime: true }));
afterEach(() => vi.useRealTimers());
const debounce = () => act(() => vi.advanceTimersByTimeAsync(PREVIEW_DEBOUNCE_MS));
const later = { timeout: PREVIEW_DEBOUNCE_MS * 4 };
const table = () => screen.findByRole('table', { name: 'Transliteration per learning language' });

describe('Transliteration tab: learning languages', () => {
  it('lists every learning language with its schemes and what writes line B (acceptance 4)', async () => {
    setup();
    const rows = within(await table()).getAllByRole('row').slice(1);
    expect(rows.map((row) => within(row).getAllByRole('cell')[0].textContent)).toEqual(['arArabicRTL', 'jaJapanese', 'thThai', 'frFrench']);
    expect(select('Scheme for Japanese')).toHaveValue('Hepburn');
    expect(select('Scheme for Arabic')).toHaveValue('ALA-LC'); // the default
    expect(within(rows[0]).getByText('Library of Congress romanisation (ṣabāḥ).')).toBeInTheDocument();
    expect(within(rows[3]).getByText('Not needed')).toBeInTheDocument();
    expect(within(rows[0]).getByTestId('translit-source')).toHaveTextContent('Library');
    expect(within(rows[2]).getByTestId('translit-source')).toHaveTextContent('Translation modelInstall the translit extra for the library');
    expect(screen.getByTestId('translit-missing-extra')).toHaveTextContent('Thai: the translation model writes line B until the translit extra is installed.');
  });

  it('saves a toggle and a scheme to the languages section at once', async () => {
    const show = vi.spyOn(notifications, 'show');
    const { server } = setup();
    await table();
    await userEvent.click(screen.getByRole('switch', { name: 'Line B for Japanese' }));
    await waitFor(() => expect(server.puts).toHaveLength(1));
    expect(server.puts[0].section).toBe('languages');
    expect(server.puts[0].body.learningLanguages).toEqual([LEARNING[0], { ...LEARNING[1], transliteration: false }, LEARNING[2], LEARNING[3]]);
    expect(server.puts[0].body.nativeLanguage).toBe('en'); // the full section is sent
    expect(select('Scheme for Japanese')).toBeDisabled();
    await waitFor(() => expect(show).toHaveBeenCalledWith(expect.objectContaining({ message: 'Languages saved' })));

    await userEvent.click(select('Scheme for Arabic'));
    await userEvent.click(await screen.findByRole('option', { name: 'Practical' }));
    await waitFor(() => expect(server.puts).toHaveLength(2));
    expect((server.puts[1].body.learningLanguages as typeof LEARNING)[0]).toEqual({ code: 'ar', transliteration: true, scheme: 'ar.practical' });
    expect((server.puts[1].body.learningLanguages as typeof LEARNING)[1].transliteration).toBe(false); // first change kept
  });

  it('a failed save is undone and reported', async () => {
    const show = vi.spyOn(notifications, 'show');
    setup({ failSave: true });
    await table();
    await userEvent.click(screen.getByRole('switch', { name: 'Line B for Arabic' }));
    await waitFor(() => expect(show).toHaveBeenCalledWith(expect.objectContaining({ title: 'Could not save the languages' })));
    expect(screen.getByRole('switch', { name: 'Line B for Arabic' })).toBeChecked();
  });

  it('with the model fallback off a language without a library gets no line B', async () => {
    setup({ learning: [{ code: 'el', transliteration: true, scheme: null }] });
    await table();
    expect(screen.getByTestId('translit-source')).toHaveTextContent('Translation model');
    await userEvent.click(screen.getByLabelText('Model fallback'));
    expect(screen.getByTestId('translit-source')).toHaveTextContent('NobodyNo library is installed and the model fallback is off');
  });

  it('without learning languages it says so', async () => {
    setup({ learning: [] });
    expect(await screen.findByText('No learning languages yet')).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'Add or reorder languages' })).toHaveAttribute('href', '/settings/languages');
    expect(screen.getByRole('link', { name: 'Add learning languages' })).toHaveAttribute('href', '/settings/languages'); // the empty state's action
  });
});

describe('Transliteration tab: preview', () => {
  it('previews the sample line with its vowel marks, then follows edits after one debounce (acceptance 4)', async () => {
    const { bodies } = setup();
    await table();
    await debounce();
    await waitFor(() => expect(bodies).toHaveLength(1), later);
    expect(bodies[0]).toEqual({ language: 'ar', scheme: 'ar.ala_lc', text: SAMPLES.ar.text, vocalized: SAMPLES.ar.vocalized });
    const result = await screen.findByTestId('translit-preview');
    expect(result).toHaveAttribute('dir', 'rtl');
    expect(within(result).getAllByRole('listitem')[0]).toHaveTextContent('صباحar.ala_lc-0');

    fireEvent.change(screen.getByLabelText('Sample line'), { target: { value: 'كتاب جديد' } });
    expect(bodies).toHaveLength(1); // debounced
    expect(screen.getByLabelText('With vowel marks (optional)')).toHaveValue(''); // the sample's marks no longer apply
    expect(screen.getByText(/each change asks the translation model/)).toBeInTheDocument();
    await debounce();
    await waitFor(() => expect(bodies.at(-1)).toEqual({ language: 'ar', scheme: 'ar.ala_lc', text: 'كتاب جديد', vocalized: null }), later);

    await userEvent.click(screen.getByRole('button', { name: 'Restore the sample line' }));
    expect(screen.getByLabelText('Sample line')).toHaveValue(SAMPLES.ar.text);
  });

  it('a scheme saved in the table changes the preview', async () => {
    const { bodies } = setup();
    await table();
    await userEvent.click(screen.getByLabelText('Language', { selector: 'input' }));
    await userEvent.click(await screen.findByRole('option', { name: 'Japanese · 日本語' }));
    await debounce();
    await waitFor(() => expect(bodies.at(-1)).toMatchObject({ language: 'ja', scheme: 'ja.hepburn', text: SAMPLES.ja.text, vocalized: null }), later);
    expect(screen.queryByLabelText('With vowel marks (optional)')).not.toBeInTheDocument();
    await userEvent.click(select('Scheme for Japanese'));
    await userEvent.click(await screen.findByRole('option', { name: 'Hiragana' }));
    await debounce();
    await waitFor(() => expect(bodies.at(-1)).toMatchObject({ language: 'ja', scheme: 'ja.hiragana' }), later);
  });

  it('saving a new vowel restoration asks for the preview again', async () => {
    const { bodies } = setup();
    await table();
    fireEvent.change(screen.getByLabelText('Sample line'), { target: { value: 'شكرًا جزيلًا' } });
    await debounce();
    await waitFor(() => expect(bodies).toHaveLength(1), later);
    expect(screen.getByText(/each change asks the translation model/)).toBeInTheDocument(); // tanwin alone is not vocalised
    await userEvent.click(select('Vowel restoration'));
    await userEvent.click(await screen.findByRole('option', { name: 'Off' }));
    await userEvent.click(screen.getByRole('button', { name: 'Save' }));
    // Same request body, but the server reads the saved setting: the cached answer is stale.
    await waitFor(() => expect(bodies).toHaveLength(2), later);
    expect(bodies[1]).toEqual(bodies[0]);
    expect(screen.queryByText(/each change asks the translation model/)).not.toBeInTheDocument();
  });

  it('explains when the translation model is not set up', async () => {
    setup({ preview: () => apiError(409, 'provider_not_configured', 'The anthropic provider has no API key') });
    await table();
    await debounce();
    const alert = await screen.findByTestId('translit-preview-model', undefined, later);
    expect(alert).toHaveTextContent('No translation model set up');
    expect(within(alert).getByRole('link', { name: 'Open Settings → Translation' })).toHaveAttribute('href', '/settings/translation');
  });

  it('explains a spent budget and shows invalid input inline', async () => {
    let answer = apiError(409, 'budget_monthly', 'The monthly translation budget of 200.0 USD is used up');
    setup({ preview: () => answer });
    await table();
    await debounce();
    expect(await screen.findByText('Translation budget used up', undefined, later)).toBeInTheDocument();
    expect(screen.getByText('The monthly translation budget of 200.0 USD is used up')).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'Open Settings → Translation' })).toHaveAttribute('href', '/settings/translation#budgets');
    answer = apiError(409, 'price_unknown', 'claude-example has no price in the price table');
    fireEvent.change(screen.getByLabelText('Sample line'), { target: { value: 'كتاب' } });
    await debounce();
    expect(await screen.findByText('claude-example has no price in the price table', undefined, later)).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'Open Settings → Translation' })).toHaveAttribute('href', '/settings/translation#price-table');
    answer = apiError(422, 'validation_error', 'vocalized has 1 words, text has 4');
    fireEvent.change(screen.getByLabelText('With vowel marks (optional)'), { target: { value: 'صَبَاح' } });
    await debounce();
    expect(await screen.findByText('vocalized has 1 words, text has 4', undefined, later)).toBeInTheDocument();
  });
});
