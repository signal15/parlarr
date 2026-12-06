import type { RouteObject } from 'react-router';
import { EpisodeFilePage, MoviePage, SeriesPage } from './pages';

/** Title detail (03-ui.md §2, §5.4, §5.5). */
export const routes: RouteObject[] = [
  { path: 'movies/:movieId', element: <MoviePage /> },
  { path: 'series/:seriesId', element: <SeriesPage /> },
  { path: 'series/:seriesId/files/:mediaFileId', element: <EpisodeFilePage /> },
];
