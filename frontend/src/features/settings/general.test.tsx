import { screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { DEFAULT_UI_SETTINGS } from '../../api/shell-types';
import { buildRoutes } from '../../app/router';
import { apiError, FakeWebSocket, json, renderRoutes } from '../../test/utils';
import { handlers } from './events';
import { lockedUsageSchema, mockSectionValues } from './fixtures/schema';
import { settingsServer } from './testUtils';

const OLD_KEY = 'a'.repeat(32);
const NEW_KEY = 'b'.repeat(32);

/** The whole app (boot guard, session, shell) at /settings/general. */
function renderGeneral(overrides: Parameters<typeof settingsServer>[0] = {}) {
  let apiKey = OLD_KEY;
  const server = settingsServer({
    'GET /api/v1/setup/status': () => json({ setupRequired: false, wizardCompleted: true, authMethod: 'forms' }),
    'GET /initialize.json': () => json({ apiKey, urlBase: '', version: '0.1.0', instanceName: 'Parlarr', theme: 'dark', authMethod: 'forms', setupWizardCompleted: true }),
    'GET /api/v1/settings/ui': () => json(DEFAULT_UI_SETTINGS),
    'GET /api/v1/queue': () => json({ page: 1, pageSize: 1, totalRecords: 0, records: [] }),
    'GET /api/v1/system/health': () => apiError(404, 'not_found'),
    'POST /api/v1/auth/apikey/regenerate': () => {
      apiKey = NEW_KEY;
      return json({ apiKey: NEW_KEY });
    },
    ...overrides,
  });
  return { ...server, ...renderRoutes(buildRoutes(), { path: '/settings/general' }) };
}

describe('General tab: Host and Security', () => {
  beforeEach(() => {
    vi.stubGlobal('WebSocket', FakeWebSocket);
    FakeWebSocket.instances = [];
  });
  afterEach(() => vi.unstubAllGlobals());

  it('shows the host values from system/status as read-only', async () => {
    renderGeneral();
    const host = (await screen.findByText('Host', { selector: 'legend' })).closest('fieldset') as HTMLElement;
    await within(host).findByText('9797');
    expect(within(host).getByText('/config')).toBeInTheDocument();
    expect(within(host).getByText('SQLite 3.46.1')).toBeInTheDocument();
    expect(within(host).getByText(/Set with environment variables/)).toBeInTheDocument();
    expect(within(host).queryByRole('textbox')).not.toBeInTheDocument();
  });

  it('API key: masked, revealed, regenerated after confirmation, then used for requests', async () => {
    const { calls } = renderGeneral();
    const key = await screen.findByLabelText('API key');
    expect(key).not.toHaveValue(OLD_KEY);
    await userEvent.click(screen.getByRole('button', { name: 'Show' }));
    expect(key).toHaveValue(OLD_KEY);
    await userEvent.click(screen.getByRole('button', { name: 'Regenerate' }));
    const dialog = await screen.findByRole('dialog', { name: 'Regenerate the API key?' });
    await userEvent.click(within(dialog).getByRole('button', { name: 'Regenerate' }));
    await waitFor(() => expect(screen.getByLabelText('API key')).toHaveValue(NEW_KEY));
    const regenerate = calls.find((c) => c.url.endsWith('/auth/apikey/regenerate'));
    expect(regenerate?.headers.get('X-Api-Key')).toBe(OLD_KEY);
    await userEvent.click(screen.getByLabelText('Check for updates'));
    await userEvent.click(screen.getByRole('button', { name: 'Save' }));
    await waitFor(() => expect(calls.some((c) => c.method === 'PUT' && c.url.endsWith('/settings/general'))).toBe(true));
    expect(calls.findLast((c) => c.method === 'PUT')?.headers.get('X-Api-Key')).toBe(NEW_KEY);
  });

  it('credentials: the current password is required and a wrong one shows on its field', async () => {
    const bodies: unknown[] = [];
    renderGeneral({
      'PUT /api/v1/auth/credentials': async (request) => {
        const body = (await request.json()) as { currentPassword: string };
        bodies.push(body);
        return body.currentPassword === 'right-password' ? new Response(null, { status: 204 }) : apiError(403, 'forbidden', 'The current password is incorrect');
      },
    });
    const change = await screen.findByRole('button', { name: 'Change login' });
    await userEvent.click(change);
    expect(await screen.findAllByText('Required')).toHaveLength(2);
    // The visibility toggles are named from the catalogue, not Mantine's English default (#134).
    expect(screen.getAllByRole('button', { name: 'Show or hide the password' })).toHaveLength(2);
    expect(screen.queryByRole('button', { name: 'Toggle password visibility' })).not.toBeInTheDocument();
    await userEvent.type(screen.getByLabelText(/^Username/), 'demo');
    await userEvent.type(screen.getByLabelText('New password'), 'short');
    await userEvent.type(screen.getByLabelText(/^Current password/), 'wrong');
    await userEvent.click(change);
    expect(await screen.findByText('At least 8 characters')).toBeInTheDocument();
    await userEvent.clear(screen.getByLabelText('New password'));
    await userEvent.click(change);
    expect(await screen.findByText('The current password is incorrect')).toBeInTheDocument();
    await userEvent.clear(screen.getByLabelText(/^Current password/));
    await userEvent.type(screen.getByLabelText(/^Current password/), 'right-password');
    await userEvent.type(screen.getByLabelText('New password'), 'a-long-new-password');
    await userEvent.click(change);
    await waitFor(() => expect(screen.getByLabelText(/^Current password/)).toHaveValue(''));
    expect(bodies.at(-1)).toEqual({ currentPassword: 'right-password', username: 'demo', newPassword: 'a-long-new-password' });
  });

  it('explains why port forwarders still log in, with the auth health warnings', async () => {
    const refused = 'clients from 192.168.65.1 still log in: it is a port forwarder (Docker Desktop or the default gateway)';
    renderGeneral({
      'GET /api/v1/system/health': () =>
        json([
          { source: 'auth', type: 'warning', message: refused },
          { source: 'connection:Sonarr', type: 'error', message: 'connection refused' },
        ]),
    });
    const note = await screen.findByTestId('local-bypass-note');
    // The note sits in the "Authentication required" row, right below its select.
    expect(note.closest('[data-field]')?.getAttribute('data-field')).toMatch(/authenticationRequired$/);
    expect(within(note).getByText('Port forwarders still need the login')).toBeInTheDocument();
    expect(note).toHaveTextContent(/Docker Desktop.+Trusted port forwarders/);
    expect(await within(note).findByText(refused)).toBeInTheDocument();
    expect(within(note).queryByText('connection refused')).not.toBeInTheDocument();
    await userEvent.click(screen.getByRole('switch', { name: 'Show advanced' }));
    expect(await screen.findByText('Trusted port forwarders')).toBeInTheDocument();
  });

  it('shows no forwarder note while the login is always required', async () => {
    renderGeneral({ 'GET /api/v1/settings/general': () => json({ ...mockSectionValues().general, authenticationRequired: 'enabled' }) });
    expect(await screen.findByLabelText('API key')).toBeInTheDocument();
    await screen.findByText('Authentication required');
    expect(screen.queryByTestId('local-bypass-note')).not.toBeInTheDocument();
    // Choosing the bypass shows the note at once, before saving.
    await userEvent.click(screen.getByRole('combobox', { name: 'Authentication required' }));
    await userEvent.click(await screen.findByRole('option', { name: 'Disabled for local addresses' }));
    expect(await screen.findByTestId('local-bypass-note')).toBeInTheDocument();
  });
});

describe('General tab: anonymous usage data (brief D22)', () => {
  beforeEach(() => {
    vi.stubGlobal('WebSocket', FakeWebSocket);
    FakeWebSocket.instances = [];
  });
  afterEach(() => vi.unstubAllGlobals());

  it('is on by default under Privacy, lists what is sent from the keyboard, and turning it off saves', async () => {
    const { puts } = renderGeneral();
    const toggle = await screen.findByLabelText('Send anonymous usage data');
    expect(toggle).toBeChecked();
    const privacy = toggle.closest('fieldset') as HTMLElement;
    expect(within(privacy).getByText('Privacy', { selector: 'legend' })).toBeInTheDocument();
    // The reason is the switch's own description (beside it, before the details), shown once.
    const reason = within(privacy).getByText('A daily anonymous ping shows the developer how many people use Parlarr and which versions to support.');
    expect(toggle).toHaveAccessibleDescription(reason.textContent ?? '');
    const disclosure = within(privacy).getByRole('button', { name: 'What is sent' });
    expect(reason.compareDocumentPosition(disclosure) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect(disclosure).toHaveAttribute('aria-expanded', 'false');
    disclosure.focus();
    await userEvent.keyboard('{Enter}');
    expect(disclosure).toHaveAttribute('aria-expanded', 'true');
    const list = document.getElementById(disclosure.getAttribute('aria-controls') ?? '') as HTMLElement;
    // jsdom never ends the Collapse transition, so the items count as hidden (e2e checks visibility).
    expect(within(list).getAllByRole('listitem', { hidden: true }).map((item) => item.textContent)).toEqual([
      'A random installation ID, created once. It is not derived from your hardware, files or account.',
      'The Parlarr version',
      'The operating system: Linux, macOS, Windows or other',
      'The processor architecture: amd64, arm64 or other',
      'Whether Parlarr runs in the official Docker image',
    ]);
    expect(list).toHaveTextContent('Once a day to usage.parlarr.app.');
    expect(list).toHaveTextContent('never your IP address, and deletes records after 13 months');
    toggle.focus();
    await userEvent.keyboard(' ');
    expect(toggle).not.toBeChecked();
    await userEvent.click(screen.getByRole('button', { name: 'Save' }));
    await waitFor(() => expect(puts.some((p) => p.section === 'general')).toBe(true));
    expect(puts.find((p) => p.section === 'general')?.body.anonymousUsage).toBe(false);
  });

  it('PARLARR_ANONYMOUS_USAGE=false shows it off and read-only with a note naming the variable', async () => {
    renderGeneral({ 'GET /api/v1/settings/schema': () => json(lockedUsageSchema()) });
    const toggle = await screen.findByLabelText('Send anonymous usage data');
    expect(toggle).not.toBeChecked();
    expect(toggle).toBeDisabled();
    expect(screen.getByTestId('usage-locked')).toHaveTextContent('Turned off by the environment variable PARLARR_ANONYMOUS_USAGE=false.');
    // What is sent stays readable.
    await userEvent.click(screen.getByRole('button', { name: 'What is sent' }));
    expect(screen.getByRole('button', { name: 'What is sent' })).toHaveAttribute('aria-expanded', 'true');
  });
});

describe('settings events', () => {
  it('settings.updated refetches the section; languages also refreshes recommendations; connections.changed the lists', async () => {
    vi.useFakeTimers();
    const invalidateQueries = vi.fn(() => Promise.resolve());
    const queryClient = { invalidateQueries } as unknown as Parameters<NonNullable<typeof handlers['settings.updated']>>[1];
    handlers['settings.updated']?.({ section: 'transcription' }, queryClient);
    handlers['settings.updated']?.({ section: 'languages' }, queryClient);
    handlers['settings.updated']?.({ section: 'ui' }, queryClient);
    handlers['settings.updated']?.({}, queryClient);
    handlers['connections.changed']?.({ id: 1, kind: 'sonarr', change: 'updated' }, queryClient);
    await vi.runAllTimersAsync();
    const invalidated = invalidateQueries.mock.calls.map((call) => (call as unknown as [{ queryKey: unknown[] }])[0].queryKey);
    expect(invalidated).toEqual(expect.arrayContaining([['settings', 'transcription'], ['settings', 'languages'], ['recommendations'], ['connections']]));
    expect(invalidated).not.toContainEqual(['settings', 'ui']);
    vi.useRealTimers();
  });
});
