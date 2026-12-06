import { screen, waitFor } from '@testing-library/react';
import { describe, expect, it } from 'vitest';
import { buildRoutes } from '../../app/router';
import { json, mockApi, renderRoutes } from '../../test/utils';
import { safeReturnUrl } from './LoginPage';

const status = (setupRequired: boolean) => mockApi({ 'GET /api/v1/setup/status': json({ setupRequired, wizardCompleted: !setupRequired, authMethod: 'forms' }) });

describe('LoginPage', () => {
  it('accepts only same-origin paths as returnUrl', () => {
    expect(safeReturnUrl('/activity/queue?page=2')).toBe('/activity/queue?page=2');
    const bad = [null, '', 'https://evil.example/', '//evil.example', '/\\evil.example', 'javascript:alert(1)'];
    for (const value of [...bad, '/\t/evil.example', '/\n/evil.example', '/\r/evil.example', '/\x7f/x']) {
      expect(safeReturnUrl(value)).toBe('');
    }
  });

  it('accepts only paths under the URL base as returnUrl', () => {
    document.querySelector('base')?.setAttribute('href', '/parlarr/');
    expect(safeReturnUrl('/parlarr/activity/queue')).toBe('/parlarr/activity/queue');
    expect(safeReturnUrl('/parlarr')).toBe('/parlarr');
    for (const value of ['/other/path', '/parlarrx/movies', '/parlarr/../admin']) {
      expect(safeReturnUrl(value)).toBe('');
    }
  });

  it('is a native form posting to {urlBase}/login, username focused', async () => {
    status(false);
    renderRoutes(buildRoutes(), { path: '/login?returnUrl=%2Fseries' });
    const user = await screen.findByLabelText(/Username/);
    await waitFor(() => expect(user).toHaveFocus());
    const form = user.closest('form') as HTMLFormElement;
    expect(form.getAttribute('method')).toBe('post');
    expect(form.getAttribute('action')).toBe('/login');
    expect((form.elements.namedItem('returnUrl') as HTMLInputElement).value).toBe('/series');
    expect((form.elements.namedItem('rememberMe') as HTMLInputElement).value).toBe('true');
    expect(document.title).toBe('Log in · Parlarr');
  });

  it('shows ?error=1 and ?error=rate_limited with focus on the alert', async () => {
    status(false);
    const { unmount } = renderRoutes(buildRoutes(), { path: '/login?error=1' });
    const alert = await screen.findByRole('alert');
    expect(alert).toHaveTextContent('Incorrect username or password');
    await waitFor(() => expect(alert).toHaveFocus());
    unmount();
    renderRoutes(buildRoutes(), { path: '/login?error=rate_limited' });
    expect(await screen.findByRole('alert')).toHaveTextContent('Too many attempts. Try again in 5 minutes.');
  });

  it('sends a fresh instance to the setup account step', async () => {
    status(true);
    const { router } = renderRoutes(buildRoutes(), { path: '/login' });
    await waitFor(() => expect(router.state.location.pathname).toBe('/setup/account'));
  });
});
