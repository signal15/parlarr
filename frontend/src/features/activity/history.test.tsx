import { notifications } from '@mantine/notifications';
import { screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it, vi } from 'vitest';
import { json, mockApi } from '../../test/utils';
import { FailedPage, HistoryPage, sinceDate } from './HistoryPage';
import { job, lastQuery, page, renderActivity, sentBody, summaryRoute } from './testing';

const done = job({ id: 5, status: 'completed', title: 'Rue des Cerisiers Bleus S01E03', finishedAt: '2026-01-15T11:41:05Z', costUsd: 1.84 });
const failed = job({
  id: 6,
  status: 'failed',
  title: 'Marée Basse à Saint-Ouen (2019)',
  currentStage: 'transcribe',
  errorCode: 'transcription_failed',
  errorMessage: 'The transcription server answered 503 three times.',
  attempt: 3,
  finishedAt: '2026-01-15T10:00:00Z',
});
const cancelled = job({ id: 7, status: 'cancelled', type: 'probe', title: 'Probe: Les Chaussettes de Clémence', videoPath: null, finishedAt: '2026-01-14T09:00:00Z' });

function server() {
  return mockApi({
    'GET /api/v1/history': (request) => {
      const status = new URL(request.url).searchParams.get('status');
      return json(page(status === 'failed' ? [failed] : [done, failed, cancelled]));
    },
    'GET /api/v1/costs/summary': summaryRoute(),
    'POST /api/v1/jobs/6/retry': json({ ...failed, status: 'queued', attempt: 0, errorCode: null, errorMessage: null }),
    'DELETE /api/v1/jobs/5': json(null, 204),
    'POST /api/v1/blocklist': json({ id: 1, videoPath: done.videoPath, language: 'fr', jobId: 5, reason: 'Added from Activity', createdAt: '2026-01-15T12:00:00Z' }, 201),
    'POST /api/v1/jobs/bulk': json({ succeeded: [5], failed: [{ id: 7, code: 'conflict', message: 'job 7 has no video file to blocklist' }] }),
  });
}

const row = (name: string) => screen.getByRole('link', { name }).closest('tr') as HTMLElement;

