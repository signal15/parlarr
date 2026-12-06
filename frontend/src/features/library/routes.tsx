import type { RouteObject } from 'react-router';
import { LibraryPage } from './LibraryPage';

/** Movies and Series (03-ui.md §2, §5.3). */
export const routes: RouteObject[] = [
  { path: 'movies', element: <LibraryPage key="movie" kind="movie" /> },
  { path: 'series', element: <LibraryPage key="series" kind="series" /> },
];
