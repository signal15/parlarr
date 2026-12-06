import { invalidateSoon, type EventHandlers } from '../../api/ws';

/**
 * Cue review WebSocket handlers (03-ui.md §5.4, §5.6 "Live"): an edit refetches that set and its
 * cue lists (cards with unsaved edits keep their draft), the title pages' cue set lists (flagged
 * count) and the outputs, which are now out of date; written outputs refetch the cue sets, whose
 * `renderedAt` clears the out-of-date notice after a re-render.
 */
export const handlers: EventHandlers = {
  'cueset.updated': (data, queryClient) => {
    invalidateSoon(queryClient, ['cuesets', data.cueSetId]);
    for (const key of [['cuesets', 'list'], ['outputs'], ['mediafiles'], ['movies'], ['series']]) invalidateSoon(queryClient, key);
  },
  'output.written': (_, queryClient) => invalidateSoon(queryClient, ['cuesets']),
};
