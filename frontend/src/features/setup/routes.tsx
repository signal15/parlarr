import type { RouteObject } from 'react-router';
import { SetupIndex, SetupWizard } from './SetupWizard';
import { STEPS } from './steps';

/** `/setup` and one route per step (`/setup/account` …), outside the shell (03-ui.md §2, §5.2). */
export const routes: RouteObject[] = [
  {
    path: 'setup',
    handle: { bare: true },
    children: [
      { index: true, element: <SetupIndex /> },
      ...STEPS.map((step) => ({ path: step, element: <SetupWizard step={step} /> })),
      { path: '*', element: <SetupIndex /> },
    ],
  },
];
