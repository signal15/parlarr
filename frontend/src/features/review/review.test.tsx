import { notifications } from '@mantine/notifications';
import { act, cleanup, fireEvent, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { apiError, json, mockApi, renderRoutes, testQueryClient } from '../../test/utils';
import { LANGUAGES } from '../library/testing';
import type { CueSetResource } from './data';
import { alignTokens, diffWords, draftOf, formatCueTime, parseCueTime, toUpdate, validate, withText, type CueResource } from './edit';
import { handlers } from './events';
import { ReviewPage } from './ReviewPage';

// jsdom has no FontFaceSet; Mantine's autosize Textarea listens on it.
if (!document.fonts) Object.defineProperty(document, 'fonts', { configurable: true, value: { addEventListener: () => {}, removeEventListener: () => {} } });

// Invented dialogue (brief D18).
const cue = (overrides: Partial<CueResource> = {}): CueResource => ({
  index: 4,
  startMs: 61_250,
  endMs: 63_900,
  source: 'On se retrouve demain au marché',
  tokens: ['On', 'se', 'retrouve', 'demain', 'au', 'marché'],
  translit: null,
  lit: [
    ['we', 0],
    ['meet', 2],
    ['tomorrow', 3],
    ['at-the', 4],
    ['market', 5],
  ],
  natural: 'See you tomorrow at the market',
  notes: ['"marcher" corrected to "marché"'],
  confidence: 0.42,
  flags: ['low_confidence', 'source_fixed'],
  originalText: 'On se retrouve demain au marcher',
  whisperText: 'On se retrouve demain marché',
  cueSetId: 12,
  edited: false,
  ...overrides,
});

const cueSet = (overrides: Partial<CueSetResource> = {}): CueSetResource => ({
  id: 12,
  videoPath: '/media/movies/Le Voyage de Mireille (2019)/Le Voyage de Mireille (2019).mkv',
  language: 'fr',
  jobId: 40,
  sourceKind: 'hybrid',
  sourceDetail: {},
  cueCount: 812,
  flaggedCount: 2,
  editedCount: 0,
  isCurrent: true,
  createdAt: '2026-01-14T10:00:00Z',
  editedAt: null,
  renderedAt: '2026-01-14T10:05:00Z',
  ...overrides,
});

const page = (records: CueResource[]) => ({ page: 1, pageSize: 50, totalRecords: records.length, records });
const STYLE = { palette: ['#7D91E4', '#D78205', '#00B1F9'], naturalColor: '#FFFFFF', glossItalic: true, sourceBold: true, spaceUnspacedScripts: true };

function server(extra: Parameters<typeof mockApi>[0] = {}) {
  return mockApi({
    'GET /api/v1/cuesets/12': json(cueSet()),
    'GET /api/v1/cuesets/12/cues': (request) =>
      json(new URL(request.url).searchParams.get('filter') === 'all' ? page([cue({ index: 3, flags: [], confidence: 0.97, originalText: null, whisperText: null }), cue()]) : page([cue()])),
    'GET /api/v1/settings/output_style': json(STYLE),
    'GET /api/v1/languages': json(LANGUAGES),
    'PUT /api/v1/cuesets/12/cues/4': async (request) => json({ ...cue(), ...((await request.clone().json()) as object), lit: cue().lit, flags: ['source_fixed'], edited: true }),
    'POST /api/v1/cuesets/12/render': json({ id: 77, created: true, status: 'queued' }),
    ...extra,
  });
}

const render = (path = '/cuesets/12/review') =>
  renderRoutes(
    [
      { path: '/cuesets/:cueSetId/review', element: <ReviewPage /> },
      { path: '/movies', element: <p>movies list</p> },
    ],
    { path },
  );

const card = async (index = 4) => (await screen.findByRole('article', { name: `Cue #${index}` })) as HTMLElement;
const lastBody = async (calls: Request[], method: string) => calls.filter((c) => c.method === method).at(-1)?.clone().json();

describe('cue review editor', () => {
  let toast: ReturnType<typeof vi.spyOn>;
  beforeEach(() => {
    toast = vi.spyOn(notifications, 'show').mockImplementation(() => '');
  });
  afterEach(() => vi.restoreAllMocks());

  it('lesson4: editor shows original and fixed source text', async () => {
    server();
    render();
    const article = await card();
    const subtitle = within(article).getByRole('region', { name: 'Subtitle' });
    // The source text's typo is struck out, the fixed word is marked as added.
    expect(subtitle.querySelector('del')).toHaveTextContent('removed:marcher');
    expect(subtitle.querySelector('ins')).toHaveTextContent('added:marché');
    expect(subtitle).toHaveTextContent('2 words changed');
    const whisper = within(article).getByRole('region', { name: 'Whisper' });
    expect(whisper.querySelector('ins')).toHaveTextContent('added:au');
    expect(within(article).getByLabelText('Source text')).toHaveValue('On se retrouve demain au marché');
    expect(within(article).getByText('"marcher" corrected to "marché"')).toBeInTheDocument();
    expect(within(article).getByText('Source fixed')).toBeInTheDocument();
    expect(within(article).getByRole('img', { name: 'Confidence 42%' })).toBeInTheDocument();
  });

  it('header shows the file, language, counters and the time range', async () => {
    server();
    render();
    const article = await card();
    expect(within(article).getByText('01:01.250–01:03.900')).toBeInTheDocument();
    expect(screen.getByText('Le Voyage de Mireille (2019).mkv · French')).toBeInTheDocument();
    expect(screen.getByTestId('review-counters')).toHaveTextContent('2 flagged · 0 edited');
    expect(screen.queryByTestId('out-of-date')).not.toBeInTheDocument();
  });

  it('acceptance 1: saving the natural line sends the merged cue and marks it edited', async () => {
    const { calls } = server();
    render();
    const article = await card();
    const natural = within(article).getByLabelText('Natural translation');
    await userEvent.clear(natural);
    await userEvent.type(natural, 'See you at the market tomorrow');
    expect(within(article).getByText('Unsaved')).toBeInTheDocument();
    await userEvent.click(within(article).getByRole('button', { name: 'Save' }));
    await waitFor(() => expect(toast).toHaveBeenCalledWith(expect.objectContaining({ message: 'Cue #4 saved' })));
    const body = await lastBody(calls, 'PUT');
    expect(body).toEqual({
      source: 'On se retrouve demain au marché',
      tokens: ['On', 'se', 'retrouve', 'demain', 'au', 'marché'],
      translit: null,
      lit: [
        { gloss: 'we', token: 0 },
        { gloss: 'meet', token: 2 },
        { gloss: 'tomorrow', token: 3 },
        { gloss: 'at-the', token: 4 },
        { gloss: 'market', token: 5 },
      ],
      natural: 'See you at the market tomorrow',
      startMs: 61_250,
      endMs: 63_900,
    });
    expect(await within(article).findByText('Edited')).toBeInTheDocument();
    expect(within(article).queryByText('Low confidence')).not.toBeInTheDocument();
    expect(within(article).queryByText('Unsaved')).not.toBeInTheDocument();
  });

  it('a cue whose transliteration the verify stage left out gets empty inputs to add it back', async () => {
    // Invented Greek line; the verify stage left out its blank transliteration (needs_gloss).
    const greek = { code: 'el', name: 'Greek', nativeName: 'ελληνικά', iso639_2b: 'gre', iso639_3: 'ell', script: 'Greek', rtl: false, needsTransliteration: true };
    const kalimera = cue({ source: 'Καλή μέρα', tokens: ['Καλή', 'μέρα'], translit: null, lit: [['good', 0], ['day', 1]], natural: 'Good morning', flags: ['needs_gloss'], originalText: null, whisperText: null });
    const { calls } = server({
      'GET /api/v1/cuesets/12': json(cueSet({ language: 'el' })),
      'GET /api/v1/languages': json([...LANGUAGES, greek]),
      'GET /api/v1/cuesets/12/cues': json(page([kalimera])),
    });
    render();
    const article = await card();
    expect(within(article).getByText('Gloss or transliteration missing')).toBeInTheDocument();
    const first = within(article).getByLabelText('Transliteration of token 1 (Καλή)');
    expect(first).toHaveValue('');
    expect(within(article).queryByText('Unsaved')).not.toBeInTheDocument();
    await userEvent.type(first, 'kalí');
    await userEvent.type(within(article).getByLabelText('Transliteration of token 2 (μέρα)'), 'méra');
    await userEvent.click(within(article).getByRole('button', { name: 'Save' }));
    await waitFor(() => expect(toast).toHaveBeenCalledWith(expect.objectContaining({ message: 'Cue #4 saved' })));
    expect((await lastBody(calls, 'PUT')).translit).toEqual(['kalí', 'méra']);
    // Without a transliteration line, or with the offered line left blank, none is sent.
    expect(draftOf(kalimera, false).translit).toBeNull();
    expect(toUpdate(draftOf(kalimera, false, true), kalimera, false).translit).toBeNull();
  });

  it('lesson6: a re-split that orphans a gloss shows the error on that gloss and blocks Save', async () => {
    server();
    render();
    const article = await card();
    // One edit (a paste) drops the last two words: their glosses lose their token.
    fireEvent.change(within(article).getByLabelText('Source text'), { target: { value: 'On se retrouve demain' } });
    expect(within(article).getAllByText('Pick the token this gloss translates')).toHaveLength(2);
    expect(within(article).getAllByLabelText('Token of gloss 3')[0]).toHaveValue('4 · demain');
    expect(within(article).getByRole('button', { name: 'Save' })).toBeDisabled();
    await userEvent.click(within(article).getByRole('button', { name: 'Remove gloss 5' }));
    await userEvent.click(within(article).getByRole('button', { name: 'Remove gloss 4' }));
    expect(within(article).getByRole('button', { name: 'Save' })).toBeEnabled();
  });

  describe('lesson6: typing in the source keeps links on their words', () => {
    // Invented line, spaced translit (as in Arabic or Russian romanisation).
    const chat = cue({ source: 'Je vois le chat', tokens: ['Je', 'vois', 'le', 'chat'], translit: ['zhe', 'vwa', 'le', 'sha'], lit: [['I', 0], ['see', 1], ['the', 2], ['cat', 3]] });
    const open = async () => {
      server({ 'GET /api/v1/cuesets/12/cues': json(page([chat])) });
      render();
      const article = await card();
      return { article, field: within(article).getByLabelText('Source text') };
    };
    const linksOf = (article: HTMLElement) => ({
      glosses: [1, 2, 3, 4].map((n) => within(article).getAllByLabelText(`Token of gloss ${n}`)[0]),
      translit: (n: number, token: string) => within(article).getByLabelText(`Transliteration of token ${n} (${token})`),
    });

    it('a word typed in front of a word, one key at a time, leaves that word its gloss and translit', async () => {
      const { article, field } = await open();
      await userEvent.type(field, 'gros ', { initialSelectionStart: 11, initialSelectionEnd: 11 });
      expect(field).toHaveValue('Je vois le gros chat');
      const { glosses, translit } = linksOf(article);
      expect(glosses.map((g) => (g as HTMLInputElement).value)).toEqual(['1 · Je', '2 · vois', '3 · le', '5 · chat']);
      expect(translit(5, 'chat')).toHaveValue('sha');
      expect(translit(4, 'gros')).toHaveValue('');
      // Backspacing the new word away puts everything back where it was.
      await userEvent.type(field, '{Backspace}'.repeat(5), { initialSelectionStart: 16, initialSelectionEnd: 16 });
      expect(field).toHaveValue('Je vois le chat');
      expect(linksOf(article).glosses.map((g) => (g as HTMLInputElement).value)).toEqual(['1 · Je', '2 · vois', '3 · le', '4 · chat']);
      expect(within(article).queryByText('Unsaved')).not.toBeInTheDocument();
    });

    it('editing the natural line or a gloss mid-word does not chain links through the half-typed word', async () => {
      const { article, field } = await open();
      await userEvent.type(field, 'g', { initialSelectionStart: 11, initialSelectionEnd: 11 });
      await userEvent.type(within(article).getByLabelText('Natural translation'), 'x');
      await userEvent.type(within(article).getByLabelText('Gloss 4'), 's');
      await userEvent.type(field, 'ros ', { initialSelectionStart: 12, initialSelectionEnd: 12 });
      expect(field).toHaveValue('Je vois le gros chat');
      const { glosses, translit } = linksOf(article);
      expect(glosses.map((g) => (g as HTMLInputElement).value)).toEqual(['1 · Je', '2 · vois', '3 · le', '5 · chat']);
      expect(translit(5, 'chat')).toHaveValue('sha');
      expect(translit(4, 'gros')).toHaveValue('');
      // The other edits survive the re-split.
      expect(within(article).getByLabelText('Natural translation')).toHaveValue(`${chat.natural}x`);
      expect(within(article).getByLabelText('Gloss 4')).toHaveValue('cats');
    });

    it('clearing the field and retyping the same text keeps every link', async () => {
      const { article, field } = await open();
      await userEvent.clear(field);
      await userEvent.type(field, 'Je vois le chat');
      const { glosses, translit } = linksOf(article);
      expect(glosses.map((g) => (g as HTMLInputElement).value)).toEqual(['1 · Je', '2 · vois', '3 · le', '4 · chat']);
      expect(translit(4, 'chat')).toHaveValue('sha');
      expect(within(article).queryByText('Pick the token this gloss translates')).not.toBeInTheDocument();
      expect(within(article).queryByText('Unsaved')).not.toBeInTheDocument();
    });
  });

  it('a failed background refetch keeps the cards and their unsaved drafts', async () => {
    let cueSetReads = 0;
    server({
      'GET /api/v1/cuesets/12': () => (++cueSetReads === 1 ? json(cueSet()) : apiError(503, 'unavailable', 'Database is busy')),
      'PUT /api/v1/cuesets/12/cues/3': json({ ...cue({ index: 3, flags: [] }), edited: true }),
    });
    render('/cuesets/12/review?filter=all');
    const draft = within(await card(4)).getByLabelText('Natural translation');
    await userEvent.type(draft, ' soon');
    // Saving another card refetches the cue set, which now fails.
    const other = await card(3);
    await userEvent.type(within(other).getByLabelText('Natural translation'), '!');
    await userEvent.click(within(other).getByRole('button', { name: 'Save' }));
    expect(await screen.findByTestId('error-state')).toHaveTextContent('This section could not be loaded');
    expect(within(await card(4)).getByLabelText('Natural translation')).toHaveValue('See you tomorrow at the market soon');
    expect(within(await card(4)).getByText('Unsaved')).toBeInTheDocument();
  });

  it('cards wait for the language list, so an unspaced card drafts its tokens and is not dirty', async () => {
    const zh = { code: 'zh', name: 'Chinese', nativeName: '中文', iso639_2b: 'chi', iso639_3: 'zho', script: 'Han', rtl: false, needsTransliteration: true };
    server({
      'GET /api/v1/cuesets/12': json(cueSet({ language: 'zh' })),
      'GET /api/v1/cuesets/12/cues': json(page([cue({ source: '我们明天见', tokens: ['我们', '明天', '见'], lit: [['we', 0], ['tomorrow', 1], ['see', 2]] })])),
      // The language list answers after the cues.
      'GET /api/v1/languages': async () => {
        await new Promise((resolve) => setTimeout(resolve, 50));
        return json([...LANGUAGES, zh]);
      },
    });
    render();
    const article = await card();
    expect(within(article).getByRole('textbox', { name: 'Tokens' })).toHaveValue('我们 明天 见');
    expect(article).not.toHaveAttribute('data-dirty');
  });

  it('Back returns to the title that opened the editor, past filter changes; otherwise to the library', async () => {
    server();
    const routes = [
      { path: '/cuesets/:cueSetId/review', element: <ReviewPage /> },
      { path: '/movies/1', element: <p>title page</p> },
      { path: '/movies', element: <p>movies list</p> },
    ];
    const { router } = renderRoutes(routes, { path: '/movies/1' });
    await act(() => router.navigate('/cuesets/12/review', { state: { from: '/movies/1' } }));
    await card();
    await userEvent.click(screen.getByText('All', { exact: true }));
    await card(3);
    await userEvent.click(screen.getByRole('button', { name: 'Back to title' }));
    expect(await screen.findByText('title page')).toBeInTheDocument();
    cleanup();
    render();
    await card();
    await userEvent.click(screen.getByText('All', { exact: true }));
    await card(3);
    await userEvent.click(screen.getByRole('button', { name: 'Back to library' }));
    expect(await screen.findByText('movies list')).toBeInTheDocument();
  });

  describe('the unsaved-edit guard (#149)', () => {
    const armed = () => document.querySelector('[data-guard-armed]');

    it('an immediate Back after a keystroke asks before discarding the edit', async () => {
      server();
      render();
      const natural = within(await card()).getByLabelText('Natural translation');
      const back = screen.getByRole('button', { name: 'Back to library' });
      // fireEvent.change on a controlled input makes React flush the keystroke's render and its
      // effects before the click, so this does not reproduce the #149 race (the next test does).
      // It proves that Back right after a keystroke opens the dialog, keeps the edit, and that the
      // armed signal is rendered.
      act(() => {
        fireEvent.change(natural, { target: { value: 'Coming tonight?' } });
        fireEvent.click(back);
      });
      expect(await screen.findByRole('dialog', { name: 'Discard unsaved cue edits?' })).toBeInTheDocument();
      expect(screen.queryByText('movies list')).toBeNull();
      expect(armed()).not.toBeNull();
      await userEvent.click(screen.getByRole('button', { name: 'Cancel' }));
      await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull());
      expect(natural).toHaveValue('Coming tonight?');
      await userEvent.click(back);
      await userEvent.click(await screen.findByRole('button', { name: 'Discard edits' }));
      expect(await screen.findByText('movies list')).toBeInTheDocument();
    });

    it('an edit and Back in the same task, before React renders, still ask (#149 race)', async () => {
      server();
      render();
      const addGloss = within(await card()).getByRole('button', { name: 'Add gloss' });
      const back = screen.getByRole('button', { name: 'Back to library' });
      // A click is not a controlled-input change, so inside one act scope React defers the edit's
      // render and effects until the scope ends: Back runs before the card has rendered the edit.
      // Only a guard armed by the change handler itself catches it.
      act(() => {
        fireEvent.click(addGloss);
        fireEvent.click(back);
      });
      expect(await screen.findByRole('dialog', { name: 'Discard unsaved cue edits?' })).toBeInTheDocument();
      expect(screen.queryByText('movies list')).toBeNull();
    });

    it('closing the tab asks only while a card has unsaved edits', async () => {
      const unload = () => {
        const event = new Event('beforeunload', { cancelable: true });
        window.dispatchEvent(event);
        return event.defaultPrevented;
      };
      server();
      render('/cuesets/12/review?filter=all');
      const natural = within(await card()).getByLabelText('Natural translation');
      expect(unload()).toBe(false);
      fireEvent.change(natural, { target: { value: 'Coming tonight?' } });
      expect(unload()).toBe(true);
      await userEvent.click(within(await card()).getByRole('button', { name: 'Revert' }));
      expect(unload()).toBe(false);
      fireEvent.change(natural, { target: { value: 'Coming tonight?' } });
      await userEvent.click(within(await card()).getByRole('button', { name: 'Save' }));
      await waitFor(() => expect(unload()).toBe(false));
      fireEvent.change(within(await card(3)).getByLabelText('Natural translation'), { target: { value: 'Coming tonight?' } });
      expect(unload()).toBe(true);
      await userEvent.click(screen.getByText('Flagged', { exact: true }));
      await userEvent.click(await screen.findByRole('button', { name: 'Discard edits' }));
      await waitFor(() => expect(screen.queryByRole('article', { name: 'Cue #3' })).toBeNull());
      expect(unload()).toBe(false);
    });

    it('revert and save disarm it at once, so Back leaves without asking', async () => {
      server();
      render();
      const natural = within(await card()).getByLabelText('Natural translation');
      const back = screen.getByRole('button', { name: 'Back to library' });
      fireEvent.change(natural, { target: { value: 'Coming tonight?' } });
      expect(armed()).not.toBeNull();
      fireEvent.change(natural, { target: { value: 'See you tomorrow at the market' } });
      expect(armed()).toBeNull();
      await userEvent.type(natural, '!');
      expect(armed()).not.toBeNull();
      await userEvent.click(within(await card()).getByRole('button', { name: 'Save' }));
      await waitFor(() => expect(armed()).toBeNull());
      await userEvent.click(back);
      expect(await screen.findByText('movies list')).toBeInTheDocument();
    });

    it('a discarded card that leaves the page no longer arms it', async () => {
      server();
      render('/cuesets/12/review?filter=all');
      fireEvent.change(within(await card(3)).getByLabelText('Natural translation'), { target: { value: 'Coming tonight?' } });
      expect(armed()).not.toBeNull();
      // Cue #3 is not flagged, so the review filter drops its card.
      await userEvent.click(screen.getByText('Flagged', { exact: true }));
      await userEvent.click(await screen.findByRole('button', { name: 'Discard edits' }));
      await waitFor(() => expect(screen.queryByRole('article', { name: 'Cue #3' })).toBeNull());
      expect(armed()).toBeNull();
    });
  });

  it('a 422 from the server lands on its field', async () => {
    server({
      'PUT /api/v1/cuesets/12/cues/4': json(
        { code: 'validation_error', message: 'Validation failed', details: [{ loc: ['body', 'natural'], msg: 'String should have at most 500 characters', type: 'string_too_long' }], requestId: 'r1' },
        422,
      ),
    });
    render();
    const article = await card();
    await userEvent.type(within(article).getByLabelText('Natural translation'), '!');
    await userEvent.click(within(article).getByRole('button', { name: 'Save' }));
    expect(await within(article).findByText('String should have at most 500 characters')).toBeInTheDocument();
    expect(toast).not.toHaveBeenCalled();
  });

  it('times are edited as mm:ss.mmm and checked', async () => {
    const { calls } = server();
    render();
    const article = await card();
    const end = within(article).getByLabelText('End');
    await userEvent.clear(end);
    await userEvent.type(end, '01:01.000');
    expect(within(article).getByText('The end must be after the start')).toBeInTheDocument();
    await userEvent.clear(end);
    await userEvent.type(end, '1:05.5');
    fireEvent.keyDown(end, { key: 'Enter', ctrlKey: true });
    await waitFor(async () => expect((await lastBody(calls, 'PUT'))?.endMs).toBe(65_500));
  });

  it('keyboard: j / k move between cards, Esc reverts the focused card', async () => {
    server();
    render('/cuesets/12/review?filter=all');
    const first = await card(3);
    const second = await card(4);
    await userEvent.keyboard('j');
    expect(first).toHaveFocus();
    await userEvent.keyboard('j');
    expect(second).toHaveFocus();
    await userEvent.keyboard('k');
    expect(first).toHaveFocus();
    const natural = within(second).getByLabelText('Natural translation');
    await userEvent.type(natural, ' soon');
    expect(natural).toHaveValue('See you tomorrow at the market soon');
    await userEvent.keyboard('{Escape}');
    expect(natural).toHaveValue('See you tomorrow at the market');
  });

  it('empty review list offers all cues', async () => {
    server({ 'GET /api/v1/cuesets/12/cues': (request) => json(page(new URL(request.url).searchParams.get('filter') === 'all' ? [cue({ index: 3, flags: [] })] : [])) });
    render();
    expect(await screen.findByText('No cues need review')).toBeInTheDocument();
    await userEvent.click(screen.getByRole('button', { name: 'Show all cues' }));
    expect(await card(3)).toBeInTheDocument();
  });

  it('re-render sends the chosen layout and links the job', async () => {
    const { calls } = server({ 'GET /api/v1/cuesets/12': json(cueSet({ editedAt: '2026-01-14T11:00:00Z' })) });
    render();
    expect(await screen.findByTestId('out-of-date')).toHaveTextContent('Subtitle files are out of date');
    await userEvent.click(screen.getByLabelText('Layout'));
    await userEvent.click(await screen.findByRole('option', { name: 'Columns' }));
    await userEvent.click(screen.getByRole('button', { name: 'Re-render' }));
    await waitFor(() => expect(toast).toHaveBeenCalled());
    expect(await lastBody(calls, 'POST')).toEqual({ layout: 'column' });
  });

  it('a missing cue set says so; other errors show the API message', async () => {
    server({ 'GET /api/v1/cuesets/12': apiError(404, 'not_found') });
    const view = render();
    expect(await screen.findByText('This cue set no longer exists')).toBeInTheDocument();
    view.unmount();
    vi.restoreAllMocks();
    server({ 'GET /api/v1/cuesets/12': apiError(500, 'internal_error', 'Database is locked') });
    render();
    expect(await screen.findByTestId('error-state')).toHaveTextContent('req-test-1');
  });

  it('cueset.updated refetches that set, the title pages and outputs; output.written refetches cue sets', () => {
    vi.useFakeTimers();
    const queryClient = testQueryClient();
    const invalidate = vi.spyOn(queryClient, 'invalidateQueries');
    handlers['cueset.updated']?.({ cueSetId: 12, videoPath: '/x.mkv', language: 'fr', editedIndexes: [4] }, queryClient);
    handlers['output.written']?.({}, queryClient);
    vi.advanceTimersByTime(300);
    expect(invalidate.mock.calls.map(([f]) => JSON.stringify(f?.queryKey))).toEqual([
      '["cuesets",12]',
      '["cuesets","list"]',
      '["outputs"]',
      '["mediafiles"]',
      '["movies"]',
      '["series"]',
      '["cuesets"]',
    ]);
    vi.useRealTimers();
  });
});

