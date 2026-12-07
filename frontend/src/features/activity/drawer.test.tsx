import { screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { keys } from '../../api/keys';
import { apiError, FakeWebSocket, json, mockApi } from '../../test/utils';
import type { JobDetail, StageResource } from './data';
import { detail, ledgerEntry, openSocket, page, renderActivity, sentBody, summaryRoute } from './testing';
import { HistoryPage } from './HistoryPage';

const stage = (name: string, position: number, status: string, extra: Partial<StageResource> = {}): StageResource => ({
  stage: name,
  position,
  status,
  progress: status === 'completed' ? 1 : 0,
  message: null,
  attempt: 1,
  error: null,
  startedAt: status === 'pending' ? null : '2026-01-15T11:05:00Z',
  finishedAt: status === 'completed' ? '2026-01-15T11:06:30Z' : null,
  data: null,
  ...extra,
});

const running = detail({
  id: 12,
  title: 'Le Voyage de Mireille (2021)',
  stages: [
    stage('probe', 1, 'completed'),
    stage('transcribe', 3, 'skipped'),
    stage('translate', 8, 'running', { progress: 0.375, message: 'Translating cues 120–160' }),
    stage('render', 11, 'pending'),
  ],
  batches: { translate: { total: 8, completed: 3, failed: 1 } },
  warnings: [{ code: 'low_confidence', message: '14 cues were flagged for review', stage: 'verify' }],
});

describe('job drawer', () => {
  beforeEach(() => {
    vi.stubGlobal('WebSocket', FakeWebSocket);
    FakeWebSocket.instances = [];
  });
  afterEach(() => vi.unstubAllGlobals());

  it('shows the header, stages with their own bars and batch counters, warnings, ledger and payload', async () => {
    mockApi({
      'GET /api/v1/jobs/12': json(running),
      'GET /api/v1/costs/ledger': (request) => {
        expect(new URL(request.url).searchParams.get('jobId')).toBe('12');
        return json(page([ledgerEntry({ jobId: 12 })], 150));
      },
    });
    renderActivity(<></>, '/activity/queue?job=12');
    const dialog = await screen.findByRole('dialog', { name: 'Le Voyage de Mireille (2021)' });
    const drawer = within(dialog);
    expect(drawer.getByText('Generate subtitles')).toBeInTheDocument();
    expect(drawer.getByText('1 / 3')).toBeInTheDocument();
    const facts = drawer.getByTestId('job-facts');
    expect(facts).toHaveTextContent(/^Attempt 1\/3 · Started .+ · \$0\.12 · 2,000 tokens$/);
    const translate = within(drawer.getByTestId('stage-translate'));
    expect(translate.getByRole('progressbar', { name: 'Translating, 38%' })).toBeInTheDocument();
    expect(translate.getByText('Translating cues 120–160')).toBeInTheDocument();
    expect(translate.getByText('batch 3/8, 1 failed')).toBeInTheDocument();
    expect(within(drawer.getByTestId('stage-probe')).getByText('1m 30s')).toBeInTheDocument();
    expect(within(drawer.getByTestId('stage-transcribe')).getByText('Skipped')).toBeInTheDocument();
    expect(drawer.getByText('Verifying: 14 cues were flagged for review')).toBeInTheDocument();
    const billed = await drawer.findByRole('table', { name: 'Billed calls' });
    expect(within(billed).getByText('Anthropic / claude-test-model')).toBeInTheDocument();
    expect(drawer.getByText('Showing 1 of 150 billed calls')).toBeInTheDocument();
    expect(drawer.getByText('Payload')).toBeInTheDocument();
    expect(drawer.getByRole('link', { name: 'View logs' })).toHaveAttribute('href', '/system/logs?jobId=12');
    expect(drawer.getByRole('button', { name: 'Pause' })).toBeInTheDocument();
    expect(drawer.getByRole('radio', { name: 'Normal' })).toBeChecked();
  });

  it('live: job.progress moves the stage bar and batch counter', async () => {
    mockApi({ 'GET /api/v1/jobs/12': json(running), 'GET /api/v1/costs/ledger': json(page([])) });
    const { queryClient } = renderActivity(<></>, '/activity/queue?job=12');
    await screen.findByRole('dialog', { name: 'Le Voyage de Mireille (2021)' });
    const { socket } = openSocket(queryClient);
    socket.message('job.progress', {
      jobId: 12, status: 'running', stage: 'translate', stageIndex: 8, stageCount: 12, stageProgress: 0.75,
      overall: 0.7, message: 'Translating cues 240–280', done: 6, total: 8, etaSeconds: 60, costUsd: 0.3,
    });
    const translate = within(screen.getByTestId('stage-translate'));
    expect(await translate.findByRole('progressbar', { name: 'Translating, 75%' })).toBeInTheDocument();
    expect(translate.getByText('batch 6/8, 1 failed')).toBeInTheDocument();
  });

  it('an unknown-price pause names the model and links to the price table (issue #10)', async () => {
    const paused = detail({ id: 15, status: 'paused', pauseReason: 'price_unknown', title: 'The Quiet Orchard (2020)', progressMessage: 'No price for invented-chat-8b in the price table' });
    mockApi({ 'GET /api/v1/jobs/15': json(paused), 'GET /api/v1/costs/ledger': json(page([])) });
    renderActivity(<></>, '/activity/queue?job=15');
    const drawer = within(await screen.findByRole('dialog', { name: 'The Quiet Orchard (2020)' }));
    expect(
      drawer.getByText(
        'No price for invented-chat-8b in the price table. Add its price under Settings → Translation → Costs (0 for a free server) and resume, or resume and override the budget to run it at an unknown cost.',
      ),
    ).toBeInTheDocument();
    expect(drawer.getByRole('link', { name: 'Open the price table' })).toHaveAttribute('href', '/settings/translation#price-table');
  });

  it('acceptance 3: a budget-paused job explains why and offers Resume and Resume and override budget', async () => {
    const paused = detail({ id: 13, status: 'paused', pauseReason: 'price_unknown', title: 'The Quiet Orchard (2020)' });
    const { calls } = mockApi({
      'GET /api/v1/jobs/13': json(paused),
      'GET /api/v1/costs/ledger': json(page([])),
      'POST /api/v1/jobs/13/resume': json({ ...paused, status: 'queued', pauseReason: null }),
    });
    renderActivity(<></>, '/activity/queue?job=13');
    const drawer = within(await screen.findByRole('dialog', { name: 'The Quiet Orchard (2020)' }));
    expect(drawer.getByText(/price is not in the price table/)).toBeInTheDocument();
    expect(drawer.getByRole('button', { name: 'Resume' })).toBeInTheDocument();
    await userEvent.click(drawer.getByRole('button', { name: 'Resume and override budget' }));
    const confirm = await screen.findByRole('dialog', { name: 'Resume and override budget' });
    await userEvent.click(within(confirm).getByRole('button', { name: 'Resume and override budget' }));
    expect(await drawer.findByText('Queued')).toBeInTheDocument();
    expect(await sentBody(calls, '/jobs/13/resume')).toEqual({ overrideBudget: true });
  });

  it('acceptance 2: priority from the drawer calls PUT /jobs/{id}/priority with 10 / 0 / -10', async () => {
    const queued = detail({ id: 14, status: 'queued' });
    const { calls } = mockApi({
      'GET /api/v1/jobs/14': json(queued),
      'GET /api/v1/costs/ledger': json(page([])),
      'PUT /api/v1/jobs/14/priority': json({ ...queued, priority: -10 }),
    });
    renderActivity(<></>, '/activity/queue?job=14');
    const drawer = within(await screen.findByRole('dialog'));
    await userEvent.click(await drawer.findByRole('radio', { name: 'Low' }));
    await waitFor(() => expect(drawer.getByRole('radio', { name: 'Low' })).toBeChecked());
    expect(await sentBody(calls, '/jobs/14/priority')).toEqual({ priority: -10 });
  });

  it('failed job: error, failed stage error block, result links; remove closes the drawer', async () => {
    const failed = detail({
      id: 15,
      status: 'failed',
      errorCode: 'translation_failed',
      errorMessage: 'The provider rejected the request.',
      finishedAt: '2026-01-15T11:20:00Z',
      stages: [stage('translate', 8, 'failed', { error: 'HTTP 400 from the provider' })],
      result: { sourceKind: 'embedded', cueSetId: 7, cueCount: 1412, flaggedCount: 23, outputs: ['/media/movies/Invented Film 15/Invented Film 15.fr.learn.ass'] },
    });
    mockApi({
      'GET /api/v1/jobs/15': json(failed),
      'GET /api/v1/history': json(page([failed])),
      'GET /api/v1/costs/summary': summaryRoute(),
      'GET /api/v1/costs/ledger': json(page([])),
      'DELETE /api/v1/jobs/15': json(null, 204),
    });
    const { router } = renderActivity(<HistoryPage />, '/activity/history?job=15');
    const drawer = within(await screen.findByRole('dialog', { name: 'Invented Film 15 (2024)' }));
    expect(drawer.getByText('translation_failed')).toBeInTheDocument();
    expect(drawer.getByText('HTTP 400 from the provider')).toBeInTheDocument();
    expect(drawer.getByText('Embedded subtitles')).toBeInTheDocument();
    expect(drawer.getByText('1,412')).toBeInTheDocument();
    expect(drawer.getByRole('link', { name: 'Review cues' })).toHaveAttribute('href', '/cuesets/7/review');
    expect(drawer.getByRole('link', { name: 'Open title' })).toHaveAttribute('href', '/movies/4');
    await userEvent.click(drawer.getByRole('button', { name: 'Remove' }));
    await userEvent.click(within(await screen.findByRole('dialog', { name: 'Remove job' })).getByRole('button', { name: 'Remove' }));
    await waitFor(() => expect(router.state.location.search).toBe(''));
  });

  it('issue #14: a stage shows its error only while it is failed, not after it runs again', async () => {
    const retried = detail({
      id: 16,
      stages: [
        stage('translate', 8, 'failed', { error: 'HTTP 400 from the provider' }),
        stage('verify', 9, 'completed', { attempt: 2, error: 'cue 12 failed verification' }),
      ],
    });
    mockApi({ 'GET /api/v1/jobs/16': json(retried), 'GET /api/v1/costs/ledger': json(page([])) });
    const { queryClient } = renderActivity(<></>, '/activity/queue?job=16');
    const drawer = within(await screen.findByRole('dialog', { name: 'Invented Film 16 (2024)' }));
    const verify = within(drawer.getByTestId('stage-verify'));
    expect(verify.getByText(/attempt 2/)).toBeInTheDocument();
    expect(verify.queryByText('cue 12 failed verification')).not.toBeInTheDocument();
    const translate = within(drawer.getByTestId('stage-translate'));
    expect(translate.getByText('HTTP 400 from the provider')).toBeInTheDocument();

    const { socket } = openSocket(queryClient);
    socket.message('job.progress', {
      jobId: 16, status: 'running', stage: 'translate', stageIndex: 8, stageCount: 12, stageProgress: 0.1,
      overall: 0.6, message: 'Translating cues 1–40', done: 0, total: 8, etaSeconds: 60, costUsd: 0.1,
    });
    expect(await translate.findByText('Translating cues 1–40')).toBeInTheDocument();
    expect(translate.queryByText('HTTP 400 from the provider')).not.toBeInTheDocument();
    const cached = queryClient.getQueryData<JobDetail>(keys.job(16))?.stages.find((s) => s.stage === 'translate');
    expect(cached).toMatchObject({ status: 'running', error: null });
  });

  it('a missing job shows the error in the drawer and keeps the "Job <id>" title', async () => {
    mockApi({ 'GET /api/v1/jobs/99': apiError(404, 'not_found', 'job 99 not found', 'req-job-99') });
    renderActivity(<></>, '/activity/queue?job=99');
    const drawer = within(await screen.findByRole('dialog', { name: 'Job 99' }));
    expect(await drawer.findByText('req-job-99')).toBeInTheDocument();
  });
});
