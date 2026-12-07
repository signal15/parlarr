import { notifications } from '@mantine/notifications';
import { act, render, screen } from '@testing-library/react';
import { MantineProvider } from '@mantine/core';
import { createMemoryRouter, RouterProvider } from 'react-router';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { keys } from '../../api/keys';
import type { EventType } from '../../api/ws';
import { bannerStore } from '../../app/banners';
import { testQueryClient } from '../../test/utils';
import { BUDGET_BANNER_ID } from './budgetBanner';
import { latestProgress, trackJob, type CostSummary, type JobDetail, type JobSummary, type Page } from './data';
import { handlers } from './events';
import { costSummary, detail, job, page } from './testing';

function setup() {
  const queryClient = testQueryClient();
  queryClient.setQueryData(keys.queue({ lane: 'media' }), page([job({ id: 1 }), job({ id: 2, status: 'queued' })]));
  queryClient.setQueryData(keys.history({}), page([job({ id: 9, status: 'failed' })]));
  queryClient.setQueryData(keys.costsSummary(), costSummary());
  const invalidate = vi.spyOn(queryClient, 'invalidateQueries');
  return { queryClient, invalidate };
}

const invalidated = (spy: { mock: { calls: unknown[][] } }) => spy.mock.calls.map(([filters]) => JSON.stringify((filters as { queryKey: unknown }).queryKey));
const queueRows = (queryClient: ReturnType<typeof testQueryClient>) => queryClient.getQueryData<Page<JobSummary>>(keys.queue({ lane: 'media' }))?.records ?? [];

/** Runs Activity's handler for `type` the way the socket client does. */
function emit(type: EventType, data: Record<string, unknown>, queryClient: ReturnType<typeof testQueryClient>) {
  const handler = handlers[type];
  if (!handler) throw new Error(`no handler for ${type}`);
  handler(data, queryClient);
}

