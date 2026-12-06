import { MantineProvider } from '@mantine/core';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render } from '@testing-library/react';
import type { ReactElement } from 'react';
import { createMemoryRouter, RouterProvider, type RouteObject } from 'react-router';
import { vi } from 'vitest';
import { colorSchemeManager, cssVariablesResolver, theme } from '../theme/theme';

/** JSON response with the given status. */
export function json(body: unknown, status = 200): Response {
  return new Response(status === 204 ? null : JSON.stringify(body), {
    status,
    headers: { 'Content-Type': 'application/json' },
  });
}

/** Error body in the 01-architecture.md §10 shape. */
export function apiError(status: number, code: string, message = code, requestId = 'req-test-1'): Response {
  return json({ code, message, details: null, requestId }, status);
}

type Handler = Response | ((request: Request) => Response | Promise<Response>);

/**
 * Stubs `fetch` with routes keyed "METHOD /path" (path without query). An unmatched request fails
 * the test, so mocks stay complete. Returns the spy; `calls` lists the requests seen.
 */
export function mockApi(routes: Record<string, Handler>) {
  const calls: Request[] = [];
  const spy = vi.spyOn(globalThis, 'fetch').mockImplementation(async (input, init) => {
    const request = new Request(new URL(String(input), window.location.origin), init);
    calls.push(request);
    const key = `${request.method} ${new URL(request.url).pathname}`;
    const handler = routes[key];
    if (!handler) throw new Error(`Unmocked request: ${key}`);
    return typeof handler === 'function' ? handler(request) : handler.clone();
  });
  return { spy, calls };
}

/** In-memory WebSocket for the socket hook; tests drive it with open/message/close. */
export class FakeWebSocket {
  static instances: FakeWebSocket[] = [];
  static get last(): FakeWebSocket {
    return FakeWebSocket.instances[FakeWebSocket.instances.length - 1];
  }

  readonly url: string;
  readonly sent: string[] = [];
  closed = false;
  onopen: (() => void) | null = null;
  onmessage: ((event: { data: string }) => void) | null = null;
  onclose: ((event: { code: number }) => void) | null = null;

  constructor(url: string) {
    this.url = url;
    FakeWebSocket.instances.push(this);
  }

  send(data: string) {
    this.sent.push(data);
  }

  close() {
    this.closed = true;
  }

  // Test controls
  open() {
    this.onopen?.();
  }

  message(type: string, data: Record<string, unknown> = {}) {
    this.onmessage?.({ data: JSON.stringify({ type, data }) });
  }

  drop(code = 1006) {
    this.onclose?.({ code });
  }
}

export function testQueryClient(): QueryClient {
  return new QueryClient({ defaultOptions: { queries: { retry: false, staleTime: Infinity }, mutations: { retry: false } } });
}

/** Renders routes in a memory router with Mantine and a fresh query client. */
export function renderRoutes(routes: RouteObject[], { path = '/', queryClient = testQueryClient() } = {}) {
  const router = createMemoryRouter(routes, { initialEntries: [path] });
  const view = render(
    <MantineProvider
      env="test"
      theme={theme}
      colorSchemeManager={colorSchemeManager}
      defaultColorScheme="dark"
      cssVariablesResolver={cssVariablesResolver(false)}
    >
      <QueryClientProvider client={queryClient}>
        <RouterProvider router={router} />
      </QueryClientProvider>
    </MantineProvider>,
  );
  return { ...view, router, queryClient };
}

/** Renders one element at `/` (components that need the router or query client). */
export function renderUi(ui: ReactElement, options: { queryClient?: QueryClient } = {}) {
  return renderRoutes([{ path: '*', element: ui }], options);
}
