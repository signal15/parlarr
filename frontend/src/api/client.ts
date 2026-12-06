import { toAuthMethod, type AuthMethod, type ErrorResponse, type InitializeResponse } from './shell-types';

/** Error shape of 01-architecture.md §10, thrown for every non-2xx response. */
export class ApiError extends Error {
  readonly status: number;
  readonly code: string;
  readonly details: ErrorResponse['details'];
  readonly requestId: string | null;

  constructor(status: number, code: string, message: string, details: ErrorResponse['details'], requestId: string | null) {
    super(message);
    this.name = 'ApiError';
    this.status = status;
    this.code = code;
    this.details = details;
    this.requestId = requestId;
  }
}

const CODE_BY_STATUS: Record<number, string> = {
  400: 'bad_request',
  401: 'unauthorized',
  403: 'forbidden',
  404: 'not_found',
  409: 'conflict',
  413: 'payload_too_large',
  422: 'validation_error',
  429: 'rate_limited',
  502: 'upstream_error',
  503: 'unavailable',
};

/** URL base from the `<base href>` the backend writes: "" at the root, "/parlarr" under a base. */
export function getUrlBase(): string {
  return new URL(document.baseURI).pathname.replace(/\/$/, '');
}

// The API key lives only in memory (SEC-12); it is read from /initialize.json on every load.
const session: { apiKey: string | null; authMethod: AuthMethod } = { apiKey: null, authMethod: 'forms' };
let refreshing: Promise<InitializeResponse> | null = null;

export function getApiKey(): string | null {
  return session.apiKey;
}

export function setAuthMethod(method: AuthMethod): void {
  session.authMethod = method;
}

/** Test helper: forget the key and auth method. */
export function resetSession(): void {
  session.apiKey = null;
  session.authMethod = 'forms';
  refreshing = null;
}

/** Full-page navigation (leaves the SPA); one object so tests can observe it. */
export const browser = {
  assign: (url: string) => window.location.assign(url),
  reload: () => window.location.reload(),
};

/** Forms auth: full-page navigation to the login page; Basic auth: reload so the browser prompts. */
export function redirectToLogin(): void {
  if (session.authMethod === 'basic') {
    browser.reload();
    return;
  }
  const returnUrl = window.location.pathname + window.location.search;
  browser.assign(`${getUrlBase()}/login?returnUrl=${encodeURIComponent(returnUrl)}`);
}

async function toApiError(res: Response): Promise<ApiError> {
  let body: Partial<ErrorResponse> = {};
  try {
    body = (await res.json()) as Partial<ErrorResponse>;
  } catch {
    // Not JSON (proxy error page): fall back to the status.
  }
  const code = body.code ?? CODE_BY_STATUS[res.status] ?? (res.status >= 500 ? 'internal_error' : 'bad_request');
  return new ApiError(res.status, code, body.message ?? res.statusText, body.details ?? null, body.requestId ?? null);
}

async function send(input: string, init: RequestInit): Promise<Response> {
  try {
    return await fetch(input, init);
  } catch (error) {
    if (error instanceof DOMException && error.name === 'AbortError') throw error;
    throw new ApiError(0, 'network_error', error instanceof Error ? error.message : String(error), null, null);
  }
}

/** `GET {urlBase}/initialize.json` (session auth): stores the API key, 401 → login. */
export async function loadSession(): Promise<InitializeResponse> {
  const res = await send(`${getUrlBase()}/initialize.json`, { headers: { Accept: 'application/json' }, cache: 'no-store' });
  if (!res.ok) {
    const error = await toApiError(res);
    if (res.status === 401) redirectToLogin();
    throw error;
  }
  const init = (await res.json()) as InitializeResponse;
  session.apiKey = init.apiKey;
  session.authMethod = toAuthMethod(init.authMethod);
  return init;
}

/** Refetches initialize.json once even when several requests hit a 401 together. */
export function refreshSession(): Promise<InitializeResponse> {
  refreshing ??= loadSession().finally(() => {
    refreshing = null;
  });
  return refreshing;
}

export type QueryParams = Record<string, string | number | boolean | null | undefined | (string | number)[]>;

export function apiUrl(path: string, params: QueryParams = {}): string {
  const url = new URL(`${getUrlBase()}/api/v1${path}`, window.location.origin);
  for (const [key, value] of Object.entries(params)) {
    if (value == null) continue;
    for (const item of Array.isArray(value) ? value : [value]) url.searchParams.append(key, String(item));
  }
  return url.pathname + url.search;
}

/** URL the browser fetches by itself (posters, downloads): the key goes in `apikey` (D-U10). */
export function mediaUrl(path: string, params: QueryParams = {}): string {
  return apiUrl(path, { ...params, apikey: session.apiKey });
}

interface RequestOptions {
  params?: QueryParams;
  body?: unknown;
  signal?: AbortSignal;
  /** Return the successful `Response` unread, for bodies that are not JSON (images). */
  raw?: boolean;
}

/** One `/api/v1` call with `X-Api-Key`; error bodies become `ApiError`. */
export async function request<T>(method: string, path: string, options: RequestOptions = {}, retried = false): Promise<T> {
  const headers: Record<string, string> = { Accept: options.raw ? '*/*' : 'application/json' };
  if (session.apiKey) headers['X-Api-Key'] = session.apiKey;
  // FormData (file uploads) sets its own multipart Content-Type with the boundary.
  const form = options.body instanceof FormData;
  if (options.body !== undefined && !form) headers['Content-Type'] = 'application/json';
  const res = await send(apiUrl(path, options.params), {
    method,
    headers,
    body: options.body === undefined ? undefined : form ? (options.body as FormData) : JSON.stringify(options.body),
    signal: options.signal,
  });
  if (res.status === 401 && !retried && session.apiKey) {
    // The key may have been regenerated in another tab (03-ui.md §3.5 step 4).
    await refreshSession();
    return request<T>(method, path, options, true);
  }
  if (!res.ok) {
    const error = await toApiError(res);
    if (error.status === 401) redirectToLogin();
    else if (error.code === 'setup_required') browser.assign(`${getUrlBase()}/setup/account`);
    throw error;
  }
  if (options.raw) return res as T;
  if (res.status === 204) return undefined as T;
  const text = await res.text(); // empty for bodiless answers such as the restart's 202
  return (text ? JSON.parse(text) : undefined) as T;
}

export const api = {
  get: <T>(path: string, params?: QueryParams, signal?: AbortSignal) => request<T>('GET', path, { params, signal }),
  post: <T>(path: string, body?: unknown) => request<T>('POST', path, { body }),
  put: <T>(path: string, body: unknown) => request<T>('PUT', path, { body }),
  delete: <T>(path: string, params?: QueryParams) => request<T>('DELETE', path, { params }),
};
