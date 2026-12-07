import { notifications } from '@mantine/notifications';
import { screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it, vi } from 'vitest';
import { apiError, json } from '../../test/utils';
import { lockedUsageSchema, MOCK_LANGUAGES, mockSettingsSchema } from '../settings/fixtures/schema';
import { freeName } from './LibraryStep';
import { pickFields } from './sections';
import { clearProgress, firstUnfinished, markStep, PROGRESS_KEY, readProgress } from './steps';
import { renderSetup, wizardServer, writes } from './testUtils';
import { withoutLocal } from './TranscriptionStep';
import type { JsonSchema } from '../settings/schema';

const next = () => userEvent.click(screen.getByRole('button', { name: 'Save and continue' }));
const skip = () => userEvent.click(screen.getByRole('button', { name: 'Skip for now' }));
const SONARR = { id: 1, kind: 'sonarr', category: 'library', name: 'Sonarr', enabled: true, config: { baseUrl: 'http://sonarr.lan:8989' }, createdAt: '', updatedAt: '' };
const progress = (value: object) => localStorage.setItem(PROGRESS_KEY, JSON.stringify(value));

async function addLanguage(name: string) {
  await userEvent.click(await screen.findByPlaceholderText('Add a language…'));
  await userEvent.click(await screen.findByRole('option', { name: new RegExp(`^${name}`) }));
}

describe('wizard progress', () => {
  it('resumes at the account, then at the first step neither saved nor skipped', () => {
    expect(firstUnfinished({}, false)).toBe('account');
    expect(firstUnfinished({}, true)).toBe('languages');
    expect(firstUnfinished({ languages: 'done', library: 'skipped' }, true)).toBe('transcription');
    expect(firstUnfinished({ languages: 'done', library: 'done', transcription: 'done', translation: 'skipped' }, true)).toBe('finish');
  });

  it('stores outcomes, ignores junk and clears', () => {
    localStorage.setItem(PROGRESS_KEY, JSON.stringify({ languages: 'done', bogus: 'done', library: 'maybe' }));
    expect(readProgress()).toEqual({ languages: 'done' });
    markStep('library', 'skipped');
    expect(readProgress()).toEqual({ languages: 'done', library: 'skipped' });
    clearProgress();
    expect(readProgress()).toEqual({});
    localStorage.setItem(PROGRESS_KEY, '"not an object"');
    expect(readProgress()).toEqual({});
  });
});

describe('pickFields', () => {
  const root = mockSettingsSchema().sections.find((s) => s.name === 'transcription')?.schema as JsonSchema;

  it('keeps only the listed fields, following $refs into nested objects', () => {
    const picked = pickFields(root, ['backend', 'remote.baseUrl', 'remote.model']);
    expect(Object.keys(picked.properties ?? {})).toEqual(['backend', 'remote']);
    expect(Object.keys(picked.properties?.remote.properties ?? {})).toEqual(['baseUrl', 'model']);
    // x-show-if next to the $ref survives, so remote fields still follow the backend choice.
    expect(picked.properties?.remote['x-show-if']).toEqual({ field: 'backend', equals: 'remote' });
    expect(picked.$defs).toBe(root.$defs);
  });

  it('drops the local backend when faster-whisper is not installed', () => {
    expect(withoutLocal(pickFields(root, ['backend'])).properties?.backend.enum).toEqual(['remote', 'none']);
  });

  it('numbers a new connection name when the kind title is taken', () => {
    expect(freeName('Sonarr', [])).toBe('Sonarr');
    expect(freeName('Sonarr', ['Sonarr', 'Sonarr 2'])).toBe('Sonarr 3');
  });
});

describe('SetupWizard guards', () => {
  it('sends /setup to the account step while no account exists, and later steps there too', async () => {
    wizardServer({ account: false });
    const { router } = renderSetup('/setup/finish');
    await waitFor(() => expect(router.state.location.pathname).toBe('/setup/account'));
  });

  it('opens steps only in order: a typed URL past the first unfinished step goes back to it', async () => {
    wizardServer();
    progress({ languages: 'done' });
    const { router } = renderSetup('/setup/finish');
    await waitFor(() => expect(router.state.location.pathname).toBe('/setup/library'));
    expect(await screen.findByRole('heading', { name: 'Connect your library' })).toBeInTheDocument();
  });

  it('after setup every step goes back to the app; unknown steps resume the wizard', async () => {
    const server = wizardServer();
    server.state.wizardCompleted = true;
    const { router } = renderSetup('/setup/languages');
    await waitFor(() => expect(router.state.location.pathname).toBe('/movies'));
  });

  it('shows the boot error with Retry when setup status fails', async () => {
    wizardServer({ overrides: { 'GET /api/v1/setup/status': () => apiError(500, 'internal_error') } });
    renderSetup('/setup/languages');
    expect(await screen.findByRole('button', { name: 'Retry' })).toBeInTheDocument();
  });
});

