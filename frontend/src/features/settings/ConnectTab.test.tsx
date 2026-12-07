import { notifications } from '@mantine/notifications';
import { screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it, vi } from 'vitest';
import { apiError, json, mockApi, renderRoutes } from '../../test/utils';
import { MOCK_KINDS, MOCK_ROOT_FOLDERS, mockBazarrCommand, mockConnections, mockWebhook } from './fixtures/connections';
import { mockSectionValues, mockSettingsSchema } from './fixtures/schema';
import { routes } from './routes';
import './testUtils';

type Values = Record<string, unknown>;
type Handler = Response | ((request: Request) => Response | Promise<Response>);

const KEY = '0123456789abcdef0123456789abcdef';

function connectServer(overrides: Record<string, Handler> = {}) {
  const connections = mockConnections();
  const writes: { key: string; body: Values }[] = [];
  const media = mockSectionValues().media_management;
  const record = (key: string, response: (body: Values) => Response) => async (request: Request) => {
    const body = (await request.json()) as Values;
    writes.push({ key, body });
    return response(body);
  };
  const mock = mockApi({
    'GET /api/v1/settings/schema': () => json(mockSettingsSchema()),
    'GET /api/v1/connections/schema': () => json(MOCK_KINDS),
    'GET /api/v1/connections': () => json(connections),
    'POST /api/v1/connections': record('create', (body) =>
      connections.some((c) => c.name === body.name)
        ? apiError(409, 'conflict', 'A connection with this name already exists')
        : json({ id: 9, category: 'library', enabled: true, createdAt: '', updatedAt: '', ...body }, 201),
    ),
    'PUT /api/v1/connections/1': record('update', (body) => json({ ...connections[0], ...body })),
    'DELETE /api/v1/connections/4': new Response(null, { status: 204 }),
    'POST /api/v1/connections/test': record('test', () => json({ ok: true, message: 'Sonarr 4.0.15 answered', details: { version: '4.0.15' } })),
    'GET /api/v1/connections/1/webhook': () => json(mockWebhook(1, KEY)),
    'GET /api/v1/connections/1/rootfolders': () => json(MOCK_ROOT_FOLDERS),
    'GET /api/v1/settings/media_management': () => json(media),
    'PUT /api/v1/settings/media_management': record('media', (body) => json(body)),
    'GET /api/v1/integrations/bazarr/command': () => json(mockBazarrCommand(KEY)),
    ...overrides,
  });
  return { ...mock, writes, connections };
}

const renderConnect = () => renderRoutes([...routes, { path: '*', element: null }], { path: '/settings/connect' });

