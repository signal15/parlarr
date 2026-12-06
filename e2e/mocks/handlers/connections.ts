import type { ConnectionResource } from '../../../frontend/src/features/settings/types';
import { errorReply, type HandlerSet, type MockReply } from '../api';
import { API_KEY } from '../base';
import { connectionsState, MOCK_ROOT_FOLDERS, mockWebhook } from '../fixtures/connections';

type Values = Record<string, unknown>;

/** A saved config: typed secrets become `null` + `<field>Set: true` (01-architecture.md §7). */
function mask(config: Values, previous: Values = {}): Values {
  const out: Values = { ...config };
  for (const [key, value] of Object.entries(config)) {
    if (!/(apiKey|token|password|accessToken|webhookUrl|urls)$/i.test(key)) continue;
    out[`${key}Set`] = typeof value === 'string' ? value !== '' : previous[`${key}Set`] === true;
    out[key] = null;
  }
  return out;
}

/**
 * Connect tab (03-ui.md §7.7). States: `empty` = kinds but no connections and no Bazarr command,
 * `error` = the kinds request fails, `loading` = it never answers.
 */
export const connections: HandlerSet = (context) => {
  const s = () => connectionsState(context, context.state === 'empty');
  const find = (id: string) => s().connections.find((c) => c.id === Number(id));
  return [
    {
      method: 'GET',
      path: '/api/v1/connections/schema',
      reply: (): MockReply => {
        if (context.state === 'error') return errorReply();
        if (context.state === 'loading') return 'never';
        return s().kinds ? { body: s().kinds } : errorReply(404, 'not_found', 'Not Found');
      },
    },
    { method: 'GET', path: '/api/v1/connections', reply: () => ({ body: s().connections }) },
    {
      method: 'POST',
      path: '/api/v1/connections',
      reply: ({ body }) => {
        const request = body as { kind: string; name: string; enabled?: boolean; config: Values };
        s().writes.push({ method: 'POST', path: '/connections', body: request });
        if (s().connections.some((c) => c.name === request.name)) return errorReply(409, 'conflict', 'A connection with this name already exists');
        const kind = s().kinds?.find((k) => k.kind === request.kind);
        const created: ConnectionResource = {
          id: Math.max(0, ...s().connections.map((c) => c.id)) + 1,
          kind: request.kind,
          category: kind?.category ?? 'library',
          name: request.name,
          enabled: request.enabled ?? true,
          config: mask(request.config),
          createdAt: '2026-01-15T12:00:00Z',
          updatedAt: '2026-01-15T12:00:00Z',
        };
        s().connections.push(created);
        return { status: 201, body: created };
      },
    },
    {
      method: 'PUT',
      path: '/api/v1/connections/:id',
      reply: ({ params, body }) => {
        const current = find(params.id);
        if (!current) return errorReply(404, 'not_found', 'Not Found');
        const request = body as { name: string; enabled: boolean; config: Values };
        s().writes.push({ method: 'PUT', path: `/connections/${params.id}`, body: request });
        Object.assign(current, { name: request.name, enabled: request.enabled, config: mask(request.config, current.config) });
        return { body: current };
      },
    },
    {
      method: 'DELETE',
      path: '/api/v1/connections/:id',
      reply: ({ params }) => {
        s().connections = s().connections.filter((c) => c.id !== Number(params.id));
        return { status: 204 };
      },
    },
    {
      method: 'POST',
      path: '/api/v1/connections/test',
      reply: ({ body }) => {
        s().writes.push({ method: 'POST', path: '/connections/test', body: body as Values });
        return { body: s().testResult };
      },
    },
    { method: 'POST', path: '/api/v1/connections/:id/test', reply: () => ({ body: s().testResult }) },
    { method: 'GET', path: '/api/v1/connections/:id/rootfolders', reply: () => ({ body: MOCK_ROOT_FOLDERS }) },
    { method: 'GET', path: '/api/v1/connections/:id/webhook', reply: ({ params }) => ({ body: mockWebhook(Number(params.id), API_KEY) }) },
    {
      method: 'GET',
      path: '/api/v1/integrations/bazarr/command',
      reply: () => (s().bazarr ? { body: s().bazarr } : errorReply(404, 'not_found', 'Not Found')),
    },
  ];
};