describe('LanguagesStep', () => {
  it('asks for a learning language, then saves the section and opens the library step', async () => {
    const { calls, puts } = wizardServer();
    const { router } = renderSetup('/setup/languages');
    expect(await screen.findByRole('heading', { name: 'Your languages' })).toHaveFocus();
    await next();
    expect(await screen.findByText('Add at least one language you are learning.')).toBeInTheDocument();
    expect(writes(calls)).toEqual([]);
    await addLanguage('French');
    await next();
    await waitFor(() => expect(router.state.location.pathname).toBe('/setup/library'));
    expect(puts[0]).toMatchObject({ section: 'languages', body: { nativeLanguage: 'en', learningLanguages: [{ code: 'fr', transliteration: true, scheme: null }] } });
    expect(readProgress()).toEqual({ languages: 'done' });
  });

  it('shows a server error that no field owns in the step alert', async () => {
    wizardServer({
      overrides: {
        'PUT /api/v1/settings/languages': () =>
          json({ code: 'validation_error', message: 'x', details: [{ loc: ['body', 'flagAudioLanguages'], msg: 'bad flag', type: 'x' }], requestId: 'r' }, 422),
      },
    });
    renderSetup('/setup/languages');
    await addLanguage('French');
    await next();
    expect(await screen.findByRole('alert')).toHaveTextContent('flagAudioLanguages: bad flag');
  });
});

