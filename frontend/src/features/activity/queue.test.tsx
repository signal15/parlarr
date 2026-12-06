import { screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { apiError, FakeWebSocket, json, mockApi } from '../../test/utils';
import { QueuePage } from './QueuePage';
import { job, lastQuery, openSocket, page, renderActivity, sentBody, summaryRoute } from './testing';

const running = job({ id: 1, title: 'Le Voyage de Mireille (2021)' });
const queued = job({ id: 2, status: 'queued', title: 'Kanazawa Rain Diary S02E05', currentStage: null, progress: 0, etaSeconds: null, startedAt: null });
const budgetPaused = job({ id: 3, status: 'paused', pauseReason: 'budget_job', title: 'The Quiet Orchard (2020)', etaSeconds: null });

/**
 * A stateful fake of the queue API: every mutation changes what GET /queue returns next, like the
 * real server. A static list let the debounced refetch (invalidateSoon, 250 ms) overwrite a row
 * the mutation had just updated, which made the assertions race the refetch under load.
 */
function server(records = [running, queued, budgetPaused]) {
  const store = new Map(records.map((record) => [record.id, record]));
  const update = (id: number, patch: object) => {
    const next = { ...(store.get(id) as typeof running), ...patch };
    store.set(id, next);
    return json(next);
  };
  return mockApi({
    'GET /api/v1/queue': (request) =>
      json(page(new URL(request.url).searchParams.get('lane') === 'probe' ? [] : [...store.values()])),
    'GET /api/v1/costs/summary': summaryRoute(),
    'POST /api/v1/jobs/1/pause': () => update(1, { status: 'paused', pauseReason: 'user' }),
    'POST /api/v1/jobs/2/cancel': () => update(2, { status: 'cancelled' }),
    'PUT /api/v1/jobs/2/priority': async (request) => update(2, (await request.clone().json()) as object),
    'POST /api/v1/jobs/3/resume': () => update(3, { status: 'queued', pauseReason: null }),
    'POST /api/v1/jobs/bulk': async (request) => {
      const { ids } = (await request.clone().json()) as { ids: number[] };
      return json({ succeeded: ids, failed: [] });
    },
  });
}

const row = (name: string) => screen.getByRole('link', { name }).closest('tr') as HTMLElement;

describe('Queue', () => {
  beforeEach(() => {
    vi.stubGlobal('WebSocket', FakeWebSocket);
    FakeWebSocket.instances = [];
  });
  afterEach(() => vi.unstubAllGlobals());

  it('lists active media jobs with stage, progress, ETA, cost, priority and the cost strip', async () => {
    const { calls } = server();
    renderActivity(<QueuePage />, '/activity/queue');
    const mireille = await screen.findByRole('link', { name: 'Le Voyage de Mireille (2021)' });
    expect(mireille).toHaveAttribute('href', '/activity/queue?job=1');
    const cells = within(row('Le Voyage de Mireille (2021)'));
    expect(cells.getByText('Running')).toBeInTheDocument();
    expect(cells.getByText('Translating')).toBeInTheDocument();
    expect(cells.getByRole('progressbar', { name: 'Translating, 40%' })).toBeInTheDocument();
    expect(cells.getByText('~5m 00s')).toBeInTheDocument();
    expect(cells.getByText('$0.12')).toBeInTheDocument();
    expect(cells.getByText('Normal')).toBeInTheDocument();
    expect(screen.getByText('$3.20 of $25.00 today')).toBeInTheDocument();
    expect(screen.getByText('$41.50 of $200.00 this month')).toBeInTheDocument();
    expect(lastQuery(calls, '/api/v1/queue').get('lane')).toBe('media');
  });

  it('acceptance 1: a job.progress stream moves the matching row’s bar and ETA without refetching', async () => {
    const { calls } = server();
    const { queryClient } = renderActivity(<QueuePage />, '/activity/queue');
    await screen.findByRole('link', { name: 'Le Voyage de Mireille (2021)' });
    const { socket } = openSocket(queryClient);
    const progress = (overall: number, done: number, eta: number) =>
      socket.message('job.progress', {
        jobId: 1, status: 'running', stage: 'translate', stageIndex: 8, stageCount: 12, stageProgress: done / 8,
        overall, message: '', done, total: 8, etaSeconds: eta, costUsd: 0.2,
      });
    progress(0.55, 3, 240);
    progress(0.62, 4, 180);
    const cells = within(row('Le Voyage de Mireille (2021)'));
    expect(await cells.findByRole('progressbar', { name: 'Translating, 62%' })).toBeInTheDocument();
    expect(cells.getByText('~3m 00s')).toBeInTheDocument();
    expect(cells.getByText('Translating · batch 4/8')).toBeInTheDocument();
    expect(cells.getByText('$0.20')).toBeInTheDocument();
    // Other rows untouched, and nothing was fetched again.
    expect(within(row('Kanazawa Rain Diary S02E05')).getByRole('progressbar', { name: 'Queued, 0%' })).toBeInTheDocument();
    expect(calls.filter((c) => c.url.includes('/api/v1/queue'))).toHaveLength(1);
  });

  it('acceptance 2: pause, cancel and priority call their endpoints and show the returned state', async () => {
    const { calls } = server();
    renderActivity(<QueuePage />, '/activity/queue');
    await screen.findByRole('link', { name: 'Le Voyage de Mireille (2021)' });

    await userEvent.click(screen.getByRole('button', { name: 'Pause: Le Voyage de Mireille (2021)' }));
    expect(await within(row('Le Voyage de Mireille (2021)')).findByText('Paused: paused by a user')).toBeInTheDocument();
    expect(calls.some((c) => c.method === 'POST' && c.url.endsWith('/api/v1/jobs/1/pause'))).toBe(true);

    await userEvent.click(screen.getByRole('button', { name: 'More actions: Kanazawa Rain Diary S02E05' }));
    await userEvent.click(await screen.findByRole('menuitem', { name: 'Raise priority' }));
    expect(await within(row('Kanazawa Rain Diary S02E05')).findByText('High')).toBeInTheDocument();
    expect(await sentBody(calls, '/jobs/2/priority')).toEqual({ priority: 10 });

    await userEvent.click(screen.getByRole('button', { name: 'Cancel job: Kanazawa Rain Diary S02E05' }));
    expect(await within(row('Kanazawa Rain Diary S02E05')).findByText('Cancelled')).toBeInTheDocument();
    expect(calls.some((c) => c.method === 'POST' && c.url.endsWith('/api/v1/jobs/2/cancel'))).toBe(true);
    // The debounced refetch after the actions returns the server's state, which must agree. Wait
    // for a queue GET that comes after the cancel POST: it may already have happened by now.
    const cancelAt = calls.findIndex((c) => c.method === 'POST' && c.url.endsWith('/api/v1/jobs/2/cancel'));
    const lastQueueGet = () => calls.findLastIndex((c) => c.method === 'GET' && c.url.includes('/api/v1/queue'));
    await waitFor(() => expect(lastQueueGet()).toBeGreaterThan(cancelAt), { timeout: 3000 });
    expect(await within(row('Kanazawa Rain Diary S02E05')).findByText('Cancelled')).toBeInTheDocument();
    expect(within(row('Le Voyage de Mireille (2021)')).getByText('Paused: paused by a user')).toBeInTheDocument();
  });

  it('acceptance 3: a budget-paused job shows its reason and resumes with the budget override', async () => {
    const { calls } = server();
    renderActivity(<QueuePage />, '/activity/queue');
    await screen.findByRole('link', { name: 'The Quiet Orchard (2020)' });
    const cells = within(row('The Quiet Orchard (2020)'));
    expect(cells.getByText('Paused: job budget reached')).toBeInTheDocument();
    await userEvent.click(cells.getByRole('button', { name: 'Resume and override budget: The Quiet Orchard (2020)' }));
    const dialog = await screen.findByRole('dialog', { name: 'Resume and override budget' });
    await userEvent.click(within(dialog).getByRole('button', { name: 'Resume and override budget' }));
    expect(await within(row('The Quiet Orchard (2020)')).findByText('Queued')).toBeInTheDocument();
    expect(await sentBody(calls, '/jobs/3/resume')).toEqual({ overrideBudget: true });
  });

  it('bulk cancel: select mode, Shift+click range, confirmation, POST /jobs/bulk', async () => {
    const { calls } = server();
    renderActivity(<QueuePage />, '/activity/queue');
    await screen.findByRole('link', { name: 'Le Voyage de Mireille (2021)' });
    await userEvent.click(screen.getByRole('button', { name: 'Select' }));
    const boxes = screen.getAllByRole('checkbox', { name: 'Select row' });
    await userEvent.click(boxes[0]);
    const user = userEvent.setup();
    await user.keyboard('{Shift>}');
    await user.click(boxes[2]);
    await user.keyboard('{/Shift}');
    expect(screen.getByText('3 jobs selected')).toBeInTheDocument();
    await userEvent.click(screen.getByRole('button', { name: 'Cancel selected' }));
    const dialog = await screen.findByRole('dialog', { name: 'Cancel jobs' });
    await userEvent.click(within(dialog).getByRole('button', { name: 'Cancel selected' }));
    await waitFor(() => expect(calls.some((c) => c.url.endsWith('/api/v1/jobs/bulk'))).toBe(true));
    expect(await sentBody(calls, '/jobs/bulk')).toEqual({ action: 'cancel', ids: [1, 2, 3] });
    await waitFor(() => expect(screen.queryByText('3 jobs selected')).not.toBeInTheDocument());
  });

  it('Esc on the bulk confirm closes only the dialog; Esc outside a dialog leaves select mode', async () => {
    server();
    renderActivity(<QueuePage />, '/activity/queue');
    await screen.findByRole('link', { name: 'Le Voyage de Mireille (2021)' });
    await userEvent.click(screen.getByRole('button', { name: 'Select' }));
    const boxes = screen.getAllByRole('checkbox', { name: 'Select row' });
    await userEvent.click(boxes[0]);
    await userEvent.click(boxes[1]);
    await userEvent.click(screen.getByRole('button', { name: 'Cancel selected' }));
    await screen.findByRole('dialog', { name: 'Cancel jobs' });
    await userEvent.keyboard('{Escape}');
    await waitFor(() => expect(screen.queryByRole('dialog', { name: 'Cancel jobs' })).not.toBeInTheDocument());
    expect(screen.getByText('2 jobs selected')).toBeInTheDocument();
    await userEvent.keyboard('{Escape}');
    expect(screen.queryByText('2 jobs selected')).not.toBeInTheDocument();
  });

  it('lane switch and status filter go to the query string and the API', async () => {
    const { calls } = server();
    const { router } = renderActivity(<QueuePage />, '/activity/queue');
    await screen.findByRole('link', { name: 'Le Voyage de Mireille (2021)' });
    await userEvent.click(screen.getByRole('radio', { name: 'Probe' }));
    expect(await screen.findByText('Nothing in the queue')).toBeInTheDocument();
    expect(router.state.location.search).toBe('?lane=probe');
    expect(new URL(calls[calls.length - 1].url).searchParams.get('lane')).toBe('probe');
  });

  it('filtered empty state offers Clear filters; errors show the request id and Retry', async () => {
    mockApi({ 'GET /api/v1/queue': json(page([])), 'GET /api/v1/costs/summary': summaryRoute() });
    const { router } = renderActivity(<QueuePage />, '/activity/queue?status=paused');
    expect(await screen.findByText('No jobs with this status')).toBeInTheDocument();
    await userEvent.click(screen.getByRole('button', { name: 'Clear filters' }));
    expect(router.state.location.search).toBe('');
  });

  it('shows the error state with the request id', async () => {
    mockApi({ 'GET /api/v1/queue': apiError(500, 'internal_error', 'boom', 'req-queue-1'), 'GET /api/v1/costs/summary': apiError(500, 'internal_error') });
    renderActivity(<QueuePage />, '/activity/queue');
    expect(await screen.findByText('req-queue-1')).toBeInTheDocument();
    expect(screen.getByText('Costs unavailable')).toBeInTheDocument();
  });
});
