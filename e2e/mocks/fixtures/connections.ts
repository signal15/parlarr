import type { BazarrCommandInfo, CheckResult, ConnectionKindSchema, ConnectionResource } from '../../../frontend/src/features/settings/types';
import { MOCK_KINDS, MOCK_ROOT_FOLDERS, MOCK_ROOTS_WARNING, mockBazarrCommand, mockConnections, mockWebhook } from '../../../frontend/src/features/settings/fixtures/connections';
import type { MockContext, MockHandle } from '../api';
import { API_KEY } from '../base';

export { MOCK_KINDS, MOCK_ROOT_FOLDERS, MOCK_ROOTS_WARNING, mockConnections, mockWebhook };

/** What the connection mocks serve and record. */
export interface ConnectionsState {
  /** `GET /connections/schema`; null answers 404 (before PR-12). */
  kinds: ConnectionKindSchema[] | null;
  connections: ConnectionResource[];
  /** `GET /integrations/bazarr/command`; null answers 404 (before PR-13). */
  bazarr: BazarrCommandInfo | null;
  /** Bodies of POST/PUT /connections and POST /connections/test, in order. */
  writes: { method: string; path: string; body: Record<string, unknown> }[];
  testResult: CheckResult;
}

export function connectionsState(target: Pick<MockContext, 'store'> | Pick<MockHandle, 'store'>, empty = false): ConnectionsState {
  target.store.connections ??= {
    kinds: structuredClone(MOCK_KINDS),
    connections: empty ? [] : mockConnections(),
    bazarr: empty ? null : mockBazarrCommand(API_KEY),
    writes: [],
    testResult: { ok: true, message: 'Sonarr 4.0.15 answered; 214 series, 2 root folders.', details: { version: '4.0.15' } },
  } satisfies ConnectionsState;
  return target.store.connections as ConnectionsState;
}