describe('SectionStep Next', () => {
  it('is disabled while the settings load or failed to load; Back and Skip stay usable', async () => {
    wizardServer({ overrides: { 'GET /api/v1/settings/media_management': () => apiError(500, 'internal_error') } });
    progress({ languages: 'done' });
    renderSetup('/setup/library');
    expect(await screen.findByRole('button', { name: 'Save and continue' })).toBeDisabled();
    expect(await screen.findByRole('button', { name: 'Retry' })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Save and continue' })).toBeDisabled();
    expect(screen.getByRole('button', { name: 'Back' })).toBeEnabled();
    expect(screen.getByRole('button', { name: 'Skip for now' })).toBeEnabled();
  });
});

describe('LibraryStep', () => {
  it('adds Sonarr with Test, uses a root folder as library root and saves media management', async () => {
    const { calls, puts, posted } = wizardServer();
    progress({ languages: 'done' });
    const { router } = renderSetup('/setup/library');
    await screen.findByRole('heading', { name: 'Connect your library' });
    await next();
    expect(await screen.findByText('Add at least one library root, or skip this step for now.')).toBeInTheDocument();

    await userEvent.click(screen.getByRole('button', { name: 'Add Sonarr' }));
    const form = screen.getByTestId('setup-new-connection');
    await userEvent.click(within(form).getByRole('button', { name: 'Save' }));
    expect(within(form).getByText('Required')).toBeInTheDocument();
    await userEvent.type(within(form).getByRole('textbox', { name: /^URL/ }), 'http://sonarr.lan:8989');
    await userEvent.type(within(form).getByLabelText('API key'), 'k1');
    await userEvent.click(within(form).getByRole('button', { name: 'Test' }));
    expect(await within(form).findByText('Sonarr 4.0.15 answered')).toBeInTheDocument();
    await userEvent.click(within(form).getByRole('button', { name: 'Save' }));
    expect(await screen.findByTestId('setup-connection')).toHaveTextContent('sonarr.lan:8989');
    expect(posted[0]).toMatchObject({ kind: 'sonarr', name: 'Sonarr', enabled: true, config: { baseUrl: 'http://sonarr.lan:8989', apiKey: 'k1', syncEnabled: true } });

    const folders = await screen.findAllByTestId('setup-root-folder');
    expect(folders).toHaveLength(5);
    expect(within(folders[2]).getByText('Not accessible from Parlarr')).toBeInTheDocument();
    // A folder Parlarr cannot read cannot become a library root; the row says how to fix it.
    expect(within(folders[2]).queryByRole('button', { name: 'Use as library root' })).not.toBeInTheDocument();
    expect(within(folders[2]).getByText(/Parlarr cannot find or read \/archive\/tv inside its container/)).toBeInTheDocument();
    await userEvent.click(within(folders[1]).getByRole('button', { name: 'Use as library root' }));
    expect(within(folders[1]).getByText('Library root')).toBeInTheDocument();
    await next();
    await waitFor(() => expect(router.state.location.pathname).toBe('/setup/transcription'));
    expect(puts.at(-1)).toMatchObject({ section: 'media_management', body: { libraryRoots: ['/media/tv-kids'] } });
    await waitFor(() =>
      expect(writes(calls)).toEqual(['POST /connections/test', 'POST /connections', 'PUT /settings/media_management', 'POST /settings/media_management/test']),
    );
  });

  it("root folders show Parlarr's own check, and the app's flag only as the app's view (issue #7)", async () => {
    const folders = [
      // Sonarr reaches it, but Parlarr's container mounts the media elsewhere.
      { path: '/Video/TV', localPath: '/Video/TV', accessible: true, readable: false, writable: false, inLibraryRoots: false },
      { path: '/tv', localPath: '/data/media/tv', accessible: true, readable: true, writable: false, inLibraryRoots: false },
      { path: '/films', localPath: '/data/media/films', accessible: false, readable: true, writable: true, inLibraryRoots: false },
      // A path mapping turns Sonarr's /shows into a local path that is not mounted.
      { path: '/shows', localPath: '/data/media/shows', accessible: true, readable: false, writable: false, inLibraryRoots: false },
    ];
    wizardServer({ overrides: { 'GET /api/v1/connections/1/rootfolders': () => json(folders) } });
    progress({ languages: 'done' });
    renderSetup('/setup/library');
    await userEvent.click(await screen.findByRole('button', { name: 'Add Sonarr' }));
    const form = screen.getByTestId('setup-new-connection');
    await userEvent.type(within(form).getByRole('textbox', { name: /^URL/ }), 'http://sonarr.lan:8989');
    await userEvent.click(within(form).getByRole('button', { name: 'Save' }));
    const [unmounted, readOnly, appView, mapped] = await screen.findAllByTestId('setup-root-folder');
    expect(within(unmounted).getByText('Not accessible from Parlarr')).toBeInTheDocument();
    expect(within(unmounted).getByText(/Parlarr cannot find or read \/Video\/TV inside its container\. Sonarr uses this path/)).toBeInTheDocument();
    expect(within(unmounted).queryByRole('button', { name: 'Use as library root' })).not.toBeInTheDocument();
    expect(within(unmounted).queryByText('Not accessible from Sonarr')).not.toBeInTheDocument();
    expect(within(readOnly).getByText('Parlarr cannot write here')).toBeInTheDocument();
    expect(within(readOnly).getByText(/cannot write subtitles into it/)).toBeInTheDocument();
    expect(within(readOnly).getByRole('button', { name: 'Use as library root' })).toBeInTheDocument();
    expect(within(appView).getByText('Not accessible from Sonarr')).toBeInTheDocument();
    expect(within(appView).queryByText('Not accessible from Parlarr')).not.toBeInTheDocument();
    expect(within(appView).getByRole('button', { name: 'Use as library root' })).toBeInTheDocument();
    // Mapped: the hint names Sonarr's path and the mapped local path separately.
    expect(
      within(mapped).getByText(
        "Sonarr uses /shows, and a path mapping turns it into /data/media/shows, which Parlarr cannot find or read inside its container. Mount the media at /data/media/shows in Parlarr's container, or fix the path mapping below.",
      ),
    ).toBeInTheDocument();
  });

  it('saving a library root Parlarr cannot read warns and still moves on (issue #7)', async () => {
    const show = vi.spyOn(notifications, 'show');
    const message = '/media/tv-kids does not exist inside Parlarr\'s container. Library roots are paths as Parlarr sees them.';
    let checked: unknown = null;
    wizardServer({
      overrides: {
        'POST /api/v1/settings/media_management/test': async (request) => {
          checked = await request.json();
          return json({ ok: false, message, details: {} });
        },
      },
    });
    progress({ languages: 'done' });
    const { router } = renderSetup('/setup/library');
    await userEvent.click(await screen.findByRole('button', { name: 'Add Sonarr' }));
    const form = screen.getByTestId('setup-new-connection');
    await userEvent.type(within(form).getByRole('textbox', { name: /^URL/ }), 'http://sonarr.lan:8989');
    await userEvent.click(within(form).getByRole('button', { name: 'Save' }));
    const folders = await screen.findAllByTestId('setup-root-folder');
    await userEvent.click(within(folders[1]).getByRole('button', { name: 'Use as library root' }));
    await next();
    await waitFor(() => expect(router.state.location.pathname).toBe('/setup/transcription'));
    await waitFor(() =>
      expect(show).toHaveBeenCalledWith(expect.objectContaining({ color: 'yellow', title: 'Parlarr cannot use every library root', message, autoClose: false })),
    );
    expect(checked).toMatchObject({ libraryRoots: ['/media/tv-kids'] }); // the saved section
    show.mockRestore();
  });

  it('Enter in the connection form saves the connection, not the step', async () => {
    const { calls } = wizardServer();
    progress({ languages: 'done' });
    renderSetup('/setup/library');
    await userEvent.click(await screen.findByRole('button', { name: 'Add Radarr' }));
    const form = screen.getByTestId('setup-new-connection');
    await userEvent.type(within(form).getByRole('textbox', { name: /^URL/ }), 'http://radarr.lan:7878{Enter}');
    await waitFor(() => expect(writes(calls)).toEqual(['POST /connections']));
  });

  it('a failed Test shows the reason; Skip moves on without saving', async () => {
    const { calls } = wizardServer({ overrides: { 'POST /api/v1/connections/test': () => json({ ok: false, message: 'Sonarr answered 401', details: {} }) } });
    progress({ languages: 'done' });
    const { router } = renderSetup('/setup/library');
    await userEvent.click(await screen.findByRole('button', { name: 'Add Sonarr' }));
    const form = screen.getByTestId('setup-new-connection');
    await userEvent.type(within(form).getByRole('textbox', { name: /^URL/ }), 'http://sonarr.lan:8989');
    await userEvent.click(within(form).getByRole('button', { name: 'Test' }));
    expect(await within(form).findByRole('alert')).toHaveTextContent('Sonarr answered 401');
    await skip();
    await waitFor(() => expect(router.state.location.pathname).toBe('/setup/transcription'));
    expect(readProgress()).toEqual({ languages: 'done', library: 'skipped' });
    expect(writes(calls)).toEqual(['POST /connections/test']);
  });
});

describe('LibraryStep connection errors', () => {
  async function saveSonarr() {
    progress({ languages: 'done' });
    renderSetup('/setup/library');
    await userEvent.click(await screen.findByRole('button', { name: 'Add Sonarr' }));
    const form = screen.getByTestId('setup-new-connection');
    await userEvent.type(within(form).getByRole('textbox', { name: /^URL/ }), 'http://sonarr.lan:8989');
    await userEvent.click(within(form).getByRole('button', { name: 'Save' }));
    return form;
  }

  it('a 409 marks the name as taken', async () => {
    wizardServer({ overrides: { 'POST /api/v1/connections': () => apiError(409, 'conflict', 'A connection with this name already exists') } });
    const form = await saveSonarr();
    expect(await within(form).findByText('Another connection already uses this name')).toBeInTheDocument();
    expect(within(form).getByRole('textbox', { name: /^Name/ })).toHaveAttribute('aria-invalid', 'true');
  });

  it('a 422 on config.* lands on the field without the config prefix', async () => {
    wizardServer({
      overrides: {
        'POST /api/v1/connections': () =>
          json({ code: 'validation_error', message: 'x', details: [{ loc: ['body', 'config', 'baseUrl'], msg: 'Not a reachable URL', type: 'x' }], requestId: 'r' }, 422),
      },
    });
    const form = await saveSonarr();
    expect(await within(form).findByText('Not a reachable URL')).toBeInTheDocument();
    expect(within(form).getByRole('textbox', { name: /^URL/ })).toHaveAttribute('aria-invalid', 'true');
    expect(within(form).queryByRole('alert')).not.toBeInTheDocument();
  });
});

describe('TranscriptionStep', () => {
  it('hides local without faster-whisper, tests the unsaved values and warns when audio leaves the LAN', async () => {
    const { tests, puts } = wizardServer();
    progress({ languages: 'done', library: 'skipped' });
    const { router } = renderSetup('/setup/transcription');
    const url = await screen.findByRole('textbox', { name: 'Server URL' });
    await userEvent.click(screen.getByLabelText('Backend'));
    expect(screen.queryByRole('option', { name: 'Local (faster-whisper)' })).not.toBeInTheDocument();
    await userEvent.keyboard('{Escape}');
    await userEvent.type(url, 'https://api.example-whisper.com');
    expect(screen.getByTestId('privacy-notice')).toHaveTextContent('api.example-whisper.com');
    await userEvent.click(screen.getByRole('button', { name: 'Test' }));
    expect(await screen.findByTestId('test-result')).toHaveTextContent('transcription works');
    expect(tests[0]).toMatchObject({ section: 'transcription', body: { backend: 'remote', remote: { baseUrl: 'https://api.example-whisper.com' } } });
    await next();
    await waitFor(() => expect(router.state.location.pathname).toBe('/setup/translation'));
    expect(puts[0].section).toBe('transcription');
  });

  it('offers local when the image has faster-whisper', async () => {
    wizardServer({ localWhisper: true });
    progress({ languages: 'done', library: 'skipped' });
    renderSetup('/setup/transcription');
    await userEvent.click(await screen.findByLabelText('Backend'));
    expect(await screen.findByRole('option', { name: 'Local (faster-whisper)' })).toBeInTheDocument();
  });
});

describe('TranslationStep', () => {
  it('switches provider, tests, and saves translation and budgets', async () => {
    const { calls, puts, tests } = wizardServer();
    progress({ languages: 'done', library: 'skipped', transcription: 'skipped' });
    const { router } = renderSetup('/setup/translation');
    const openai = await screen.findByLabelText('OpenAI-compatible');
    expect(screen.queryByRole('textbox', { name: 'API URL' })).not.toBeInTheDocument();
    await userEvent.click(openai);
    expect(screen.getByRole('textbox', { name: 'API URL' })).toBeInTheDocument();
    const model = screen.getByRole('combobox', { name: /Translation model/ });
    await userEvent.clear(model);
    await next();
    expect(await screen.findByText('Required')).toBeInTheDocument();
    await userEvent.type(model, 'local-translator-8b');
    await userEvent.click(screen.getByRole('button', { name: 'Test' }));
    expect(await screen.findByTestId('test-result')).toHaveTextContent('translation works');
    expect(tests[0].body).toMatchObject({ models: { translation: { provider: 'openai_compatible', model: 'local-translator-8b' } } });
    await userEvent.clear(screen.getByRole('textbox', { name: 'Daily limit' }));
    await next();
    await waitFor(() => expect(router.state.location.pathname).toBe('/setup/finish'));
    expect(writes(calls)).toEqual(['POST /settings/translation/test', 'PUT /settings/translation', 'PUT /settings/budgets']);
    expect(puts.find((p) => p.section === 'budgets')?.body).toMatchObject({ jobLimitUsd: 10, dailyLimitUsd: null });
  });

  it("offers the chosen provider's models from the server's list", async () => {
    const { calls } = wizardServer();
    progress({ languages: 'done', library: 'skipped', transcription: 'skipped' });
    renderSetup('/setup/translation');
    const model = await screen.findByRole('combobox', { name: /Translation model/ });
    await userEvent.click(model);
    await userEvent.click(await screen.findByRole('option', { name: /claude-haiku-example/ }));
    expect(model).toHaveValue('claude-haiku-example');
    const asked = calls.filter((c) => c.url.includes('/settings/translation/models'));
    expect(new URL(asked[0].url).searchParams.get('provider')).toBe('anthropic');
  });
});

describe('TranslationStep Anthropic base URL (issue #100)', () => {
  it('is an optional advanced field; the Test and the save send it', async () => {
    const { puts, tests } = wizardServer();
    progress({ languages: 'done', library: 'skipped', transcription: 'skipped' });
    const { router } = renderSetup('/setup/translation');
    const toggle = await screen.findByRole('switch', { name: 'Show advanced' });
    expect(screen.queryByRole('textbox', { name: /API URL/ })).not.toBeInTheDocument();
    await userEvent.click(toggle);
    const url = screen.getByRole('textbox', { name: /API URL/ });
    expect(url).toHaveValue('https://api.anthropic.com');
    expect(screen.getByText('Advanced')).toBeInTheDocument();
    await userEvent.clear(url);
    await userEvent.type(url, 'https://llm-gateway.lan/anthropic');
    await userEvent.click(screen.getByRole('button', { name: 'Test' }));
    expect(await screen.findByTestId('test-result')).toHaveTextContent('translation works');
    expect(tests[0].body).toMatchObject({ anthropic: { baseUrl: 'https://llm-gateway.lan/anthropic' } });
    await next();
    await waitFor(() => expect(router.state.location.pathname).toBe('/setup/finish'));
    expect(puts.find((p) => p.section === 'translation')?.body).toMatchObject({ anthropic: { baseUrl: 'https://llm-gateway.lan/anthropic' } });
  });

  it('opens by itself when a non-default URL is saved, and a server error lands on the field', async () => {
    const server = wizardServer({
      overrides: { 'PUT /api/v1/settings/translation': () =>
          json({ code: 'validation_error', message: 'x', details: [{ loc: ['body', 'anthropic', 'baseUrl'], msg: 'Not a valid URL', type: 'x' }], requestId: 'r' }, 422) },
    });
    server.values.translation = { ...server.values.translation, anthropic: { ...(server.values.translation.anthropic as object), baseUrl: 'http://proxy.lan:8080' } };
    progress({ languages: 'done', library: 'skipped', transcription: 'skipped' });
    renderSetup('/setup/translation');
    const url = await screen.findByRole('textbox', { name: /API URL/ });
    expect(url).toHaveValue('http://proxy.lan:8080');
    await userEvent.click(screen.getByRole('switch', { name: 'Show advanced' }));
    expect(screen.queryByRole('textbox', { name: /API URL/ })).not.toBeInTheDocument();
    await next();
    // The field with the error shows again, whatever the switch says.
    expect(await screen.findByText('Not a valid URL')).toBeInTheDocument();
    expect(screen.getByRole('textbox', { name: /API URL/ })).toHaveAttribute('aria-invalid', 'true');
  });

  it('the OpenAI-compatible provider has no advanced switch', async () => {
    wizardServer();
    progress({ languages: 'done', library: 'skipped', transcription: 'skipped' });
    renderSetup('/setup/translation');
    await userEvent.click(await screen.findByLabelText('OpenAI-compatible'));
    expect(screen.queryByRole('switch', { name: 'Show advanced' })).not.toBeInTheDocument();
  });
});

describe('Save and continue after a failed Test (issue #100)', () => {
  const failing = { 'POST /api/v1/settings/translation/test': () => json({ ok: false, message: 'Anthropic rejected the key', details: {} }) };

  it('asks first; Cancel stays on the step without saving, Continue anyway saves and moves on', async () => {
    const { calls } = wizardServer({ overrides: failing });
    progress({ languages: 'done', library: 'skipped', transcription: 'skipped' });
    const { router } = renderSetup('/setup/translation');
    await userEvent.click(await screen.findByRole('button', { name: 'Test' }));
    expect(await screen.findByTestId('test-result')).toHaveTextContent('Anthropic rejected the key');
    await next();
    const dialog = await screen.findByRole('dialog', { name: 'Continue without a working connection?' });
    expect(dialog).toHaveTextContent('The test failed. Continue anyway?');
    expect(dialog).toHaveTextContent('Settings → Translation');
    await userEvent.click(within(dialog).getByRole('button', { name: 'Cancel' }));
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument());
    expect(router.state.location.pathname).toBe('/setup/translation');
    expect(writes(calls)).toEqual(['POST /settings/translation/test']);
    await next();
    await userEvent.click(within(await screen.findByRole('dialog')).getByRole('button', { name: 'Continue anyway' }));
    await waitFor(() => expect(router.state.location.pathname).toBe('/setup/finish'));
    expect(writes(calls)).toEqual(['POST /settings/translation/test', 'PUT /settings/translation', 'PUT /settings/budgets']);
  });

  it('Skip still moves on without asking', async () => {
    const { calls } = wizardServer({ overrides: failing });
    progress({ languages: 'done', library: 'skipped', transcription: 'skipped' });
    const { router } = renderSetup('/setup/translation');
    await userEvent.click(await screen.findByRole('button', { name: 'Test' }));
    await screen.findByTestId('test-result');
    await skip();
    await waitFor(() => expect(router.state.location.pathname).toBe('/setup/finish'));
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    expect(writes(calls)).toEqual(['POST /settings/translation/test']);
  });

  it('a passed Test or a failed transcription Test with backend none does not ask', async () => {
    const { puts } = wizardServer({ overrides: { 'POST /api/v1/settings/transcription/test': () => json({ ok: false, message: 'connection refused', details: {} }) } });
    progress({ languages: 'done', library: 'skipped' });
    const { router } = renderSetup('/setup/transcription');
    await userEvent.type(await screen.findByRole('textbox', { name: 'Server URL' }), 'http://whisper.lan:8080');
    await userEvent.click(screen.getByRole('button', { name: 'Test' }));
    expect(await screen.findByTestId('test-result')).toHaveTextContent('connection refused');
    await next();
    expect(await screen.findByRole('dialog', { name: 'Continue without a working connection?' })).toBeInTheDocument();
    await userEvent.click(screen.getByRole('button', { name: 'Cancel' }));
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument());
    await userEvent.click(screen.getByLabelText('Backend'));
    await userEvent.click(await screen.findByRole('option', { name: 'None' }));
    await next();
    await waitFor(() => expect(router.state.location.pathname).toBe('/setup/translation'));
    expect(puts[0]).toMatchObject({ section: 'transcription', body: { backend: 'none' } });
    // The translation Test of the fake server passes: Next saves without asking.
    await userEvent.click(await screen.findByRole('button', { name: 'Test' }));
    expect(await screen.findByTestId('test-result')).toHaveTextContent('translation works');
    await next();
    await waitFor(() => expect(router.state.location.pathname).toBe('/setup/finish'));
  });

  it('a failed remote Test does not ask after a switch to another backend that was not tested', async () => {
    const { puts } = wizardServer({ localWhisper: true, overrides: { 'POST /api/v1/settings/transcription/test': () => json({ ok: false, message: 'connection refused', details: {} }) } });
    progress({ languages: 'done', library: 'skipped' });
    const { router } = renderSetup('/setup/transcription');
    await userEvent.type(await screen.findByRole('textbox', { name: 'Server URL' }), 'http://whisper.lan:8080');
    await userEvent.click(screen.getByRole('button', { name: 'Test' }));
    expect(await screen.findByTestId('test-result')).toHaveTextContent('connection refused');
    await userEvent.click(screen.getByLabelText('Backend'));
    await userEvent.click(await screen.findByRole('option', { name: 'Local (faster-whisper)' }));
    expect(screen.queryByTestId('test-result')).not.toBeInTheDocument();
    await next();
    await waitFor(() => expect(router.state.location.pathname).toBe('/setup/translation'));
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    expect(puts[0]).toMatchObject({ section: 'transcription', body: { backend: 'local' } });
  });
});

