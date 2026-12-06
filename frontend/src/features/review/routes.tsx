import type { RouteObject } from 'react-router';
import { ReviewPage } from './ReviewPage';

/** Cue review editor (03-ui.md §2, §5.6). */
export const routes: RouteObject[] = [{ path: 'cuesets/:cueSetId/review', element: <ReviewPage /> }];
