import { notifications } from '@mantine/notifications';
import { keys } from '../../api/keys';
import { invalidateSoon, type EventHandler, type EventHandlers } from '../../api/ws';
import i18n from '../../i18n';

interface SyncFinished {
  added: number;
  updated: number;
  removed: number;
  errors: string[];
}

interface ItemChanged {
  kind: 'movie' | 'series' | 'episode' | 'media_file';
  id: number;
}

/** Outputs changed: title pages, file details and the lists' generation badges. */
const outputsChanged: EventHandler = (_, queryClient) => {
  for (const key of ['outputs', 'mediafiles', 'movies', 'series']) invalidateSoon(queryClient, [key]);
};

/** Library WebSocket handlers (03-ui.md §8, owner PR-16). */
export const handlers: EventHandlers = {
  'output.written': outputsChanged,
  'output.deleted': outputsChanged,
  'library.sync_finished': (data, queryClient) => {
    for (const key of ['movies', 'series', 'library', 'recommendations']) invalidateSoon(queryClient, [key]);
    const s = data as Partial<SyncFinished>;
    const errors = s.errors ?? [];
    const counts = i18n.t('library:sync.counts', { added: s.added ?? 0, updated: s.updated ?? 0, removed: s.removed ?? 0 });
    notifications.show({
      color: errors.length ? 'yellow' : undefined,
      title: i18n.t('library:sync.finished'),
      message: errors.length ? `${counts} ${i18n.t('library:sync.errors', { count: errors.length, first: errors[0] })}` : counts,
    });
  },
  'library.item_changed': (data, queryClient) => {
    const { kind, id } = data as unknown as ItemChanged;
    if (kind === 'movie') {
      invalidateSoon(queryClient, keys.movie(id));
      invalidateSoon(queryClient, ['movies', 'list']);
    } else if (kind === 'series') {
      invalidateSoon(queryClient, keys.series(id));
      invalidateSoon(queryClient, ['series', 'list']);
    } else {
      // Episodes and files belong to a title the event does not name: refresh both kinds.
      for (const key of ['series', 'movies', 'mediafiles']) invalidateSoon(queryClient, [key]);
    }
  },
};
