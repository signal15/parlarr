import { invalidateSoon, type EventHandler, type EventHandlers } from '../../api/ws';
import { keys } from '../../api/keys';

const onTask: EventHandler = (_data, queryClient) => {
  invalidateSoon(queryClient, keys.systemTasks());
};

/**
 * System pages (03-ui.md §8): task runs refresh Tasks, and a finished backup or update check its
 * page. Every update-check job change refreshes Updates too: a failed attempt that will be retried
 * goes back to the queue without `task.finished`, and its stored error must show at once.
 */
export const handlers: EventHandlers = {
  'job.updated': (data, queryClient) => {
    const { job } = data as { job?: { type?: string } };
    if (job?.type === 'update_check') invalidateSoon(queryClient, keys.systemUpdates());
  },
  'task.started': onTask,
  'task.finished': (data, queryClient) => {
    onTask(data, queryClient);
    if (data.name === 'backup') invalidateSoon(queryClient, keys.systemBackups());
    if (data.name === 'update_check') invalidateSoon(queryClient, keys.systemUpdates());
  },
};
