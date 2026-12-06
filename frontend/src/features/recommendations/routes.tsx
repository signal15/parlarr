import type { RouteObject } from 'react-router';
import { AddPage } from './AddPage';
import { RecommendationsPage } from './RecommendationsPage';
import { RulesPage } from './RulesPage';

/** Recommendations (03-ui.md §2, §5.7–5.9; D-U3: manual add and rules live here). */
export const routes: RouteObject[] = [
  { path: 'recommendations', element: <RecommendationsPage /> },
  { path: 'recommendations/add', element: <AddPage /> },
  { path: 'recommendations/rules', element: <RulesPage /> },
];