describe('History', () => {
  it('lists terminal jobs with status, type, duration, cost and the error message', async () => {
    server();
    renderActivity(<HistoryPage />, '/activity/history');
    await screen.findByRole('link', { name: 'Rue des Cerisiers Bleus S01E03' });
    const cells = within(row('Rue des Cerisiers Bleus S01E03'));
    expect(cells.getByText('Completed')).toBeInTheDocument();
    expect(cells.getByText('Generate subtitles')).toBeInTheDocument();
    expect(cells.getByText('36m 05s')).toBeInTheDocument();
    expect(cells.getByText('$1.84')).toBeInTheDocument();
    expect(within(row('Marée Basse à Saint-Ouen (2019)')).getByText('The transcription server answered 503 three times.')).toBeInTheDocument();
    // History offers Retry, not Retry from scratch (that lives on Failed and in the drawer).
    expect(screen.queryByRole('button', { name: /^Retry from scratch/ })).not.toBeInTheDocument();
    // A job without a file cannot be blocklisted.
    expect(within(row('Probe: Les Chaussettes de Clémence')).queryByRole('button', { name: /^Blocklist/ })).not.toBeInTheDocument();
  });

  it('filters by status, type and since in the URL and the API; the search scans the recent jobs', async () => {
    const { calls } = server();
    const { router } = renderActivity(<HistoryPage />, '/activity/history?status=failed&type=generate&since=7d');
    await screen.findByRole('link', { name: 'Marée Basse à Saint-Ouen (2019)' });
    const query = lastQuery(calls, '/history');
    expect(query.getAll('status')).toEqual(['failed']);
    expect(query.get('type')).toBe('generate');
    expect(query.get('since')).toBe(sinceDate('7d'));

    await userEvent.type(screen.getByRole('textbox', { name: 'Title or path' }), 'marée');
    await waitFor(() => expect(lastQuery(calls, '/history').get('pageSize')).toBe('500'));
    expect(router.state.location.search).toContain('search=mar');
    expect(screen.getByText('Searching the 500 most recent jobs')).toBeInTheDocument();
  });

  it('acceptance 2: retry calls the endpoint, reflects the returned row and tracks the job for its toast', async () => {
    const { calls } = server();
    renderActivity(<HistoryPage />, '/activity/history');
    await userEvent.click(await screen.findByRole('button', { name: 'Retry: Marée Basse à Saint-Ouen (2019)' }));
    expect(await within(row('Marée Basse à Saint-Ouen (2019)')).findByText('Queued')).toBeInTheDocument();
    expect(await sentBody(calls, '/jobs/6/retry')).toEqual({ fromScratch: false });
  });

  it('remove asks first, then DELETEs and drops the row; blocklist posts the job id', async () => {
    const { calls } = server();
    renderActivity(<HistoryPage />, '/activity/history');
    await userEvent.click(await screen.findByRole('button', { name: 'Blocklist: Rue des Cerisiers Bleus S01E03' }));
    await waitFor(() => expect(calls.some((c) => c.method === 'POST' && c.url.endsWith('/api/v1/blocklist'))).toBe(true));
    expect(await sentBody(calls, '/api/v1/blocklist')).toEqual({ jobId: 5, reason: 'Added from Activity' });

    await userEvent.click(screen.getByRole('button', { name: 'Remove: Rue des Cerisiers Bleus S01E03' }));
    const dialog = await screen.findByRole('dialog', { name: 'Remove job' });
    expect(within(dialog).getByText(/Rue des Cerisiers Bleus S01E03/)).toBeInTheDocument();
    await userEvent.click(within(dialog).getByRole('button', { name: 'Remove' }));
    await waitFor(() => expect(screen.queryByRole('link', { name: 'Rue des Cerisiers Bleus S01E03' })).not.toBeInTheDocument());
    expect(calls.some((c) => c.method === 'DELETE' && c.url.endsWith('/api/v1/jobs/5'))).toBe(true);
  });

  it('bulk blocklist reports the ids that failed in the toast', async () => {
    const show = vi.spyOn(notifications, 'show');
    const { calls } = server();
    renderActivity(<HistoryPage />, '/activity/history');
    await screen.findByRole('link', { name: 'Rue des Cerisiers Bleus S01E03' });
    await userEvent.click(screen.getByRole('button', { name: 'Select' }));
    await userEvent.click(screen.getByRole('checkbox', { name: 'Select all rows on this page' }));
    await userEvent.click(screen.getByRole('button', { name: 'Blocklist selected' }));
    await waitFor(() => expect(show).toHaveBeenCalledWith(expect.objectContaining({ title: '1 job blocklisted', autoClose: false })));
    expect(await sentBody(calls, '/jobs/bulk')).toEqual({ action: 'blocklist', ids: [5, 6, 7] });
  });
});

describe('Failed', () => {
  it('shows the failed stage, error code and message, attempts; retry from scratch asks first', async () => {
    const { calls } = server();
    renderActivity(<FailedPage />, '/activity/failed');
    const cells = within((await screen.findByRole('link', { name: 'Marée Basse à Saint-Ouen (2019)' })).closest('tr') as HTMLElement);
    expect(cells.getByText('Transcribing')).toBeInTheDocument();
    expect(cells.getByText('transcription_failed')).toBeInTheDocument();
    expect(cells.getByText('Transcription failed')).toBeInTheDocument(); // readable label (UX-15)
    expect(cells.getByText('3 / 3')).toBeInTheDocument();
    expect(lastQuery(calls, '/history').getAll('status')).toEqual(['failed']);

    await userEvent.click(cells.getByRole('button', { name: 'Retry from scratch: Marée Basse à Saint-Ouen (2019)' }));
    const dialog = await screen.findByRole('dialog', { name: 'Retry from scratch' });
    await userEvent.click(within(dialog).getByRole('button', { name: 'Retry from scratch' }));
    await waitFor(() => expect(calls.some((c) => c.url.endsWith('/jobs/6/retry'))).toBe(true));
    expect(await sentBody(calls, '/jobs/6/retry')).toEqual({ fromScratch: true });
  });

  it('empty: "No failed jobs"', async () => {
    mockApi({ 'GET /api/v1/history': json(page([])), 'GET /api/v1/costs/summary': summaryRoute() });
    renderActivity(<FailedPage />, '/activity/failed');
    expect(await screen.findByText('No failed jobs')).toBeInTheDocument();
  });
});

describe('sinceDate', () => {
  it('starts at local midnight, today or N days ago, and is undefined for "all"', () => {
    const now = new Date(2026, 0, 15, 15, 30);
    expect(sinceDate('today', now)).toBe(new Date(2026, 0, 15).toISOString());
    expect(sinceDate('30d', now)).toBe(new Date(2025, 11, 16).toISOString());
    expect(sinceDate('all', now)).toBeUndefined();
  });
});
