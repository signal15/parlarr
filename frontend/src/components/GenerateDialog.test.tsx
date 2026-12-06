import { notifications } from '@mantine/notifications';
import { screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { LANGUAGES } from '../features/library/testing';
import { apiError, json, mockApi, renderUi } from '../test/utils';
import { GenerateDialog } from './GenerateDialog';

const SUMMARY = { todayUsd: 24, monthUsd: 30, totalUsd: 90, dailyLimitUsd: 25, monthlyLimitUsd: 200, jobLimitUsd: 1, byModel: [], unknownPriceCalls: 0 };
const ESTIMATE = {
  items: [{ videoPath: '/media/movies/A/A.mkv', title: 'A', estimate: { cueCount: 1400, costUsd: 1.84, lowUsd: 1.5, highUsd: 2.3, durationSeconds: 1260 } }],
  totalCostUsd: 1.84,
  totalSeconds: 1260,
};

function server(overrides: Parameters<typeof mockApi>[0] = {}) {
  return mockApi({
    'GET /api/v1/languages': json(LANGUAGES),
    'GET /api/v1/settings/languages': json({ learningLanguages: [{ code: 'fr' }, { code: 'es' }] }),
    'GET /api/v1/system/status': json({ transcriptionLeavesLocalNetwork: true }),
    'GET /api/v1/settings/transcription': json({ remote: { baseUrl: 'https://api.example.org/v1' } }),
    'GET /api/v1/costs/summary': json(SUMMARY),
    'POST /api/v1/estimate': json(ESTIMATE),
    'POST /api/v1/library/generate': json({ jobs: [{ id: 3, created: true, status: 'queued' }], skipped: [{ videoPath: '/media/movies/B/B.mkv', reason: 'blocklisted' }] }),
    ...overrides,
  });
}

describe('GenerateDialog', () => {
  let toast: ReturnType<typeof vi.spyOn>;
  beforeEach(() => {
    toast = vi.spyOn(notifications, 'show').mockImplementation(() => '');
  });
  afterEach(() => vi.restoreAllMocks());

  it('lesson 10: shows the estimate, warns above the job budget and shows the privacy notice', async () => {
    const { calls } = server();
    renderUi(<GenerateDialog opened onClose={() => undefined} subject="A" targets={{ movieIds: [1] }} language="fr" />);
    const dialog = await screen.findByRole('dialog', { name: 'Generate: A' });
    expect(await within(dialog).findByText('Estimated cost $1.84 ($1.50–$2.30), about 21m 00s.')).toBeInTheDocument();
    expect(within(dialog).getByText('Above the per-job budget of $1.00: the job will pause for your approval.')).toBeInTheDocument();
    expect(await within(dialog).findByText('Audio will be sent to api.example.org outside your local network.')).toBeInTheDocument();
    const estimate = calls.find((c) => new URL(c.url).pathname === '/api/v1/estimate');
    expect(await estimate?.clone().json()).toEqual({ videoPaths: [], movieIds: [1], seriesIds: [], episodeIds: [], language: null });
    expect(within(dialog).queryByRole('switch')).not.toBeInTheDocument(); // nothing to replace
  });

  it('language and layout choices reach the request; the result toast lists skipped files', async () => {
    const { calls } = server({ 'POST /api/v1/estimate': apiError(404, 'not_found') });
    const onClose = vi.fn();
    renderUi(<GenerateDialog opened onClose={onClose} subject="2 movies" targets={{ movieIds: [1, 2] }} hasOutputs />);
    const dialog = await screen.findByRole('dialog', { name: 'Generate: 2 movies' });
    expect(await within(dialog).findByText('Estimate unavailable.')).toBeInTheDocument();
    await userEvent.click(within(dialog).getByRole('combobox', { name: 'Language' }));
    await userEvent.click(await screen.findByRole('option', { name: 'Spanish (es)' }));
    await userEvent.click(within(dialog).getByRole('combobox', { name: 'Layout' }));
    await userEvent.click(await screen.findByRole('option', { name: 'Inline and columns' }));
    await userEvent.click(within(dialog).getByRole('radio', { name: 'Low' }));
    await userEvent.click(within(dialog).getByRole('switch', { name: /Replace existing outputs/ }));
    await userEvent.click(within(dialog).getByRole('button', { name: 'Generate' }));
    await waitFor(() => expect(onClose).toHaveBeenCalled());
    const sent = calls.find((c) => new URL(c.url).pathname === '/api/v1/library/generate');
    expect(await sent?.clone().json()).toEqual({ movieIds: [1, 2], language: 'es', layout: 'both', regenerate: true, priority: -10, onlyMissing: true });
    const shown = toast.mock.calls.at(-1)?.[0] as { title: string; message: React.ReactElement };
    expect(shown.title).toBe('1 job queued');
    renderUi(shown.message);
    expect(screen.getByText('1 file skipped')).toBeInTheDocument();
    expect(screen.getByText('B.mkv: blocklisted')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Open the job' })).toBeInTheDocument();
  });

  it('a failed request keeps the dialog open and shows the error', async () => {
    server({ 'POST /api/v1/library/generate': apiError(422, 'validation_error', 'unknown language') });
    const onClose = vi.fn();
    renderUi(<GenerateDialog opened onClose={onClose} subject="A" targets={{ seriesIds: [4] }} mode="regenerate" />);
    const dialog = await screen.findByRole('dialog', { name: 'Regenerate: A' });
    await userEvent.click(within(dialog).getByRole('button', { name: 'Regenerate' }));
    await waitFor(() => expect(toast).toHaveBeenCalledWith(expect.objectContaining({ color: 'red' })));
    expect(onClose).not.toHaveBeenCalled();
  });
});
