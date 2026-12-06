import { notifications } from '@mantine/notifications';
import { invalidateSoon, type EventHandlers } from '../../api/ws';
import i18n from '../../i18n';

/**
 * Recommendations' WebSocket handlers (03-ui.md §5.7 "Live", §8). Finished generate jobs already
 * invalidate `['recommendations']` in Activity's handlers.
 */
export const handlers: EventHandlers = {
  'recommendations.new': (data, queryClient) => {
    invalidateSoon(queryClient, ['recommendations']);
    const count = Number(data.count ?? 0);
    if (count > 0) notifications.show({ title: i18n.t('recommendations:events.new', { count }), message: '' });
  },
  'library.sync_finished': (_, queryClient) => invalidateSoon(queryClient, ['recommendations']),
  'job.created': (_, queryClient) => invalidateSoon(queryClient, ['recommendations']),
  'task.finished': (data, queryClient) => {
    if (data.name === 'recommendations_refresh') invalidateSoon(queryClient, ['system', 'tasks']);
  },
};
