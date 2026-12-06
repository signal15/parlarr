import { screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it } from 'vitest';
import { getApiKey } from '../../api/client';
import { apiError, json } from '../../test/utils';
import { PROGRESS_KEY, readProgress } from './steps';
import { KEY, renderSetup, wizardServer } from './testUtils';

async function fill(username: string, password: string, confirm: string) {
  const user = await screen.findByLabelText(/Username/);
  if (username) await userEvent.type(user, username);
  await userEvent.type(screen.getByLabelText(/^Password/, { selector: 'input' }), password);
  await userEvent.type(screen.getByLabelText(/Confirm password/, { selector: 'input' }), confirm);
  await userEvent.click(screen.getByRole('button', { name: 'Create account' }));
}

describe('AccountStep', () => {
  it('validates before sending anything', async () => {
    const { calls } = wizardServer({ account: false });
    renderSetup('/setup/account');
    await fill('', 'short', 'other');
    expect(screen.getByText('Enter a username.')).toBeInTheDocument();
    expect(screen.getByText('Use at least 8 characters.')).toBeInTheDocument();
    expect(screen.getByText('The passwords do not match.')).toBeInTheDocument();
    expect(calls.map((c) => new URL(c.url).pathname)).toEqual(['/api/v1/setup/status']);
  });

  it('creates the account, loads the key and opens the languages step', async () => {
    const { calls } = wizardServer({ account: false });
    const { router } = renderSetup('/setup/account');
    await fill('  demo ', 'correct horse', 'correct horse');
    await waitFor(() => expect(router.state.location.pathname).toBe('/setup/languages'));
    expect(await screen.findByRole('heading', { name: 'Your languages' })).toBeInTheDocument();
    const credentials = calls.find((c) => c.url.endsWith('/setup/credentials'));
    expect(await credentials?.clone().json()).toEqual({ username: 'demo', password: 'correct horse' });
    expect(credentials?.headers.get('X-Api-Key')).toBeNull();
    expect(calls.some((c) => c.url.endsWith('/initialize.json'))).toBe(true);
    // The wizard is not complete yet: only the last step completes it.
    expect(calls.some((c) => c.url.endsWith('/setup/complete'))).toBe(false);
    expect(calls.find((c) => c.url.endsWith('/settings/languages'))?.headers.get('X-Api-Key')).toBe(KEY);
    expect(getApiKey()).toBe(KEY);
  });

  it('a new account starts the wizard afresh: progress left by an earlier run is cleared', async () => {
    wizardServer({ account: false });
    localStorage.setItem(PROGRESS_KEY, JSON.stringify({ languages: 'done', library: 'done', transcription: 'done', translation: 'done' }));
    const { router } = renderSetup('/setup/account');
    await fill('demo', 'correct horse', 'correct horse');
    await waitFor(() => expect(router.state.location.pathname).toBe('/setup/languages'));
    expect(readProgress()).toEqual({});
  });

  it('maps a 422 to the field and shows other errors in an alert', async () => {
    let reply = json({ code: 'validation_error', message: 'Invalid', details: [{ loc: ['body', 'username'], msg: 'Name taken', type: 'x' }], requestId: 'r' }, 422);
    wizardServer({ account: false, overrides: { 'POST /api/v1/setup/credentials': () => reply } });
    renderSetup('/setup/account');
    await fill('demo', 'correct horse', 'correct horse');
    expect(await screen.findByText('Name taken')).toBeInTheDocument();
    reply = apiError(500, 'internal_error');
    await userEvent.click(screen.getByRole('button', { name: 'Create account' }));
    expect(await screen.findByRole('alert')).toHaveTextContent('Something went wrong on the server');
  });

  it('a 403 because of the host name shows the server message', async () => {
    const message = 'Open Parlarr by IP address or localhost to finish setup';
    wizardServer({ account: false, overrides: { 'POST /api/v1/setup/credentials': () => apiError(403, 'forbidden', message) } });
    renderSetup('/setup/account');
    await fill('demo', 'correct horse', 'correct horse');
    expect(await screen.findByRole('alert')).toHaveTextContent(message);
  });

  it('cannot be reopened once the account exists', async () => {
    wizardServer();
    const { router } = renderSetup('/setup/account');
    await waitFor(() => expect(router.state.location.pathname).toBe('/setup/languages'));
  });
});
