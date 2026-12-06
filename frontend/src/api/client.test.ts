import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { apiError, json, mockApi } from '../test/utils';
import { api, ApiError, apiUrl, browser, getApiKey, getUrlBase, loadSession, mediaUrl, request, setAuthMethod } from './client';

const init = (apiKey: string) => ({
  apiKey,
  urlBase: '',
  version: '0.1.0',
  instanceName: 'Parlarr',
  theme: 'dark',
  authMethod: 'forms',
  setupWizardCompleted: true,
});

describe('API client', () => {
  let assign: ReturnType<typeof vi.spyOn>;
  let reload: ReturnType<typeof vi.spyOn>;

  beforeEach(() => {
    assign = vi.spyOn(browser, 'assign').mockImplementation(() => undefined);
    reload = vi.spyOn(browser, 'reload').mockImplementation(() => undefined);
  });

  afterEach(() => {
    window.history.replaceState(null, '', '/');
  });

  it('reads the key from /initialize.json and sends X-Api-Key on every request', async () => {
    const { calls } = mockApi({
      'GET /initialize.json': json(init('a'.repeat(32))),
      'GET /api/v1/system/status': json({ version: '0.1.0' }),
      'PUT /api/v1/settings/ui': json({ theme: 'light' }),
    });
    await loadSession();
    expect(getApiKey()).toBe('a'.repeat(32));
    await api.get('/system/status');
    await api.put('/settings/ui', { theme: 'light' });
    const [, get, put] = calls;
    expect(get.headers.get('X-Api-Key')).toBe('a'.repeat(32));
    expect(put.headers.get('X-Api-Key')).toBe('a'.repeat(32));
    expect(put.headers.get('Content-Type')).toBe('application/json');
    expect(await put.json()).toEqual({ theme: 'light' });
  });

  it('builds query strings, skipping null and repeating arrays', () => {
    expect(apiUrl('/history', { page: 2, videoPath: ['/a b', '/c'], jobId: null, flag: undefined })).toBe(
      '/api/v1/history?page=2&videoPath=%2Fa+b&videoPath=%2Fc',
    );
  });

  it('puts the key in the apikey query only for browser-loaded URLs', async () => {
    mockApi({ 'GET /initialize.json': json(init('k'.repeat(32))) });
    await loadSession();
    expect(mediaUrl('/mediacover/movie/1/poster')).toBe(`/api/v1/mediacover/movie/1/poster?apikey=${'k'.repeat(32)}`);
  });

  it('follows the URL base from <base href>', async () => {
    document.querySelector('base')?.setAttribute('href', '/parlarr/');
    expect(getUrlBase()).toBe('/parlarr');
    const { calls } = mockApi({ 'GET /parlarr/api/v1/languages': json([]) });
    await api.get('/languages');
    expect(new URL(calls[0].url).pathname).toBe('/parlarr/api/v1/languages');
  });

  it('maps the error shape to ApiError', async () => {
    mockApi({
      'PUT /api/v1/settings/transcription': json(
        { code: 'validation_error', message: 'Invalid', details: [{ loc: ['body', 'remote', 'baseUrl'], msg: 'bad', type: 'url' }], requestId: 'r1' },
        422,
      ),
    });
    const error = await api.put('/settings/transcription', {}).catch((e: unknown) => e);
    expect(error).toBeInstanceOf(ApiError);
    expect(error).toMatchObject({ status: 422, code: 'validation_error', message: 'Invalid', requestId: 'r1' });
  });

  it('falls back to a code from the status when the body is not JSON', async () => {
    mockApi({ 'GET /api/v1/queue': new Response('<html>bad gateway</html>', { status: 502, statusText: 'Bad Gateway' }) });
    await expect(api.get('/queue')).rejects.toMatchObject({ status: 502, code: 'upstream_error', message: 'Bad Gateway', requestId: null });
  });

  it('turns a network failure into network_error', async () => {
    vi.spyOn(globalThis, 'fetch').mockRejectedValue(new TypeError('Failed to fetch'));
    await expect(api.get('/queue')).rejects.toMatchObject({ status: 0, code: 'network_error' });
  });

  it('returns undefined for 204', async () => {
    mockApi({ 'POST /api/v1/setup/credentials': json(null, 204) });
    await expect(api.post('/setup/credentials', { username: 'u', password: 'p' })).resolves.toBeUndefined();
  });

  it('on 401 refetches initialize.json once (key regenerated elsewhere) and retries with the new key', async () => {
    let n = 0;
    const { calls } = mockApi({
      'GET /initialize.json': () => json(init(n++ === 0 ? 'old0'.repeat(8) : 'new0'.repeat(8))),
      'GET /api/v1/system/status': (request) =>
        request.headers.get('X-Api-Key') === 'new0'.repeat(8) ? json({ ok: true }) : apiError(401, 'unauthorized'),
    });
    await loadSession();
    await expect(api.get('/system/status')).resolves.toEqual({ ok: true });
    expect(calls.map((c) => new URL(c.url).pathname)).toEqual([
      '/initialize.json',
      '/api/v1/system/status',
      '/initialize.json',
      '/api/v1/system/status',
    ]);
    expect(assign).not.toHaveBeenCalled();
  });

  it('raw returns the unread Response, with the same 401 retry and error mapping', async () => {
    let n = 0;
    mockApi({
      'GET /initialize.json': () => json(init(n++ === 0 ? 'old0'.repeat(8) : 'new0'.repeat(8))),
      'POST /api/v1/style/preview': (request) =>
        request.headers.get('X-Api-Key') === 'new0'.repeat(8)
          ? new Response(new Uint8Array([0x89, 0x50]), { status: 200, headers: { 'Content-Type': 'image/png', 'X-Video-Duration-Ms': '5' } })
          : apiError(401, 'unauthorized'),
      'POST /api/v1/style/broken': () => new Response('<html>Bad gateway</html>', { status: 502 }),
    });
    await loadSession();
    const res = await request<Response>('POST', '/style/preview', { body: { a: 1 }, raw: true });
    expect(res.headers.get('X-Video-Duration-Ms')).toBe('5');
    expect((await res.blob()).size).toBe(2);
    await expect(request('POST', '/style/broken', { raw: true })).rejects.toMatchObject({ status: 502, code: 'upstream_error' });
  });

  it('401 without a session goes to the login page with returnUrl', async () => {
    window.history.replaceState(null, '', '/activity/queue?page=2');
    mockApi({ 'GET /initialize.json': apiError(401, 'unauthorized') });
    await expect(loadSession()).rejects.toMatchObject({ status: 401 });
    expect(assign).toHaveBeenCalledWith(`/login?returnUrl=${encodeURIComponent('/activity/queue?page=2')}`);
  });

  it('401 that persists after the refetch goes to login', async () => {
    let n = 0;
    mockApi({
      'GET /initialize.json': () => (n++ === 0 ? json(init('a'.repeat(32))) : apiError(401, 'unauthorized')),
      'GET /api/v1/queue': apiError(401, 'unauthorized'),
    });
    await loadSession();
    await expect(api.get('/queue')).rejects.toMatchObject({ status: 401 });
    expect(assign).toHaveBeenCalledWith(expect.stringMatching(/^\/login\?returnUrl=/));
  });

  it('with Basic auth a 401 reloads so the browser prompts', async () => {
    setAuthMethod('basic');
    mockApi({ 'GET /initialize.json': apiError(401, 'unauthorized') });
    await expect(loadSession()).rejects.toBeInstanceOf(ApiError);
    expect(reload).toHaveBeenCalled();
    expect(assign).not.toHaveBeenCalled();
  });

  it('403 setup_required sends the browser to the setup account step', async () => {
    mockApi({ 'GET /api/v1/languages': apiError(403, 'setup_required') });
    await expect(api.get('/languages')).rejects.toMatchObject({ code: 'setup_required' });
    expect(assign).toHaveBeenCalledWith('/setup/account');
  });

  it('other errors do not navigate', async () => {
    mockApi({ 'DELETE /api/v1/outputs/4': apiError(404, 'not_found') });
    await expect(api.delete('/outputs/4')).rejects.toMatchObject({ code: 'not_found' });
    expect(assign).not.toHaveBeenCalled();
  });
});
