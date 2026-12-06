import { createBrowserRouter, Navigate, type RouteObject } from 'react-router';
import { getUrlBase } from '../api/client';
import { Boot } from './guards';
import { NotFound } from './NotFound';

/** Route handle: `bare` routes (login, setup) render outside the shell in a centred card. */
export interface RouteHandle {
  bare?: boolean;
}

/** Every `features/*\/routes.tsx` exports `routes` (03-ui.md §1, D-U1): no list to edit. */
export const featureRoutes: RouteObject[] = Object.values(
  import.meta.glob<{ routes: RouteObject[] }>('../features/*/routes.tsx', { eager: true }),
).flatMap((mod) => mod.routes);

const isBare = (route: RouteObject) => (route.handle as RouteHandle | undefined)?.bare === true;

/** Route tree: bare routes, then the shell (boot guard) with its redirects and the 404. */
export function buildRoutes(routes: RouteObject[] = featureRoutes): RouteObject[] {
  return [
    ...routes.filter(isBare),
    {
      element: <Boot />,
      children: [
        { index: true, element: <Navigate to="/movies" replace /> },
        { path: 'activity', element: <Navigate to="/activity/queue" replace /> },
        { path: 'settings', element: <Navigate to="/settings/general" replace /> },
        { path: 'system', element: <Navigate to="/system/status" replace /> },
        ...routes.filter((r) => !isBare(r)),
        { path: '*', element: <NotFound /> },
      ],
    },
  ];
}

/** Browser router under the URL base taken from `<base href>` (03-ui.md §3.5). */
export function createRouter() {
  return createBrowserRouter(buildRoutes(), { basename: getUrlBase() || '/' });
}