describe('Connect tab', () => {
  it('lists connections by category in page order and hides categories without kinds', async () => {
    connectServer({ 'GET /api/v1/connections/schema': () => json(MOCK_KINDS.filter((k) => k.category !== 'subtitles')) });
    renderConnect();
    await screen.findByRole('button', { name: 'Edit Sonarr' });
    expect(screen.getAllByRole('heading', { level: 2 }).map((h) => h.textContent)).toEqual(['Library', 'Media servers', 'Notifications']);
    const library = screen.getByRole('heading', { name: 'Library' }).closest('section') as HTMLElement;
    expect(within(library).getAllByTestId('connection-card')).toHaveLength(2);
    expect(within(library).getByText('radarr4k.lan:7878')).toBeInTheDocument();
    expect(within(library).getByText('Disabled')).toBeInTheDocument();
    expect(screen.queryByTestId('bazarr-command')).not.toBeInTheDocument();
  });

  it('add a Sonarr connection: kind picker, Test with the typed key, Save', async () => {
    const server = connectServer();
    renderConnect();
    await userEvent.click(await screen.findByRole('button', { name: 'Add to Library' }));
    await userEvent.click(within(await screen.findByRole('dialog', { name: 'Add to Library' })).getByRole('button', { name: 'Sonarr' }));
    const dialog = await screen.findByRole('dialog', { name: 'Add Sonarr' });
    await userEvent.clear(within(dialog).getByLabelText(/^Name/));
    await userEvent.type(within(dialog).getByLabelText(/^Name/), 'Sonarr Kids');
    await userEvent.type(within(dialog).getByLabelText(/^URL/), 'http://sonarr-kids.lan:8989');
    await userEvent.type(within(dialog).getByLabelText('API key'), 'abc123abc123');
    await userEvent.click(within(dialog).getByRole('button', { name: 'Test' }));
    expect(await within(dialog).findByTestId('test-result')).toHaveTextContent('Sonarr 4.0.15 answered');
    expect(server.writes[0]).toEqual({
      key: 'test',
      body: { id: null, kind: 'sonarr', config: expect.objectContaining({ baseUrl: 'http://sonarr-kids.lan:8989', apiKey: 'abc123abc123', syncEnabled: true }) },
    });
    await userEvent.click(within(dialog).getByRole('button', { name: 'Save' }));
    await waitFor(() => expect(server.writes.map((w) => w.key)).toEqual(['test', 'create']));
    expect(server.writes[1].body).toMatchObject({ kind: 'sonarr', name: 'Sonarr Kids', enabled: true, config: { apiKey: 'abc123abc123' } });
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument());
  });

  it('the Apprise form sends urls as the string the API expects (issue #100)', async () => {
    // The schema GET /connections/schema serves for Apprise (a write-only, nullable string).
    const apprise = {
      kind: 'apprise',
      category: 'notification',
      title: 'Apprise',
      schema: {
        title: 'AppriseConfig',
        type: 'object',
        properties: {
          serverUrl: { type: 'string', description: 'Apprise API server.' },
          urls: { anyOf: [{ format: 'password', type: 'string', writeOnly: true }, { type: 'null' }], default: null, title: 'Urls', 'x-secret': true },
        },
        required: ['serverUrl'],
      },
    };
    const server = connectServer({ 'GET /api/v1/connections/schema': () => json([...MOCK_KINDS, apprise]) });
    renderConnect();
    await userEvent.click(await screen.findByRole('button', { name: 'Add to Notifications' }));
    await userEvent.click(within(await screen.findByRole('dialog')).getByRole('button', { name: 'Apprise' }));
    const dialog = await screen.findByRole('dialog', { name: 'Add Apprise' });
    await userEvent.type(within(dialog).getByLabelText(/^Server url/), 'http://apprise.lan:8000');
    await userEvent.type(within(dialog).getByLabelText(/^Urls/), 'mailto://me@example.com, ntfy://parlarr');
    await userEvent.click(within(dialog).getByRole('button', { name: 'Test' }));
    await waitFor(() => expect(server.writes).toHaveLength(1));
    expect(server.writes[0].body).toMatchObject({ kind: 'apprise', config: { serverUrl: 'http://apprise.lan:8000', urls: 'mailto://me@example.com, ntfy://parlarr' } });
  });

  it('the kind picker shows Discord and Telegram with generic icons and their names as text', async () => {
    const chat = MOCK_KINDS.filter((k) => k.kind === 'ntfy').flatMap((k) => [
      { ...k, kind: 'discord', title: 'Discord' },
      { ...k, kind: 'telegram', title: 'Telegram' },
    ]);
    connectServer({ 'GET /api/v1/connections/schema': () => json([...MOCK_KINDS, ...chat]) });
    renderConnect();
    await userEvent.click(await screen.findByRole('button', { name: 'Add to Notifications' }));
    const picker = await screen.findByRole('dialog', { name: 'Add to Notifications' });
    expect(within(picker).getByRole('button', { name: 'Discord' }).querySelector('.tabler-icon-messages')).not.toBeNull();
    expect(within(picker).getByRole('button', { name: 'Telegram' }).querySelector('.tabler-icon-message-circle')).not.toBeNull();
    expect(picker.querySelector('[class*="tabler-icon-brand-"]')).toBeNull();
  });

  it('a required config field is checked before Test or Save', async () => {
    const server = connectServer();
    renderConnect();
    await userEvent.click(await screen.findByRole('button', { name: 'Add to Library' }));
    await userEvent.click(within(await screen.findByRole('dialog')).getByRole('button', { name: 'Radarr' }));
    const dialog = await screen.findByRole('dialog', { name: 'Add Radarr' });
    await userEvent.click(within(dialog).getByRole('button', { name: 'Save' }));
    expect(await within(dialog).findByText('Required')).toBeInTheDocument();
    expect(server.writes).toHaveLength(0);
  });

  it('a duplicate name (409) is shown on the name field', async () => {
    connectServer();
    renderConnect();
    await userEvent.click(await screen.findByRole('button', { name: 'Add to Notifications' }));
    await userEvent.click(within(await screen.findByRole('dialog')).getByRole('button', { name: 'ntfy' }));
    const dialog = await screen.findByRole('dialog', { name: 'Add ntfy' });
    await userEvent.clear(within(dialog).getByLabelText(/^Name/));
    await userEvent.type(within(dialog).getByLabelText(/^Name/), 'Phone');
    await userEvent.type(within(dialog).getByLabelText(/^Topic/), 'jobs');
    await userEvent.click(within(dialog).getByRole('button', { name: 'Save' }));
    expect(await within(dialog).findByText('Another connection already uses this name')).toBeInTheDocument();
  });

  it('editing keeps the stored secret unless it is retyped; enable can be switched off', async () => {
    const server = connectServer();
    renderConnect();
    await userEvent.click(await screen.findByRole('button', { name: 'Edit Sonarr' }));
    const dialog = await screen.findByRole('dialog', { name: 'Edit Sonarr · Sonarr' });
    expect(within(dialog).getByLabelText('API key')).toHaveValue('');
    expect(within(dialog).getByText('Set')).toBeInTheDocument();
    await userEvent.click(within(dialog).getByLabelText('Enable'));
    await userEvent.click(within(dialog).getByRole('button', { name: 'Save' }));
    await waitFor(() => expect(server.writes.map((w) => w.key)).toEqual(['update']));
    expect(server.writes[0].body.enabled).toBe(false);
    expect(server.writes[0].body.config).not.toHaveProperty('apiKey');
    expect(server.writes[0].body.config).not.toHaveProperty('apiKeySet');
  });

  it('delete asks for confirmation', async () => {
    const server = connectServer();
    renderConnect();
    await userEvent.click(await screen.findByRole('button', { name: 'Edit Phone' }));
    await userEvent.click(within(await screen.findByRole('dialog')).getByRole('button', { name: 'Delete' }));
    const confirm = await screen.findByRole('dialog', { name: 'Delete connection?' });
    expect(confirm).toHaveTextContent('Delete the connection Phone?');
    await userEvent.click(within(confirm).getByRole('button', { name: 'Delete' }));
    await waitFor(() => expect(server.calls.some((c) => c.method === 'DELETE' && c.url.endsWith('/connections/4'))).toBe(true));
  });

  it('the webhook URL masks the API key until revealed and copies it in full', async () => {
    const user = userEvent.setup();
    connectServer();
    renderConnect();
    await screen.findByRole('button', { name: 'Edit Sonarr' });
    await user.click(screen.getAllByRole('button', { name: 'Webhook' })[0]);
    const dialog = await screen.findByRole('dialog', { name: 'Webhook for Sonarr' });
    const url = `http://parlarr.lan:9797/api/v1/webhook/sonarr?apikey=${KEY}`;
    const field = await within(dialog).findByLabelText('Webhook URL');
    expect(field).toHaveValue(`http://parlarr.lan:9797/api/v1/webhook/sonarr?apikey=${'•'.repeat(12)}`);
    await user.click(within(dialog).getByRole('button', { name: 'Copy' }));
    expect(await navigator.clipboard.readText()).toBe(url);
    await user.click(within(dialog).getByRole('button', { name: 'Show' }));
    expect(field).toHaveValue(url);
    await user.click(within(dialog).getByRole('button', { name: 'Hide' }));
    expect(field).not.toHaveValue(url);
    expect(within(dialog).getByText('On Import')).toBeInTheDocument();
  });

  it('root folders warn and add a folder to the library roots', async () => {
    const show = vi.spyOn(notifications, 'show');
    const warning = 'Parlarr cannot write to /media/movies. Library roots are paths as Parlarr sees them.';
    const checked: Values[] = [];
    const server = connectServer({
      'POST /api/v1/settings/media_management/test': async (request) => {
        checked.push((await request.json()) as Values);
        return json({ ok: false, message: warning, details: {} });
      },
    });
    renderConnect();
    await screen.findByRole('button', { name: 'Edit Sonarr' });
    await userEvent.click(screen.getAllByRole('button', { name: 'Root folders' })[0]);
    const dialog = await screen.findByRole('dialog', { name: 'Root folders of Sonarr' });
    expect(await within(dialog).findAllByText('Not in library roots')).toHaveLength(4);
    // Parlarr's own check decides; the app's flag is labelled as the app's view (issue #7).
    expect(within(dialog).getAllByText('Not accessible from Parlarr')).toHaveLength(2);
    expect(within(dialog).getAllByText('Not accessible from Sonarr')).toHaveLength(1);
    expect(within(dialog).getAllByText('Parlarr cannot write here')).toHaveLength(1);
    expect(within(dialog).getAllByRole('button', { name: 'Add to library roots' })).toHaveLength(2); // not the unreadable ones
    await userEvent.click(within(dialog).getAllByRole('button', { name: 'Add to library roots' })[0]);
    await waitFor(() => expect(checked).toHaveLength(1));
    expect(server.writes.map((w) => w.key)).toEqual(['media']);
    expect(server.writes[0].body.libraryRoots).toEqual(['/media/movies', '/media/tv', '/media/tv-kids']);
    expect(checked[0].libraryRoots).toEqual(['/media/movies', '/media/tv', '/media/tv-kids']);
    await waitFor(() => expect(show).toHaveBeenCalledWith(expect.objectContaining({ color: 'yellow', title: 'Parlarr cannot use every library root', message: warning, autoClose: false })));
    show.mockRestore();
  });

  it('the Bazarr card shows the copyable command and its variables', async () => {
    connectServer();
    renderConnect();
    const block = await screen.findByTestId('bazarr-command');
    expect(block).toHaveTextContent('webhook/bazarr?apikey=');
    for (const variable of ['{{episode}}', '{{subtitles}}', '{{subtitles_language_code2}}', '{{subtitles_language_code3}}', '{{provider}}']) {
      expect(within(block).getAllByText(variable, { exact: false }).length).toBeGreaterThan(0);
    }
    expect(within(block).getByRole('button', { name: 'Copy' })).toBeInTheDocument();
  });

  it('the Bazarr command masks the API key until revealed and copies it in full', async () => {
    const user = userEvent.setup();
    connectServer();
    renderConnect();
    const block = await screen.findByTestId('bazarr-command');
    expect(block).not.toHaveTextContent(KEY);
    expect(block).toHaveTextContent('apikey=••••');
    await user.click(within(block).getByRole('button', { name: 'Copy' }));
    expect(await navigator.clipboard.readText()).toBe(mockBazarrCommand(KEY).command);
    await user.click(within(block).getByRole('button', { name: 'Show API key' }));
    expect(block).toHaveTextContent(KEY);
    await user.click(within(block).getByRole('button', { name: 'Hide API key' }));
    expect(block).not.toHaveTextContent(KEY);
  });

  it('the Bazarr block is hidden while its route answers 404 (before PR-13)', async () => {
    connectServer({ 'GET /api/v1/integrations/bazarr/command': () => apiError(404, 'not_found') });
    renderConnect();
    await screen.findByRole('heading', { name: 'Subtitles' });
    await waitFor(() => expect(screen.queryByTestId('bazarr-command')).not.toBeInTheDocument());
    expect(screen.queryByTestId('error-state')).not.toBeInTheDocument();
  });

  it('shows the empty state while GET /connections/schema answers 404 (before PR-12)', async () => {
    connectServer({ 'GET /api/v1/connections/schema': () => apiError(404, 'not_found') });
    renderConnect();
    expect(await screen.findByText('No connection types available')).toBeInTheDocument();
  });

  it('shows the error state when the connections cannot be loaded', async () => {
    connectServer({ 'GET /api/v1/connections': () => apiError(500, 'internal_error', 'db locked', 'req-c') });
    renderConnect();
    expect(await screen.findByTestId('error-state')).toHaveTextContent('req-c');
  });
});
