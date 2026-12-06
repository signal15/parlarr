import type { RouteObject } from 'react-router';
import { BackupPage } from './BackupPage';
import { LogsPage } from './LogsPage';
import { StatusPage } from './StatusPage';
import { TasksPage } from './TasksPage';
import { UpdatesPage } from './UpdatesPage';

/** System pages (03-ui.md §2, §5.12); `/system` redirects to Status in the router. */
export const routes: RouteObject[] = [
  { path: 'system/status', element: <StatusPage /> },
  { path: 'system/tasks', element: <TasksPage /> },
  { path: 'system/logs', element: <LogsPage /> },
  { path: 'system/backup', element: <BackupPage /> },
  { path: 'system/updates', element: <UpdatesPage /> },
];
