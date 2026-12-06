import type { HandlerSet } from '../api';
import { MOCK_ROOT_FOLDERS } from '../fixtures/connections';
import { settingsState } from '../fixtures/settings';
import { freshInstance, setupState } from '../fixtures/setup';

/**
 * First-run wizard (03-ui.md §5.2). List it before `settings`, `connections` and `base`; it seeds
 * their stores as a fresh install, answers `POST /library/sync` and reports root folders against
 * the saved library roots. State `default` starts with no account; `empty` starts after the
 * account step (credentials exist, nothing else is set).
 */
export const setup: HandlerSet = (context) => {
  freshInstance(context, { account: context.state === 'empty' });
  return [
    {
      method: 'POST',
      path: '/api/v1/library/sync',
      reply: ({ body }) => {
        setupState(context).syncs.push((body ?? {}) as Record<string, unknown>);
        return { status: 202, body: { id: 41, created: true, status: 'queued' } };
      },
    },
    {
      method: 'GET',
      path: '/api/v1/connections/:id/rootfolders',
      reply: () => {
        const roots = (settingsState(context).values.media_management?.libraryRoots ?? []) as string[];
        return { body: MOCK_ROOT_FOLDERS.map((folder) => ({ ...folder, inLibraryRoots: roots.includes(folder.localPath ?? folder.path) })) };
      },
    },
  ];
};