describe('cue edit helpers', () => {
  it('formats and parses cue times', () => {
    expect(formatCueTime(61_250)).toBe('01:01.250');
    expect(formatCueTime(3_723_004)).toBe('1:02:03.004');
    expect(parseCueTime('1:02:03.004')).toBe(3_723_004);
    expect(parseCueTime('01:05,5')).toBe(65_500);
    expect(parseCueTime('1:75')).toBeNull();
    expect(parseCueTime('soon')).toBeNull();
  });

  it('diffs word by word, or by character for unspaced scripts', () => {
    expect(diffWords('a b c', 'a x c', false)).toEqual([
      { text: 'a', op: 'same' },
      { text: 'b', op: 'removed' },
      { text: 'x', op: 'added' },
      { text: 'c', op: 'same' },
    ]);
    expect(diffWords('明天見', '明天见', true).map((p) => p.op)).toEqual(['same', 'same', 'removed', 'added']);
  });

  it('unspaced scripts edit tokens directly; translit and glosses follow their token', () => {
    const zh = cue({ source: '我们明天见', tokens: ['我们', '明天', '见'], translit: ['wǒmen', 'míngtiān', 'jiàn'], lit: [['we', 0], ['tomorrow', 1], ['see', 2]] });
    const draft = draftOf(zh, true);
    expect(draft.text).toBe('我们 明天 见');
    expect(toUpdate(draft, zh, true).tokens).toBe(zh.tokens); // untouched text: stored tokens
    // Inserting 再: 见 keeps 'jiàn' and the gloss 'see', the new token gets an empty translit.
    const inserted = toUpdate(withText(draft, '我们 明天 再 见', zh, true), zh, true);
    expect([inserted.source, inserted.tokens, inserted.translit]).toEqual(['我们明天再见', ['我们', '明天', '再', '见'], ['wǒmen', 'míngtiān', '', 'jiàn']]);
    expect(inserted.lit).toEqual([
      { gloss: 'we', token: 0 },
      { gloss: 'tomorrow', token: 1 },
      { gloss: 'see', token: 3 },
    ]);
    // Deleting 明天: its gloss points at no token (Save is blocked), 见 keeps its links.
    const deleted = withText(draft, '我们 见', zh, true);
    expect([deleted.translit, deleted.lit.map((p) => p.token)]).toEqual([['wǒmen', 'jiàn'], [0, null, 1]]);
    expect(validate(deleted, ['我们', '见'])).toEqual({ 'lit.1.token': { key: 'review:errors.noToken' } });
    // Editing a token in place keeps its links.
    expect(withText(draft, '我们 明天 見', zh, true).translit).toEqual(['wǒmen', 'míngtiān', 'jiàn']);
  });

  it('aligns tokens by the LCS, pairing changed tokens between kept ones', () => {
    expect(alignTokens(['a', 'b', 'c'], ['a', 'x', 'b', 'c'])).toEqual([0, 2, 3]);
    expect(alignTokens(['a', 'b', 'c'], ['a', 'c'])).toEqual([0, null, 1]);
    expect(alignTokens(['a', 'b', 'c'], ['a', 'B', 'c'])).toEqual([0, 1, 2]);
    expect(alignTokens(['a', 'b'], [])).toEqual([null, null]);
  });

  it('validate mirrors the server rules', () => {
    const draft = { ...draftOf(cue(), false), lit: [{ gloss: 'x', token: null }, { gloss: 'y', token: 9 }] };
    expect(Object.keys(validate(draft, []))).toEqual(['tokens', 'lit.0.token', 'lit.1.token']);
  });
});
