import { act, fireEvent, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { notifications } from '@mantine/notifications';
import { keys } from '../../api/keys';
import { bannerStore } from '../../app/banners';
import { apiError, json } from '../../test/utils';
import { mockSettingsSchema, section, SECTIONS } from './fixtures/schema';
import { RESTART_BANNER, SHOW_ADVANCED_KEY } from './SettingsPage';
import { renderSettings, settingsServer } from './testUtils';

type Values = Record<string, unknown>;

afterEach(() => bannerStore.hide(RESTART_BANNER));

const save = () => userEvent.click(screen.getByRole('button', { name: 'Save' }));

describe('tabs render from the schema', () => {
  const TABS: [slug: string, check: () => Promise<unknown>][] = [
    ['general', async () => {
      await screen.findByRole('heading', { level: 2, name: 'Jobs' });
      // The page h1 already says General: the general section gets no second General heading.
      expect(screen.queryByRole('heading', { level: 2, name: 'General' })).not.toBeInTheDocument();
      expect(screen.getByLabelText('Instance name')).toHaveValue('Parlarr');
      expect(screen.getByLabelText('Concurrent jobs')).toHaveValue('2');
    }],
    ['languages', async () => expect(await screen.findAllByTestId('learning-language-row')).toHaveLength(3)],
    ['media-management', async () => {
      expect(await screen.findByLabelText('Path 1')).toHaveValue('/media/movies');
      expect(screen.getByTestId('naming-preview')).toHaveTextContent('Invented Film (2021).fr.learn.ass');
    }],
    ['sources', async () => {
      expect(await screen.findAllByTestId('source-priority-row')).toHaveLength(6); // PR-18 widget
      expect(screen.getByRole('heading', { level: 2, name: 'Processing' })).toBeInTheDocument();
    }],
    ['transcription', async () => expect(await screen.findByLabelText('Server URL')).toHaveValue('http://whisper.lan:8080')],
    ['translation', async () => {
      await screen.findByRole('heading', { level: 2, name: 'Budgets' });
      expect(screen.getAllByTestId('price-row')).toHaveLength(3);
      expect(screen.getByLabelText('Monthly limit')).toHaveAttribute('placeholder', 'No limit');
    }],
    ['transliteration', async () => expect(await screen.findByLabelText('Flag disagreements')).toBeChecked()],
    ['output-style', async () => expect(await screen.findByLabelText('Layout')).toHaveValue('Inline')],
    ['ui', async () => expect(await screen.findByLabelText('Theme')).toHaveValue('Dark')],
  ];

  for (const [slug, check] of TABS) {
    it(`${slug}: every section of the tab renders from the mocked schema`, async () => {
      settingsServer();
      renderSettings(slug);
      await check();
      expect(document.querySelector(`[data-page-id="settings-${slug}"]`)).toBeInTheDocument();
    });
  }

  it('a section added to the schema appears on its tab with no code change', async () => {
    const extra = section('extra_checks', 'Extra checks', 'transcription', 50, { warnOnLongFiles: { type: 'boolean', default: true, description: 'Warn about files longer than four hours.' } });
    settingsServer({}, mockSettingsSchema([...SECTIONS, extra]));
    renderSettings('transcription');
    expect(await screen.findByRole('heading', { level: 2, name: 'Extra checks' })).toBeInTheDocument();
    expect(await screen.findByLabelText('Warn on long files')).toBeInTheDocument();
    expect(screen.getByText('Warn about files longer than four hours.')).toBeInTheDocument();
  });

  it('a tab without sections shows the empty state', async () => {
    settingsServer({}, mockSettingsSchema([]));
    renderSettings('transliteration');
    expect(await screen.findByText('Nothing to configure here yet')).toBeInTheDocument();
  });

  for (const slug of ['transcription', 'media-management']) {
    it(`${slug}: a tab with extensions but no sections still shows the empty state`, async () => {
      settingsServer({}, mockSettingsSchema([]));
      renderSettings(slug);
      expect(await screen.findByText('Nothing to configure here yet')).toBeInTheDocument();
    });
  }

  it('a failing schema shows the error with Retry', async () => {
    settingsServer({ 'GET /api/v1/settings/schema': apiError(500, 'internal_error', 'boom', 'req-9') });
    renderSettings('ui');
    expect(await screen.findByTestId('error-state')).toHaveTextContent('req-9');
    expect(screen.getByRole('button', { name: 'Retry' })).toBeInTheDocument();
  });

  it('a failing section shows a section error while the rest stays usable', async () => {
    settingsServer({ 'GET /api/v1/settings/budgets': apiError(500, 'internal_error') });
    renderSettings('translation');
    expect(await screen.findByText('This section could not be loaded')).toBeInTheDocument();
    expect(await screen.findAllByTestId('price-row')).toHaveLength(3);
  });

  it('"Show advanced" reveals advanced fields and is remembered', async () => {
    settingsServer();
    renderSettings('transcription');
    await screen.findByLabelText('Server URL');
    expect(screen.queryByLabelText('Endpoint path')).not.toBeInTheDocument();
    await userEvent.click(screen.getByRole('switch', { name: 'Show advanced' }));
    expect(screen.getByLabelText('Endpoint path')).toBeInTheDocument();
    expect(localStorage.getItem(SHOW_ADVANCED_KEY)).toBe('true');
  });

  it('opens at the #budgets anchor', async () => {
    settingsServer();
    const scroll = vi.spyOn(Element.prototype, 'scrollIntoView');
    renderSettings('translation#budgets');
    await screen.findByRole('heading', { level: 2, name: 'Budgets' });
    await waitFor(() => expect(scroll).toHaveBeenCalled());
    expect(scroll.mock.contexts.some((el) => (el as Element).id === 'budgets')).toBe(true);
    scroll.mockRestore();
  });
});

describe('saving', () => {
  it('sends the full section; untouched secrets are omitted and the response replaces the form', async () => {
    const server = settingsServer();
    renderSettings('transcription');
    const model = await screen.findByLabelText('Model');
    expect(screen.getByRole('button', { name: 'Save' })).toBeDisabled();
    await userEvent.clear(model);
    await userEvent.type(model, 'large-v3');
    expect(screen.getByText('Unsaved changes')).toBeInTheDocument();
    await save();
    await waitFor(() => expect(server.puts).toHaveLength(1));
    const body = server.puts[0].body as { backend: string; remote: Values; local: Values; vad: boolean };
    expect(body.backend).toBe('remote');
    expect(body.vad).toBe(true);
    expect(body.local).toEqual({ model: 'small', device: 'cpu', beamSize: 5 });
    expect(body.remote.model).toBe('large-v3');
    expect(body.remote).not.toHaveProperty('apiKey');
    expect(body.remote).not.toHaveProperty('apiKeySet');
    await waitFor(() => expect(screen.queryByText('Unsaved changes')).not.toBeInTheDocument());
    expect(screen.getByRole('button', { name: 'Save' })).toBeDisabled();
  });

  it('a typed secret is sent, a cleared one is sent as ""', async () => {
    const server = settingsServer();
    renderSettings('translation');
    const [anthropicKey] = await screen.findAllByLabelText('API key');
    await userEvent.type(anthropicKey, 'sk-ant-test');
    await save();
    await waitFor(() => expect(server.puts).toHaveLength(1));
    expect((server.puts[0].body as { anthropic: Values }).anthropic.apiKey).toBe('sk-ant-test');
    expect(server.values.translation.anthropic).toMatchObject({ apiKey: null, apiKeySet: true });
    await userEvent.click(await screen.findByRole('button', { name: 'Clear' }));
    await save();
    await waitFor(() => expect(server.puts).toHaveLength(2));
    expect((server.puts[1].body as { anthropic: Values }).anthropic.apiKey).toBe('');
    await waitFor(() => expect(screen.getByTestId('settings-translation-anthropic-apiKey-status')).toHaveTextContent('Not set'));
  });

  it('lesson10: the price table and budget caps save from the Translation tab, one section after the other', async () => {
    const server = settingsServer();
    renderSettings('translation');
    await userEvent.clear(await screen.findByLabelText('Output, row 1'));
    await userEvent.type(screen.getByLabelText('Output, row 1'), '12');
    await userEvent.type(screen.getByLabelText('Monthly limit'), '150');
    await save();
    await waitFor(() => expect(server.puts.map((p) => p.section)).toEqual(['translation', 'budgets']));
    expect((server.puts[0].body.priceTable as Values[])[0]).toMatchObject({ model: 'claude-sonnet-example', outputPerMtokUsd: 12 });
    expect(server.puts[1].body).toMatchObject({ pauseOnUnknownPrice: true, jobLimitUsd: 10, monthlyLimitUsd: 150 });
  });

  it('a saved ui section updates the cached copy the shell applies (theme at once)', async () => {
    const server = settingsServer();
    const { queryClient } = renderSettings('ui');
    await userEvent.click(await screen.findByLabelText('Theme'));
    await userEvent.click(await screen.findByRole('option', { name: 'Light' }));
    await save();
    await waitFor(() => expect(server.puts).toHaveLength(1));
    await waitFor(() => expect(queryClient.getQueryData<Values>(keys.settings('ui'))?.theme).toBe('light'));
  });

  it('saving media management warns when Parlarr cannot use a library root; the save still counts (issue #7)', async () => {
    const show = vi.spyOn(notifications, 'show');
    const message = "/media/tv does not exist inside Parlarr's container. Library roots are paths as Parlarr sees them.";
    const server = settingsServer({ 'POST /api/v1/settings/media_management/test': () => json({ ok: false, message, details: {} }) });
    renderSettings('media-management');
    await userEvent.click(await screen.findByLabelText('Also write SRT'));
    await save();
    await waitFor(() => expect(server.puts).toHaveLength(1));
    await waitFor(() =>
      expect(show).toHaveBeenCalledWith(expect.objectContaining({ color: 'yellow', title: 'Parlarr cannot use every library root', message, autoClose: false })),
    );
    expect(show).toHaveBeenCalledWith(expect.objectContaining({ color: 'teal', message: 'Settings saved' }));
    show.mockRestore();
  });

  it('Ctrl/Cmd+S saves while typing in a field', async () => {
    const server = settingsServer();
    renderSettings('ui');
    await userEvent.click(await screen.findByLabelText('Relative dates'));
    await userEvent.keyboard('{Control>}s{/Control}');
    await waitFor(() => expect(server.puts).toHaveLength(1));
    expect(server.puts[0].body.showRelativeDates).toBe(false);
  });

  it('a choice picked fast with the keyboard is the one Ctrl/Cmd+S saves (#107)', async () => {
    // Opening a select with ArrowDown schedules a deferred "highlight the current value" sync.
    // Under load it can run after the next ArrowDown and before Enter; Enter then picked the
    // old value ("Dark") although "Light" was highlighted. Hold those timers back and run the
    // first one in exactly that gap.
    const server = settingsServer();
    renderSettings('ui');
    const theme = await screen.findByLabelText('Theme');
    theme.focus();
    const held: (() => void)[] = [];
    const realSetTimeout = window.setTimeout;
    const spy = vi.spyOn(window, 'setTimeout').mockImplementation(((callback: () => void, delay?: number) => {
      if (delay) return realSetTimeout(callback, delay);
      held.push(callback);
      return 0;
    }) as typeof window.setTimeout);
    try {
      fireEvent.keyDown(theme, { key: 'ArrowDown', code: 'ArrowDown' });
      fireEvent.keyDown(theme, { key: 'ArrowDown', code: 'ArrowDown' });
      expect(screen.getByRole('option', { name: 'Light' })).toHaveAttribute('data-combobox-selected');
      expect(held.length).toBeGreaterThan(0);
      act(() => held.shift()?.());
      fireEvent.keyDown(theme, { key: 'Enter', code: 'Enter' });
    } finally {
      spy.mockRestore();
    }
    act(() => held.splice(0).forEach((callback) => callback()));
    expect(theme).toHaveValue('Light');
    await userEvent.keyboard('{Control>}s{/Control}');
    await waitFor(() => expect(server.puts).toHaveLength(1));
    expect(server.puts[0].body.theme).toBe('light');
  });

  it('Discard reverts the edits', async () => {
    const server = settingsServer();
    renderSettings('ui');
    const relative = await screen.findByLabelText('Relative dates');
    await userEvent.click(relative);
    expect(relative).not.toBeChecked();
    await userEvent.click(screen.getByRole('button', { name: 'Discard' }));
    expect(relative).toBeChecked();
    expect(server.puts).toHaveLength(0);
  });

  it('client-side checks block the save and focus the field', async () => {
    const server = settingsServer();
    renderSettings('general');
    const name = await screen.findByLabelText('Instance name');
    await userEvent.clear(name);
    await save();
    expect(await screen.findByText('At least 1 character')).toBeInTheDocument();
    expect(name).toHaveFocus();
    expect(server.puts).toHaveLength(0);
  });

  it('a 422 puts each message next to its field (details[].loc), the rest in the section alert', async () => {
    const details = [
      { loc: ['body', 'remote', 'baseUrl'], msg: 'Re-enter the key for the new address', type: 'value_error' },
      { loc: ['body', 'remote', 'endpointPath'], msg: 'Must start with /', type: 'value_error' },
    ];
    settingsServer({
      'PUT /api/v1/settings/transcription': json({ code: 'validation_error', message: 'Invalid', details, requestId: 'r1' }, 422),
    });
    renderSettings('transcription');
    const url = await screen.findByLabelText('Server URL');
    await userEvent.clear(url);
    await userEvent.type(url, 'https://whisper.example.org');
    await save();
    expect(await screen.findByText('Re-enter the key for the new address')).toBeInTheDocument();
    expect(url).toHaveAttribute('aria-invalid', 'true');
    expect(url).toHaveFocus();
    // endpointPath is an advanced field that is hidden: its message goes to the section alert.
    expect(screen.getByText('remote.endpointPath: Must start with /').closest('[data-section-alert]')).toHaveTextContent('Some values were not accepted');
    expect(screen.getByText('Unsaved changes')).toBeInTheDocument();
    await userEvent.type(url, '/');
    expect(screen.queryByText('Re-enter the key for the new address')).not.toBeInTheDocument();
  });

  it('a non-422 failure keeps that section dirty, saves the others and shows no success toast', async () => {
    const show = vi.spyOn(notifications, 'show');
    const server = settingsServer({ 'PUT /api/v1/settings/general': apiError(500, 'internal_error', 'disk full', 'req-5') });
    renderSettings('general');
    const name = await screen.findByLabelText('Instance name');
    const jobs = screen.getByLabelText('Concurrent jobs');
    await userEvent.type(name, ' Two');
    await userEvent.clear(jobs);
    await userEvent.type(jobs, '3');
    await save();
    await waitFor(() => expect(server.puts.map((p) => p.section)).toEqual(['jobs']));
    await waitFor(() => expect(show).toHaveBeenCalledWith(expect.objectContaining({ color: 'red' })));
    expect(show).not.toHaveBeenCalledWith(expect.objectContaining({ color: 'teal' }));
    expect(screen.getByText('Unsaved changes')).toBeInTheDocument();
    // Discard drops only the general draft: the jobs change was saved.
    await userEvent.click(screen.getByRole('button', { name: 'Discard' }));
    expect(name).toHaveValue('Parlarr');
    expect(jobs).toHaveValue('3');
    show.mockRestore();
  });

  it('a field with x-restart raises the restart banner; Restart posts /system/restart', async () => {
    const restart = section('server', 'Server', 'general', 30, { workers: { type: 'integer', default: 2, minimum: 1, 'x-restart': true } });
    settingsServer({ 'POST /api/v1/system/restart': new Response(null, { status: 202 }) }, mockSettingsSchema([restart]));
    const { queryClient } = renderSettings('general');
    queryClient.setQueryData(keys.settings('server'), { workers: 2 });
    const workers = await screen.findByLabelText('Workers');
    expect(screen.getByText('Restart required')).toBeInTheDocument();
    await userEvent.clear(workers);
    await userEvent.type(workers, '4');
    await save();
    await waitFor(() => expect(bannerStore.get().map((b) => b.id)).toContain(RESTART_BANNER));
  });
});

describe('Test buttons', () => {
  it('show the success message and details of CheckResult; the unsaved form is sent', async () => {
    const server = settingsServer();
    renderSettings('transcription');
    await userEvent.type(await screen.findByLabelText('Model'), '-q5');
    await userEvent.click(screen.getByRole('button', { name: 'Test' }));
    const result = await screen.findByTestId('test-result');
    expect(result).toHaveTextContent('Test passed');
    expect(result).toHaveTextContent('transcription works');
    expect(result).toHaveTextContent('Audio leaves the local network');
    expect((server.tests[0].body.remote as Values).model).toBe('large-v3-turbo-q5');
    expect(server.tests[0].body.remote).not.toHaveProperty('apiKey');
  });

  it('show the failure message', async () => {
    settingsServer({ 'POST /api/v1/settings/translation/test': json({ ok: false, message: 'Anthropic: 401 invalid x-api-key', details: { status: 401 } }) });
    renderSettings('translation');
    await screen.findAllByTestId('price-row');
    await userEvent.click(screen.getByRole('button', { name: 'Test' }));
    const result = await screen.findByTestId('test-result');
    expect(result).toHaveTextContent('Test failed');
    expect(result).toHaveTextContent('Anthropic: 401 invalid x-api-key');
    expect(result).toHaveAttribute('role', 'alert');
  });

  it('tabs without a tester have no Test button', async () => {
    settingsServer();
    renderSettings('ui');
    await screen.findByLabelText('Theme');
    expect(screen.queryByRole('button', { name: 'Test' })).not.toBeInTheDocument();
  });
});

describe('privacy notice (D14)', () => {
  it('appears when the transcription base URL is a public host', async () => {
    settingsServer();
    renderSettings('transcription');
    const url = await screen.findByLabelText('Server URL');
    expect(screen.queryByTestId('privacy-notice')).not.toBeInTheDocument();
    await userEvent.clear(url);
    await userEvent.type(url, 'https://api.openai.com');
    expect(screen.getByTestId('privacy-notice')).toHaveTextContent('Audio will be sent to api.openai.com');
  });

  it('appears when the Test says audio leaves the network, even for a LAN-looking host', async () => {
    settingsServer({ 'POST /api/v1/settings/transcription/test': json({ ok: true, message: 'ok', details: { audioLeavesLocalNetwork: true } }) });
    renderSettings('transcription');
    await screen.findByLabelText('Server URL');
    await userEvent.click(screen.getByRole('button', { name: 'Test' }));
    expect(await screen.findByTestId('privacy-notice')).toHaveTextContent('whisper.lan:8080');
  });

  it('follows system/status for the saved URL', async () => {
    settingsServer({ 'GET /api/v1/system/status': json({ transcriptionLeavesLocalNetwork: true, port: 9797 }) });
    renderSettings('transcription');
    expect(await screen.findByTestId('privacy-notice')).toBeInTheDocument();
  });
});

describe('local translation server note (issue #10)', () => {
  it('says models on the saved local server are free, under the API URL, until the URL is edited', async () => {
    settingsServer({ 'GET /api/v1/system/status': json({ translationServerLocal: true, port: 9797 }) });
    renderSettings('translation');
    const url = await screen.findByDisplayValue('http://ollama.lan:11434/v1'); // the OpenAI-compatible API URL
    const note = await screen.findByTestId('local-server-note');
    expect(note).toHaveTextContent('Models on this server are treated as free because it is on your network.');
    // Right under the API URL: after its input, before the next field (the API key).
    const [key] = screen.getAllByLabelText('API key').slice(-1);
    expect(url.compareDocumentPosition(note) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect(note.compareDocumentPosition(key) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    await userEvent.type(url, '/other');
    expect(screen.queryByTestId('local-server-note')).not.toBeInTheDocument();
  });

  it('is absent for a server outside the local network', async () => {
    settingsServer();
    renderSettings('translation');
    await screen.findByDisplayValue('http://ollama.lan:11434/v1');
    expect(screen.queryByTestId('local-server-note')).not.toBeInTheDocument();
  });
});

describe('unsaved-change guard', () => {
  it('leaving the tab with edits asks first; Cancel stays, Discard leaves', async () => {
    settingsServer();
    const { router } = renderSettings('ui');
    await userEvent.click(await screen.findByLabelText('Relative dates'));
    act(() => void router.navigate('/settings/general'));
    const dialog = await screen.findByRole('dialog', { name: 'Discard unsaved changes?' });
    await userEvent.click(within(dialog).getByRole('button', { name: 'Cancel' }));
    expect(router.state.location.pathname).toBe('/settings/ui');
    expect(screen.getByLabelText('Relative dates')).not.toBeChecked();
    act(() => void router.navigate('/settings/general'));
    await userEvent.click(await screen.findByRole('button', { name: 'Discard changes' }));
    await waitFor(() => expect(router.state.location.pathname).toBe('/settings/general'));
  });

  it('a clean form leaves without asking', async () => {
    settingsServer();
    const { router } = renderSettings('ui');
    await screen.findByLabelText('Relative dates');
    act(() => void router.navigate('/settings/general'));
    await waitFor(() => expect(router.state.location.pathname).toBe('/settings/general'));
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
  });

  it('closing the browser tab with edits triggers the beforeunload prompt', async () => {
    settingsServer();
    renderSettings('ui');
    await userEvent.click(await screen.findByLabelText('Relative dates'));
    const event = new Event('beforeunload', { cancelable: true });
    window.dispatchEvent(event);
    expect(event.defaultPrevented).toBe(true);
  });
});

describe('changes from another session', () => {
  it('a dirty form keeps its edits and offers Reload', async () => {
    const server = settingsServer();
    const { queryClient } = renderSettings('ui');
    await userEvent.click(await screen.findByLabelText('Relative dates'));
    server.values.ui = { ...server.values.ui, timeFormat: '12h' };
    await act(() => queryClient.invalidateQueries({ queryKey: keys.settings('ui') }));
    expect(await screen.findByText('Changed in another session')).toBeInTheDocument();
    expect(screen.getByLabelText('Relative dates')).not.toBeChecked();
    await userEvent.click(screen.getByRole('button', { name: 'Reload' }));
    expect(screen.getByLabelText('Relative dates')).toBeChecked();
    expect(screen.getByLabelText('Time format')).toHaveValue('12-hour (5:30 PM)');
  });

  it('Keep editing dismisses the notice and keeps the edits', async () => {
    const server = settingsServer();
    const { queryClient } = renderSettings('ui');
    await userEvent.click(await screen.findByLabelText('Relative dates'));
    server.values.ui = { ...server.values.ui, timeFormat: '12h' };
    await act(() => queryClient.invalidateQueries({ queryKey: keys.settings('ui') }));
    await userEvent.click(await screen.findByRole('button', { name: 'Keep editing' }));
    expect(screen.queryByText('Changed in another session')).not.toBeInTheDocument();
    expect(screen.getByLabelText('Relative dates')).not.toBeChecked();
  });
});
