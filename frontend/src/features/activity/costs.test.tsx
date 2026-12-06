import { fireEvent, screen, waitFor, within } from '@testing-library/react';
import { describe, expect, it } from 'vitest';
import { apiError, json, mockApi } from '../../test/utils';
import { CostsPage, dayStart } from './CostsPage';
import { renderUi } from '../../test/utils';
import { costSummary, lastQuery, ledgerEntry, page, renderActivity } from './testing';
import { CostMeter } from './ui';

function server(summary = costSummary()) {
  return mockApi({
    'GET /api/v1/costs/summary': json(summary),
    'GET /api/v1/costs/ledger': json(page([ledgerEntry(), ledgerEntry({ id: 2, jobId: null, task: 'transcription', provider: 'openai_compatible', model: 'whisper-test', inputTokens: 0, outputTokens: 0, audioMs: 1_260_000, costUsd: null })])),
  });
}

describe('Costs', () => {
  it('acceptance 4: today/month totals and caps render from /costs/summary', async () => {
    server();
    renderActivity(<CostsPage />, '/activity/costs');
    const today = (await screen.findByRole('heading', { name: 'Today' })).closest('div') as HTMLElement;
    expect(within(today).getByText('$3.20')).toBeInTheDocument();
    expect(within(today).getByText('of $25.00 daily limit · 13 %')).toBeInTheDocument();
    expect(screen.getByText('of $200.00 monthly limit · 21 %')).toBeInTheDocument();
    expect(screen.queryByTestId('cost-strip')).not.toBeInTheDocument(); // the cards already show the totals
    expect(screen.getAllByRole('progressbar', { name: '$3.20 of $25.00 today' }).length).toBeGreaterThan(0);
    expect(screen.getAllByRole('progressbar', { name: '$41.50 of $200.00 this month' }).length).toBeGreaterThan(0);
    expect(screen.getByText('$128.75')).toBeInTheDocument();
    expect(screen.getByText('Per-job limit $5.00')).toBeInTheDocument();
    const models = screen.getByRole('table', { name: 'This month by model' });
    expect(within(models).getByText('claude-test-model')).toBeInTheDocument();
    expect(within(models).getByText('Anthropic')).toBeInTheDocument();
    expect(within(models).getByText('2,400,000')).toBeInTheDocument();
  });

  it('no caps: no meters, "No limit set"; unknown prices warn with a link to the price table', async () => {
    server(costSummary({ dailyLimitUsd: null, monthlyLimitUsd: null, jobLimitUsd: null, unknownPriceCalls: 2 }));
    renderActivity(<CostsPage />, '/activity/costs');
    expect(await screen.findByText('$3.20')).toBeInTheDocument();
    expect(screen.getAllByText('No limit set')).toHaveLength(2);
    expect(screen.getByText('No per-job limit')).toBeInTheDocument();
    expect(screen.queryAllByRole('progressbar')).toHaveLength(0);
    expect(screen.getByText(/2 calls this month used a model/)).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'Edit the price table' })).toHaveAttribute('href', '/settings/translation#price-table');
  });

  it('ledger: rows with job link, audio, unknown price; the date range goes to since/until', async () => {
    const { calls } = server();
    renderActivity(<CostsPage />, '/activity/costs');
    const ledger = await screen.findByRole('table', { name: 'Ledger' });
    expect(within(ledger).getByRole('link', { name: '#1' })).toHaveAttribute('href', '/activity/costs?job=1');
    expect(within(ledger).getByText('21m 00s')).toBeInTheDocument();
    expect(within(ledger).getByText('Unknown price')).toBeInTheDocument();
    expect(within(ledger).getByText('$0.034')).toBeInTheDocument();
    expect(within(ledger).getByText(/OpenAI-compatible/)).toBeInTheDocument(); // provider id shown as its label
    fireEvent.change(screen.getByLabelText('From'), { target: { value: '2026-01-10' } });
    fireEvent.change(screen.getByLabelText('To'), { target: { value: '2026-01-12' } });
    await waitFor(() => {
      const query = lastQuery(calls, '/costs/ledger');
      expect(query.get('since')).toBe(dayStart('2026-01-10'));
      expect(query.get('until')).toBe(new Date(2026, 0, 13).toISOString());
    });
  });

  it('a failing summary is a section error; the ledger stays usable', async () => {
    mockApi({ 'GET /api/v1/costs/summary': apiError(500, 'internal_error', 'db down', 'req-cost-1'), 'GET /api/v1/costs/ledger': json(page([ledgerEntry()])) });
    renderActivity(<CostsPage />, '/activity/costs');
    expect(await screen.findByText('This section could not be loaded')).toBeInTheDocument();
    expect(await screen.findByRole('table', { name: 'Ledger' })).toBeInTheDocument();
  });

  it('meter colour: accent below 80 %, warning from 80 %, danger at the cap; a $0 cap is always reached', async () => {
    const colour = async (spent: number, limit: number) => {
      const { unmount } = renderUi(<CostMeter spent={spent} limit={limit} period="today" />);
      const bar = await screen.findByRole('progressbar');
      const style = bar.getAttribute('style') ?? '';
      unmount();
      return style;
    };
    expect(await colour(10, 25)).toContain('var(--parlarr-accent)');
    expect(await colour(20, 25)).toContain('var(--parlarr-warning)');
    expect(await colour(25, 25)).toContain('var(--parlarr-danger)');
    expect(await colour(0, 0)).toContain('var(--parlarr-danger)');
  });

  it('dayStart: local midnight, exclusive next day, invalid input ignored', () => {
    expect(dayStart('2026-01-10')).toBe(new Date(2026, 0, 10).toISOString());
    expect(dayStart('2026-01-31', true)).toBe(new Date(2026, 1, 1).toISOString());
    expect(dayStart('')).toBeUndefined();
  });
});
