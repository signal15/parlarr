import { fireEvent, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { useState, type ComponentType } from 'react';
import { describe, expect, it } from 'vitest';
import { apiError, json, mockApi, renderUi } from '../../test/utils';
import type { WidgetProps } from './extension';
import { MOCK_LANGUAGES, SECTIONS } from './fixtures/schema';
import { widgets } from './SchemaForm';
import type { JsonSchema, Values } from './schema';
import './testUtils';

const translation = SECTIONS.find((s) => s.name === 'translation')?.schema as JsonSchema;

function Harness({ name, schema = {}, initial, root = {}, rootSchema = {}, path = 'field', onValue }: {
  name: string;
  schema?: JsonSchema;
  initial: unknown;
  root?: Values;
  rootSchema?: JsonSchema;
  path?: string;
  onValue?: (value: unknown) => void;
}) {
  const Widget = widgets[name] as ComponentType<WidgetProps>;
  const [value, setValue] = useState(initial);
  return (
    <>
      <label id="w-label" htmlFor="w">
        Field
      </label>
      <Widget
        schema={schema}
        value={value}
        onChange={(next) => {
          setValue(next);
          onValue?.(next);
        }}
        path={path}
        id="w"
        labelId="w-label"
        label="Field"
        rootSchema={rootSchema}
        root={root}
      />
    </>
  );
}

const render = (props: Parameters<typeof Harness>[0]) => {
  const changes: unknown[] = [];
  const view = renderUi(<Harness {...props} onValue={(v) => changes.push(v)} />);
  return { ...view, changes };
};

describe('widget discovery', () => {
  it('finds every built-in widget by file name', () => {
    // Later PRs add their own widgets (palette and font-map: PR-21, style.test.tsx).
    expect(Object.keys(widgets)).toEqual(
      expect.arrayContaining(['key-value', 'language', 'language-list', 'learning-languages', 'openai-base-url', 'path-list', 'path-mappings', 'price-table', 'prompt', 'string-list', 'textarea']),
    );
  });
});

describe('openai-base-url', () => {
  const saved = 'http://192.168.1.20:11434/v1';
  const api = (local: boolean) =>
    mockApi({
      'GET /api/v1/system/status': () => json({ translationServerLocal: local }),
      'GET /api/v1/settings/translation': () => json({ openaiCompatible: { baseUrl: saved } }),
    });

  it('edits the URL and notes that the saved local server is free (issue #10)', async () => {
    api(true);
    const { changes } = render({ name: 'openai-base-url', initial: saved });
    expect(await screen.findByTestId('local-server-note')).toHaveTextContent('treated as free because it is on your network');
    await userEvent.type(screen.getByLabelText('Field'), 'x');
    expect(changes.at(-1)).toBe(`${saved}x`);
    expect(screen.queryByTestId('local-server-note')).not.toBeInTheDocument();
  });

  it('says nothing for a server outside the network', async () => {
    api(false);
    render({ name: 'openai-base-url', initial: saved });
    await waitFor(() => expect(screen.getByLabelText('Field')).toHaveValue(saved));
    expect(screen.queryByTestId('local-server-note')).not.toBeInTheDocument();
  });
});

describe('textarea', () => {
  it('edits multi-line text', async () => {
    const { changes } = render({ name: 'textarea', initial: 'one' });
    await userEvent.type(screen.getByLabelText('Field'), '{Enter}two');
    expect(changes.at(-1)).toBe('one\ntwo');
  });
});

describe('prompt', () => {
  const schema = { type: 'string', default: 'Translate $source_language_name into ${target}.' };

  it('lists the default template variables, inserts them and resets', async () => {
    const { changes } = render({ name: 'prompt', schema, initial: 'Hello ' });
    const area = screen.getByLabelText('Field') as HTMLTextAreaElement;
    area.setSelectionRange(6, 6);
    await userEvent.click(screen.getByRole('button', { name: 'Insert $target' }));
    expect(changes.at(-1)).toBe('Hello $target');
    await userEvent.click(screen.getByRole('button', { name: 'Reset to default' }));
    expect(changes.at(-1)).toBe(schema.default);
  });

  it('warns about variables the default does not have', () => {
    render({ name: 'prompt', schema, initial: 'Use $unknown_thing here' });
    expect(screen.getByText(/Not a variable of this template, sent as typed: \$unknown_thing/)).toBeInTheDocument();
  });
});

describe('string-list', () => {
  it('adds items with Enter, commas stay inside an item', async () => {
    const { changes } = render({ name: 'string-list', schema: { type: 'array', items: { type: 'string' } }, initial: ['forced'] });
    await userEvent.type(screen.getByLabelText('Field'), '^\\d{{1,3}$\n');
    expect(changes.at(-1)).toEqual(['forced', '^\\d{1,3}$']);
  });

  it('parses number items', async () => {
    const { changes } = render({ name: 'string-list', schema: { type: 'array', items: { type: 'integer' } }, initial: [60] });
    await userEvent.type(screen.getByLabelText('Field'), '300\nabc\n');
    expect(changes.at(-1)).toEqual([60, 300]);
  });
});

describe('key-value', () => {
  it('edits rows and drops empty keys', async () => {
    const { changes } = render({ name: 'key-value', initial: { zh: 'chi_sim' } });
    expect(screen.getByLabelText('Key, row 1')).toHaveValue('zh');
    await userEvent.click(screen.getByRole('button', { name: 'Add' }));
    expect(screen.getByLabelText('Key, row 2')).toHaveValue('');
    await userEvent.type(screen.getByLabelText('Key, row 2'), 'ja');
    await userEvent.type(screen.getByLabelText('Value, row 2'), 'jpn');
    expect(changes.at(-1)).toEqual({ zh: 'chi_sim', ja: 'jpn' });
    await userEvent.click(screen.getByRole('button', { name: 'Remove item 1' }));
    expect(changes.at(-1)).toEqual({ ja: 'jpn' });
  });
});

describe('language', () => {
  it('offers the languages from GET /languages as "Name · native · code"', async () => {
    mockApi({ 'GET /api/v1/languages': () => json(MOCK_LANGUAGES) });
    const { changes } = render({ name: 'language', initial: 'en' });
    await waitFor(() => expect(screen.getByLabelText('Field')).toHaveValue('English · en'));
    await userEvent.click(screen.getByLabelText('Field'));
    await userEvent.click(await screen.findByRole('option', { name: 'French · français · fr' }));
    expect(changes.at(-1)).toBe('fr');
  });

  it('ui.uiLanguage offers only the shipped UI languages', async () => {
    mockApi({ 'GET /api/v1/languages': () => json(MOCK_LANGUAGES) });
    render({ name: 'language', initial: 'en', path: 'uiLanguage', rootSchema: { 'x-section': 'ui' } });
    await waitFor(() => expect(screen.getByLabelText('Field')).toBeEnabled());
    await userEvent.click(screen.getByLabelText('Field'));
    expect(await screen.findAllByRole('option')).toHaveLength(1);
  });

  it('a uiLanguage field of another section offers every language', async () => {
    mockApi({ 'GET /api/v1/languages': () => json(MOCK_LANGUAGES) });
    render({ name: 'language', initial: 'en', path: 'uiLanguage', rootSchema: { 'x-section': 'languages' } });
    await waitFor(() => expect(screen.getByLabelText('Field')).toBeEnabled());
    await userEvent.click(screen.getByLabelText('Field'));
    expect((await screen.findAllByRole('option')).length).toBe(MOCK_LANGUAGES.length);
  });
});

describe('language-list', () => {
  it('selects several languages', async () => {
    mockApi({ 'GET /api/v1/languages': () => json(MOCK_LANGUAGES) });
    const { changes } = render({ name: 'language-list', initial: ['fr'] });
    await waitFor(() => expect(screen.getByLabelText('Field')).toBeEnabled());
    await userEvent.click(screen.getByLabelText('Field'));
    await userEvent.click(await screen.findByRole('option', { name: 'German · Deutsch · de' }));
    expect(changes.at(-1)).toEqual(['fr', 'de']);
  });
});

describe('learning-languages', () => {
  const initial = [
    { code: 'fr', transliteration: true, scheme: null },
    { code: 'ja', transliteration: true, scheme: null },
  ];
  const schemes = [
    {
      language: 'ja',
      name: 'Japanese',
      needsTransliteration: true,
      available: true,
      missingExtra: null,
      defaultScheme: 'ja.hepburn',
      schemes: [{ id: 'ja.hepburn', name: 'Hepburn' }, { id: 'ja.kunrei', name: 'Kunrei-shiki' }],
    },
  ];

  it('orders, toggles transliteration only where the script needs it, and never offers the native language', async () => {
    mockApi({ 'GET /api/v1/languages': () => json(MOCK_LANGUAGES), 'GET /api/v1/transliteration/schemes': () => apiError(404, 'not_found') });
    const { changes } = render({ name: 'learning-languages', initial, root: { nativeLanguage: 'en' } });
    await screen.findByText('Japanese · 日本語 · ja');
    const rows = screen.getAllByTestId('learning-language-row');
    expect(within(rows[0]).queryByRole('switch')).not.toBeInTheDocument();
    expect(within(rows[1]).getByRole('switch', { name: 'Transliteration' })).toBeChecked();
    expect(screen.queryByLabelText(/Transliteration scheme/)).not.toBeInTheDocument();

    await userEvent.click(screen.getByRole('button', { name: 'Move item 2 up' }));
    expect((changes.at(-1) as { code: string }[]).map((r) => r.code)).toEqual(['ja', 'fr']);
    await userEvent.click(within(screen.getAllByTestId('learning-language-row')[0]).getByRole('switch'));
    expect((changes.at(-1) as { transliteration: boolean }[])[0].transliteration).toBe(false);

    await userEvent.click(document.getElementById('w') as HTMLElement);
    const options = (await screen.findAllByRole('option')).map((o) => o.textContent);
    expect(options).not.toContain('English · en');
    expect(options).not.toContain('French · français · fr');
    await userEvent.click(screen.getByRole('option', { name: 'Korean · 한국어 · ko' }));
    expect((changes.at(-1) as { code: string }[]).map((r) => r.code)).toEqual(['ja', 'fr', 'ko']);
    await userEvent.click(screen.getByRole('button', { name: 'Remove French' }));
    expect((changes.at(-1) as { code: string }[]).map((r) => r.code)).toEqual(['ja', 'ko']);
  });

  it('reorders by dragging the handle', async () => {
    mockApi({ 'GET /api/v1/languages': () => json(MOCK_LANGUAGES), 'GET /api/v1/transliteration/schemes': () => apiError(404, 'not_found') });
    const { changes } = render({ name: 'learning-languages', initial, root: { nativeLanguage: 'en' } });
    await screen.findByText('Japanese · 日本語 · ja');
    const rows = screen.getAllByTestId('learning-language-row');
    const handle = rows[1].querySelector('[draggable="true"]') as HTMLElement;
    const dataTransfer = { setData: () => undefined, effectAllowed: '' };
    fireEvent.dragStart(handle, { dataTransfer });
    fireEvent.dragOver(rows[0], { dataTransfer });
    fireEvent.drop(rows[0], { dataTransfer });
    expect((changes.at(-1) as { code: string }[]).map((r) => r.code)).toEqual(['ja', 'fr']);
  });

  it('shows the scheme picker once GET /transliteration/schemes exists', async () => {
    mockApi({ 'GET /api/v1/languages': () => json(MOCK_LANGUAGES), 'GET /api/v1/transliteration/schemes': () => json(schemes) });
    const { changes } = render({ name: 'learning-languages', initial, root: { nativeLanguage: 'en' } });
    const picker = await screen.findByPlaceholderText('Default (Hepburn)');
    expect(picker).toHaveAccessibleName('Transliteration scheme for Japanese');
    await userEvent.click(picker);
    await userEvent.click(await screen.findByRole('option', { name: 'Kunrei-shiki' }));
    expect((changes.at(-1) as { scheme: string | null }[])[1].scheme).toBe('ja.kunrei');
  });
});

describe('path-list', () => {
  it('edits paths and picks a folder with the file browser', async () => {
    mockApi({
      'GET /api/v1/filesystem': (request) => {
        const path = new URL(request.url).searchParams.get('path');
        return path
          ? json({ path, parent: null, entries: [{ name: 'tv', path: '/media/tv', type: 'directory', size: null }] })
          : json({ path: null, parent: null, entries: [{ name: 'media', path: '/media', type: 'directory', size: null }, { name: 'clip.mkv', path: '/clip.mkv', type: 'video', size: 1 }] });
      },
    });
    const { changes } = render({ name: 'path-list', initial: ['/media/movies'] });
    expect(screen.getByLabelText('Path 1')).toHaveValue('/media/movies');
    await userEvent.click(screen.getByRole('button', { name: 'Add from folder…' }));
    const dialog = await screen.findByRole('dialog', { name: 'Choose a folder' });
    expect(within(dialog).queryByText('clip.mkv')).not.toBeInTheDocument();
    await userEvent.click(await within(dialog).findByText('media'));
    await userEvent.click(await within(dialog).findByText('tv'));
    await userEvent.click(within(dialog).getByRole('button', { name: 'Use this folder' }));
    expect(changes.at(-1)).toEqual(['/media/movies', '/media/tv']);
    await userEvent.click(screen.getByRole('button', { name: 'Remove item 1' }));
    expect(changes.at(-1)).toEqual(['/media/tv']);
  });

  it('says so while GET /filesystem does not exist yet', async () => {
    mockApi({ 'GET /api/v1/filesystem': () => apiError(404, 'not_found') });
    render({ name: 'path-list', initial: [] });
    await userEvent.click(screen.getByRole('button', { name: 'Add from folder…' }));
    expect(await screen.findByText(/Browsing folders is not available/)).toBeInTheDocument();
  });
});

describe('path-mappings', () => {
  it('adds and edits remote → local rows', async () => {
    const { changes } = render({ name: 'path-mappings', initial: [] });
    await userEvent.click(screen.getByRole('button', { name: 'Add mapping' }));
    await userEvent.type(screen.getByLabelText('Remote path, row 1'), '/tv');
    await userEvent.type(screen.getByLabelText('Local path, row 1'), '/media/tv');
    expect(changes.at(-1)).toEqual([{ remote: '/tv', local: '/media/tv' }]);
    await userEvent.click(screen.getByRole('button', { name: 'Remove item 1' }));
    expect(changes.at(-1)).toEqual([]);
  });

  it('below sm each mapping is a card with labelled remote and local paths', async () => {
    await onMobile(async () => {
      const { changes } = render({ name: 'path-mappings', initial: [{ remote: '/data/tv', local: '/media/tv' }] });
      const card = await screen.findByTestId('mapping-card');
      expect(within(card).getByText('Mapping 1')).toBeInTheDocument();
      expect(within(card).getByText('Remote path')).toBeInTheDocument();
      expect(within(card).getByText('Local path')).toBeInTheDocument();
      await userEvent.click(within(card).getByRole('button', { name: 'Remove item 1' }));
      expect(changes.at(-1)).toEqual([]);
    });
  });
});

/** Runs `body` with every `max-width` media query matching (a 390 px screen). */
async function onMobile(body: () => Promise<void>) {
  const matchMedia = window.matchMedia;
  window.matchMedia = (query: string) => ({ ...matchMedia(query), matches: query.includes('max-width') });
  try {
    await body();
  } finally {
    window.matchMedia = matchMedia;
  }
}

describe('price-table', () => {
  it('adds, edits and removes model prices; unknown cache prices stay null', async () => {
    const schema = translation.properties?.priceTable as JsonSchema;
    const { changes } = render({ name: 'price-table', schema, rootSchema: translation, initial: [] });
    expect(document.getElementById('price-table')).toBeInTheDocument();
    await userEvent.click(screen.getByRole('button', { name: 'Add price' }));
    await userEvent.type(screen.getByLabelText('Model (id or pattern), row 1'), 'claude-test-model');
    await userEvent.clear(screen.getByLabelText('Output, row 1'));
    await userEvent.type(screen.getByLabelText('Output, row 1'), '15');
    expect(changes.at(-1)).toEqual([
      { provider: 'anthropic', model: 'claude-test-model', inputPerMtokUsd: 0, outputPerMtokUsd: 15, cachedInputPerMtokUsd: null, cacheWritePerMtokUsd: null },
    ]);
    await userEvent.click(screen.getAllByLabelText('Provider, row 1')[0]);
    await userEvent.click(await screen.findByRole('option', { name: 'OpenAI-compatible' }));
    expect((changes.at(-1) as { provider: string }[])[0].provider).toBe('openai_compatible');
    await userEvent.click(screen.getByRole('button', { name: 'Remove item 1' }));
    expect(changes.at(-1)).toEqual([]);
  });

  it('below sm each price is a card with labelled inputs and no table', async () => {
    await onMobile(async () => {
      const schema = translation.properties?.priceTable as JsonSchema;
      const row = { provider: 'anthropic', model: 'claude-test-model', inputPerMtokUsd: 3, outputPerMtokUsd: 15, cachedInputPerMtokUsd: null, cacheWritePerMtokUsd: null };
      const { changes } = render({ name: 'price-table', schema, rootSchema: translation, initial: [row] });
      const card = await screen.findByTestId('price-row');
      expect(screen.queryByRole('table')).not.toBeInTheDocument();
      for (const label of ['Price 1', 'Provider', 'Model (id or pattern)', 'Input', 'Output', 'Cached input', 'Cache write']) {
        expect(within(card).getByText(label)).toBeInTheDocument();
      }
      await userEvent.clear(within(card).getByLabelText('Output, row 1'));
      await userEvent.type(within(card).getByLabelText('Output, row 1'), '20');
      expect((changes.at(-1) as { outputPerMtokUsd: number }[])[0].outputPerMtokUsd).toBe(20);
      await userEvent.click(within(card).getByRole('button', { name: 'Remove item 1' }));
      expect(changes.at(-1)).toEqual([]);
    });
  });
});
