import { keys } from '../../api/keys';
import { invalidateSoon, type EventHandlers } from '../../api/ws';

/**
 * 03-ui.md §8: a section saved anywhere refetches its cached copy (an open form with edits shows
 * "Changed in another session" instead of losing them, §7.5); connection changes refetch the lists.
 * The shell already handles `ui` (theme and formats).
 */
export const handlers: EventHandlers = {
  'settings.updated': (data, queryClient) => {
    const section = typeof data.section === 'string' ? data.section : null;
    if (!section || section === 'ui') return;
    invalidateSoon(queryClient, keys.settings(section));
    if (section === 'languages') invalidateSoon(queryClient, ['recommendations']);
    // The note that a local server's models cost nothing follows the saved URL (issue #10).
    if (section === 'translation') invalidateSoon(queryClient, keys.systemStatus());
  },
  'connections.changed': (_data, queryClient) => invalidateSoon(queryClient, ['connections']),
};