describe('FinishStep', () => {
  it('summarises, shows the API key and webhook, completes setup, syncs and opens the library', async () => {
    const server = wizardServer();
    server.values.languages.learningLanguages = [{ code: 'ja', transliteration: true, scheme: null }];
    server.connections.push(SONARR);
    progress({ languages: 'done', library: 'done', transcription: 'skipped', translation: 'done' });
    const { router } = renderSetup('/setup');
    const summary = await screen.findByTestId('setup-summary');
    expect(summary).toHaveTextContent('English → Japanese');
    expect(summary).toHaveTextContent('Skipped. You can finish this later in Settings → Transcription.');
    expect(summary).toHaveTextContent('Job $10.00 · Day $25.00 · Month no limit');
    expect(screen.getByLabelText('API key')).toHaveValue('•'.repeat(32));
    expect(await screen.findByLabelText('Webhook URL for Sonarr')).toHaveValue(`http://parlarr.lan:9797/api/v1/webhook/sonarr?apikey=${'•'.repeat(12)}`);
    expect(screen.getByText('In Sonarr, add it under Settings → Connect → Webhook so new imports are processed automatically.')).toBeInTheDocument();
    expect(screen.getByLabelText('Start a library sync now')).toBeChecked();
    await userEvent.click(screen.getByRole('button', { name: 'Finish setup' }));
    await waitFor(() => expect(router.state.location.pathname).toBe('/movies'));
    expect(writes(server.calls)).toEqual(['POST /setup/complete', 'POST /library/sync']);
    expect(localStorage.getItem(PROGRESS_KEY)).toBeNull();
  });

  it('without a server the sync is off; a failed complete keeps the step with the message', async () => {
    let fail = true;
    const server = wizardServer({
      overrides: { 'POST /api/v1/setup/complete': () => (fail ? apiError(500, 'internal_error') : json({ setupRequired: false, wizardCompleted: true, authMethod: 'forms' })) },
    });
    progress({ languages: 'done', library: 'skipped', transcription: 'skipped', translation: 'skipped' });
    const { router } = renderSetup('/setup/finish');
    expect(await screen.findByLabelText('Start a library sync now')).toBeDisabled();
    await userEvent.click(screen.getByRole('button', { name: 'Finish setup' }));
    expect(await screen.findByRole('alert')).toHaveTextContent('Something went wrong on the server');
    fail = false;
    await userEvent.click(screen.getByRole('button', { name: 'Finish setup' }));
    await waitFor(() => expect(router.state.location.pathname).toBe('/movies'));
    expect(writes(server.calls)).toEqual(['POST /setup/complete', 'POST /setup/complete']);
  });

  it('a failed library sync shows a toast and setup still finishes', async () => {
    const show = vi.spyOn(notifications, 'show');
    const server = wizardServer({ overrides: { 'POST /api/v1/library/sync': () => apiError(500, 'internal_error') } });
    server.connections.push(SONARR);
    progress({ languages: 'done', library: 'done', transcription: 'skipped', translation: 'skipped' });
    const { router } = renderSetup('/setup/finish');
    await userEvent.click(await screen.findByRole('button', { name: 'Finish setup' }));
    await waitFor(() => expect(router.state.location.pathname).toBe('/movies'));
    expect(writes(server.calls)).toEqual(['POST /setup/complete', 'POST /library/sync']);
    expect(show).toHaveBeenCalledWith(expect.objectContaining({ title: 'The library sync did not start', color: 'red' }));
    show.mockRestore();
  });

  it('unticking the sync finishes without starting one', async () => {
    const server = wizardServer();
    server.connections.push(SONARR);
    progress({ languages: 'done', library: 'done', transcription: 'skipped', translation: 'skipped' });
    const { router } = renderSetup('/setup/finish');
    const sync = await screen.findByLabelText('Start a library sync now');
    await userEvent.click(sync);
    expect(sync).not.toBeChecked();
    await userEvent.click(screen.getByRole('button', { name: 'Finish setup' }));
    await waitFor(() => expect(router.state.location.pathname).toBe('/movies'));
    expect(writes(server.calls)).toEqual(['POST /setup/complete']);
  });

  it.each([
    ['/api/v1/connections', () => json([])],
    ['/api/v1/languages', () => json(MOCK_LANGUAGES)],
    ['/api/v1/settings/budgets', () => json({ jobLimitUsd: 10, dailyLimitUsd: null, monthlyLimitUsd: null })],
  ])('shows the error with Retry instead of the summary when %s fails', async (path, ok) => {
    let fail = true;
    wizardServer({ overrides: { [`GET ${path}`]: () => (fail ? apiError(500, 'internal_error') : ok()) } });
    progress({ languages: 'done', library: 'skipped', transcription: 'skipped', translation: 'skipped' });
    renderSetup('/setup/finish');
    expect(await screen.findByTestId('error-state')).toHaveTextContent('Something went wrong on the server');
    expect(screen.queryByTestId('setup-summary')).not.toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Finish setup' })).toBeDisabled();
    expect(screen.getByRole('button', { name: 'Back' })).toBeEnabled();
    fail = false;
    await userEvent.click(screen.getByRole('button', { name: 'Retry' }));
    expect(await screen.findByTestId('setup-summary')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Finish setup' })).toBeEnabled();
  });

  it('Finish stays disabled while the summary loads, so the default sync is not skipped', async () => {
    let release!: () => void;
    const server = wizardServer({ overrides: { 'GET /api/v1/connections': () => new Promise<Response>((resolve) => (release = () => resolve(json([SONARR])))) } });
    progress({ languages: 'done', library: 'done', transcription: 'skipped', translation: 'skipped' });
    renderSetup('/setup/finish');
    // Wait for the step itself: the boot splash is a "Loading…" status too.
    expect(await screen.findByRole('button', { name: 'Finish setup' })).toBeDisabled();
    expect(screen.getByRole('status', { name: 'Loading…' })).toBeInTheDocument();
    release();
    expect(await screen.findByLabelText('Start a library sync now')).toBeChecked();
    expect(screen.getByRole('button', { name: 'Finish setup' })).toBeEnabled();
    expect(writes(server.calls)).toEqual([]);
  });

  it('anonymous usage is on by default; turning it off saves general before completing setup', async () => {
    const server = wizardServer();
    progress({ languages: 'done', library: 'skipped', transcription: 'skipped', translation: 'skipped' });
    const { router } = renderSetup('/setup/finish');
    const toggle = await screen.findByLabelText('Send anonymous usage data');
    expect(toggle).toBeChecked();
    expect(screen.getByText('A daily anonymous ping shows the developer how many people use Parlarr and which versions to support.')).toBeInTheDocument();
    const disclosure = screen.getByRole('button', { name: 'What is sent' });
    disclosure.focus();
    await userEvent.keyboard('{Enter}');
    expect(disclosure).toHaveAttribute('aria-expanded', 'true');
    expect(screen.getByText('The Parlarr version')).toBeInTheDocument();
    toggle.focus();
    await userEvent.keyboard(' ');
    expect(toggle).not.toBeChecked();
    await userEvent.click(screen.getByRole('button', { name: 'Finish setup' }));
    await waitFor(() => expect(router.state.location.pathname).toBe('/movies'));
    expect(writes(server.calls)).toEqual(['PUT /settings/general', 'POST /setup/complete']);
    expect(server.puts[0].body).toMatchObject({ anonymousUsage: false, instanceName: 'Parlarr' });
  });

  it('Back asks before dropping a changed usage switch', async () => {
    const server = wizardServer();
    progress({ languages: 'done', library: 'skipped', transcription: 'skipped', translation: 'skipped' });
    const { router } = renderSetup('/setup/finish');
    await userEvent.click(await screen.findByLabelText('Send anonymous usage data'));
    await userEvent.click(screen.getByRole('button', { name: 'Back' }));
    expect(await screen.findByText('This step has changes that are not saved. Leave it and discard them?')).toBeInTheDocument();
    await userEvent.click(screen.getByRole('button', { name: 'Cancel' }));
    expect(router.state.location.pathname).toBe('/setup/finish');
    expect(screen.getByLabelText('Send anonymous usage data')).not.toBeChecked();
    await userEvent.click(screen.getByRole('button', { name: 'Back' }));
    await userEvent.click(await screen.findByRole('button', { name: 'Discard changes' }));
    await waitFor(() => expect(router.state.location.pathname).toBe('/setup/translation'));
    expect(writes(server.calls)).toEqual([]);
  });

  it('a failed save of the usage setting keeps the step with the message and does not complete setup', async () => {
    const server = wizardServer({ overrides: { 'PUT /api/v1/settings/general': () => apiError(500, 'internal_error') } });
    progress({ languages: 'done', library: 'skipped', transcription: 'skipped', translation: 'skipped' });
    const { router } = renderSetup('/setup/finish');
    await userEvent.click(await screen.findByLabelText('Send anonymous usage data'));
    await userEvent.click(screen.getByRole('button', { name: 'Finish setup' }));
    expect(await screen.findByRole('alert')).toHaveTextContent('Something went wrong on the server');
    expect(router.state.location.pathname).toBe('/setup/finish');
    expect(writes(server.calls)).toEqual(['PUT /settings/general']);
  });

  it('PARLARR_ANONYMOUS_USAGE=false shows the switch off and read-only; finishing saves nothing extra', async () => {
    const server = wizardServer({ overrides: { 'GET /api/v1/settings/schema': () => json(lockedUsageSchema()) } });
    progress({ languages: 'done', library: 'skipped', transcription: 'skipped', translation: 'skipped' });
    const { router } = renderSetup('/setup/finish');
    const toggle = await screen.findByLabelText('Send anonymous usage data');
    expect(toggle).not.toBeChecked();
    expect(toggle).toBeDisabled();
    expect(screen.getByTestId('usage-locked')).toHaveTextContent('PARLARR_ANONYMOUS_USAGE=false');
    await userEvent.click(screen.getByRole('button', { name: 'Finish setup' }));
    await waitFor(() => expect(router.state.location.pathname).toBe('/movies'));
    expect(writes(server.calls)).toEqual(['POST /setup/complete']);
  });

  it('shows the error with Retry when the settings schema fails, then the switch', async () => {
    let fail = true;
    wizardServer({ overrides: { 'GET /api/v1/settings/schema': () => (fail ? apiError(500, 'internal_error') : json(mockSettingsSchema())) } });
    progress({ languages: 'done', library: 'skipped', transcription: 'skipped', translation: 'skipped' });
    renderSetup('/setup/finish');
    expect(await screen.findByTestId('error-state')).toHaveTextContent('Something went wrong on the server');
    expect(screen.getByRole('button', { name: 'Finish setup' })).toBeDisabled();
    fail = false;
    await userEvent.click(screen.getByRole('button', { name: 'Retry' }));
    expect(await screen.findByLabelText('Send anonymous usage data')).toBeChecked();
    expect(screen.getByRole('button', { name: 'Finish setup' })).toBeEnabled();
  });

  it('Back from the summary opens the previous step', async () => {
    wizardServer();
    progress({ languages: 'done', library: 'skipped', transcription: 'skipped', translation: 'skipped' });
    const { router } = renderSetup('/setup/finish');
    await userEvent.click(await screen.findByRole('button', { name: 'Back' }));
    await waitFor(() => expect(router.state.location.pathname).toBe('/setup/translation'));
  });
});

describe('unsaved changes', () => {
  it('Back asks before discarding edits; Cancel stays, Discard leaves', async () => {
    const { calls } = wizardServer();
    progress({ languages: 'done', library: 'skipped', transcription: 'skipped' });
    const { router } = renderSetup('/setup/translation');
    await userEvent.type(await screen.findByLabelText('API key'), 'sk-invented');
    await userEvent.click(screen.getByRole('button', { name: 'Back' }));
    expect(await screen.findByText('This step has changes that are not saved. Leave it and discard them?')).toBeInTheDocument();
    await userEvent.click(screen.getByRole('button', { name: 'Cancel' }));
    expect(router.state.location.pathname).toBe('/setup/translation');
    await userEvent.click(screen.getByRole('button', { name: 'Back' }));
    await userEvent.click(await screen.findByRole('button', { name: 'Discard changes' }));
    await waitFor(() => expect(router.state.location.pathname).toBe('/setup/transcription'));
    expect(writes(calls)).toEqual([]);
  });
});