describe('activity event handlers', () => {
  afterEach(() => {
    // Flush debounced invalidations so none stays pending into the next test.
    if (vi.isFakeTimers()) vi.runOnlyPendingTimers();
    vi.useRealTimers();
    bannerStore.hide(BUDGET_BANNER_ID);
  });

  it('job.updated replaces the cached row; leaving the active states invalidates the queue', () => {
    vi.useFakeTimers();
    const { queryClient, invalidate } = setup();
    emit('job.updated', { job: job({ id: 2, status: 'running', progress: 0.1 }) }, queryClient);
    expect(queueRows(queryClient)[1]).toMatchObject({ status: 'running', progress: 0.1 });
    vi.advanceTimersByTime(300);
    expect(invalidated(invalidate)).toEqual(['["jobs",2]']); // queued -> running stays active

    emit('job.updated', { job: job({ id: 1, status: 'completed' }) }, queryClient);
    vi.advanceTimersByTime(300);
    expect(invalidated(invalidate)).toContain('["queue"]');
  });

  it('job.completed invalidates history, costs and library keys, and toasts jobs started in this tab', () => {
    vi.useFakeTimers();
    const show = vi.spyOn(notifications, 'show');
    const { queryClient, invalidate } = setup();
    trackJob(1);
    emit('job.completed', { job: job({ id: 1, status: 'completed' }) }, queryClient);
    vi.advanceTimersByTime(300);
    expect(invalidated(invalidate)).toEqual(expect.arrayContaining(['["history"]', '["costs"]', '["outputs"]', '["movies"]', '["recommendations"]']));
    expect(show).toHaveBeenCalledWith(expect.objectContaining({ title: 'Job completed', message: 'Invented Film 1 (2024)' }));
    show.mockClear();
    emit('job.failed', { job: job({ id: 2, status: 'failed' }) }, queryClient); // not started here
    expect(show).not.toHaveBeenCalled();
  });

  it('cost.updated patches today/month and the job’s running cost', () => {
    const { queryClient } = setup();
    queryClient.setQueryData(keys.job(1), detail({ id: 1 }));
    emit('cost.updated', { jobId: 1, jobCostUsd: 0.5, todayUsd: 4, monthUsd: 42.3 }, queryClient);
    expect(queryClient.getQueryData<CostSummary>(keys.costsSummary())).toMatchObject({ todayUsd: 4, monthUsd: 42.3, dailyLimitUsd: 25 });
    expect(queueRows(queryClient)[0].costUsd).toBe(0.5);
    expect(queryClient.getQueryData<JobDetail>(keys.job(1))?.costUsd).toBe(0.5);
    emit('cost.updated', { jobId: null, jobCostUsd: null, todayUsd: 5, monthUsd: 43 }, queryClient);
    expect(queryClient.getQueryData<CostSummary>(keys.costsSummary())?.todayUsd).toBe(5);
  });

  it('job.progress at a stage boundary marks the earlier stage completed in the drawer data', () => {
    const { queryClient } = setup();
    const stage = (name: string, position: number, status: string) => ({
      stage: name, position, status, progress: status === 'running' ? 0.9 : 0, message: null, attempt: 1, error: null, startedAt: null, finishedAt: null, data: null,
    });
    queryClient.setQueryData(keys.job(1), detail({ id: 1, stages: [stage('clean', 7, 'running'), stage('translate', 8, 'pending')] }));
    const progress = { jobId: 1, status: 'running', stage: 'translate', stageIndex: 8, stageCount: 12, stageProgress: 0, overall: 0.5, message: '', done: 0, total: 8, etaSeconds: null, costUsd: 0 };
    emit('job.progress', progress, queryClient);
    expect(queryClient.getQueryData<JobDetail>(keys.job(1))?.stages[0]).toMatchObject({ status: 'completed', progress: 1 });
    const before = queryClient.getQueryData(keys.job(1));
    emit('job.progress', progress, queryClient);
    expect(queryClient.getQueryData(keys.job(1))).toBe(before); // no change, no new object
  });

  it('drops remembered batch counters when the job leaves running or changes stage', () => {
    vi.useFakeTimers(); // afterEach flushes the debounced invalidations
    const { queryClient } = setup();
    const progress = (jobId: number, stage: string) => ({ jobId, status: 'running', stage, stageIndex: 8, stageCount: 12, stageProgress: 0.5, overall: 0.5, message: '', done: 5, total: 8, etaSeconds: null, costUsd: 0 });
    emit('job.progress', progress(1, 'translate'), queryClient);
    emit('job.updated', { job: job({ id: 1, status: 'running', currentStage: 'translate' }) }, queryClient);
    expect(latestProgress(1)).toBeDefined(); // same stage, still running
    emit('job.updated', { job: job({ id: 1, status: 'running', currentStage: 'clean' }) }, queryClient);
    expect(latestProgress(1)).toBeUndefined();
    emit('job.progress', progress(1, 'translate'), queryClient);
    emit('job.updated', { job: job({ id: 1, status: 'queued', currentStage: 'translate' }) }, queryClient); // plain retry
    expect(latestProgress(1)).toBeUndefined();
    emit('job.progress', progress(2, 'translate'), queryClient);
    emit('job.completed', { job: job({ id: 2, status: 'completed', currentStage: 'translate' }) }, queryClient);
    expect(latestProgress(2)).toBeUndefined();
  });

  it('budget.cap_reached shows the dismissible banner with Open queue and Budget settings', () => {
    vi.useFakeTimers();
    const { queryClient, invalidate } = setup();
    emit('budget.cap_reached', { scope: 'daily', limitUsd: 25, spentUsd: 25.4, estimateUsd: 0.8, jobId: 1, jobTitle: 'Le Voyage de Mireille (2021)' }, queryClient);
    vi.advanceTimersByTime(300);
    expect(invalidated(invalidate)).toEqual(expect.arrayContaining(['["queue"]', '["costs"]']));
    const banner = bannerStore.get().find((b) => b.id === BUDGET_BANNER_ID);
    expect(banner).toMatchObject({ tone: 'warning', dismissible: true });
    expect(banner?.message).toBe('Daily budget reached: $25.40 of $25.00 spent today. “Le Voyage de Mireille (2021)” is paused.');
    vi.useRealTimers();
    const router = createMemoryRouter([{ path: '*', element: <>{banner?.actions}</> }]);
    render(
      <MantineProvider env="test">
        <RouterProvider router={router} />
      </MantineProvider>,
    );
    expect(screen.getByRole('link', { name: 'Open queue' })).toHaveAttribute('href', '/activity/queue');
    expect(screen.getByRole('link', { name: 'Budget settings' })).toHaveAttribute('href', '/settings/translation#budgets');
    act(() => bannerStore.hide(BUDGET_BANNER_ID));
    emit('budget.cap_reached', { scope: 'price_unknown', limitUsd: null, spentUsd: 0, estimateUsd: null, jobId: 2, jobTitle: null }, queryClient);
    expect(bannerStore.get().find((b) => b.id === BUDGET_BANNER_ID)?.message).toBe('A job uses a model with no price in the price table.');
  });

  it('an unknown price names the model and links to the price table (issue #10)', () => {
    const { queryClient } = setup();
    emit('budget.cap_reached', { scope: 'price_unknown', limitUsd: null, spentUsd: 0, estimateUsd: null, jobId: 2, jobTitle: 'Le Voyage de Mireille (2021)', model: 'invented-chat-8b' }, queryClient);
    const banner = bannerStore.get().find((b) => b.id === BUDGET_BANNER_ID);
    expect(banner?.message).toBe('A job uses invented-chat-8b, which has no price in the price table. “Le Voyage de Mireille (2021)” is paused.');
    const router = createMemoryRouter([{ path: '*', element: <>{banner?.actions}</> }]);
    render(
      <MantineProvider env="test">
        <RouterProvider router={router} />
      </MantineProvider>,
    );
    expect(screen.getByRole('link', { name: 'Price table' })).toHaveAttribute('href', '/settings/translation#price-table');
    expect(screen.queryByRole('link', { name: 'Budget settings' })).not.toBeInTheDocument();
  });
});
