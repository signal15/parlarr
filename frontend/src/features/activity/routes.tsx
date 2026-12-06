import type { RouteObject } from 'react-router';
import { BlocklistPage } from './BlocklistPage';
import { CostsPage } from './CostsPage';
import { FailedPage, HistoryPage } from './HistoryPage';
import { QueuePage } from './QueuePage';

/** Activity (03-ui.md §5.10, D-U2): five pages; `/activity` redirects to the queue (shell). */
export const routes: RouteObject[] = [
  { path: 'activity/queue', element: <QueuePage /> },
  { path: 'activity/history', element: <HistoryPage /> },
  { path: 'activity/failed', element: <FailedPage /> },
  { path: 'activity/blocklist', element: <BlocklistPage /> },
  { path: 'activity/costs', element: <CostsPage /> },
];
