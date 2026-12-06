import { screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it } from 'vitest';
import { json, mockApi, renderRoutes } from '../../test/utils';
import { RecommendationsPage } from './RecommendationsPage';
import { bodies, commonRoutes, page, recommendation, SHOW } from './testing';

const FILM = recommendation();

function render(path = '/recommendations') {
  return renderRoutes([{ path: '/recommendations', element: <RecommendationsPage /> }], { path });
}

describe('Recommendations list', () => {
  it('shows ranked rows with title, language, score, estimate and badges', async () => {
    mockApi({ ...commonRoutes(), 'GET /api/v1/recommendations': json(page([FILM, SHOW])) });
    render();
    const film = await screen.findByRole('link', { name: 'Invented Film (2021)' });
    expect(film).toHaveAttribute('href', '/movies/7');
    expect(screen.getByRole('link', { name: 'Invented Show' })).toHaveAttribute('href', '/series/9');
    expect(screen.getByRole('button', { name: 'Score 94 of 100, show why' })).toBeInTheDocument();
    expect(screen.getByText('$0.28 to $0.60')).toBeInTheDocument();
    expect(screen.getByText('~10m 00s · Embedded subtitles')).toBeInTheDocument();
    expect(screen.getByText('Unknown price')).toBeInTheDocument();
    expect(screen.getAllByText('Full text track')).toHaveLength(2);
    expect(screen.getAllByText('French').length).toBeGreaterThan(0);
  });

  it('explains every factor of a score', async () => {
    mockApi({ ...commonRoutes(), 'GET /api/v1/recommendations': json(page([FILM])) });
    render();
    await userEvent.click(await screen.findByRole('button', { name: 'Score 94 of 100, show why' }));
    const dialog = await screen.findByRole('dialog');
    expect(within(dialog).getByText('Why 94 of 100')).toBeInTheDocument();
    for (const [name, points] of [
      ['Language', '30 of 30'],
      ['Source quality', '30 of 30'],
      ['Cost', '14.4 of 15'],
      ['Popularity', '9.6 of 15'],
      ['Audio language', '10 of 10'],
    ]) {
      expect(within(dialog).getByText(name)).toBeInTheDocument();
      expect(within(dialog).getAllByText(points).length).toBeGreaterThan(0);
    }
    expect(within(dialog).getByText('Rated 6.4/10 from 9,000 votes.')).toBeInTheDocument();
  });

  it('one-click Generate posts the recommendation and the row shows Queued', async () => {
    const { calls } = mockApi({
      ...commonRoutes(),
      'GET /api/v1/recommendations': json(page([FILM])),
      'POST /api/v1/library/generate': json({ jobs: [{ id: 31, created: true, status: 'queued' }], skipped: [] }),
      'GET /api/v1/queue': json(page([])),
    });
    render();
    await userEvent.click(await screen.findByRole('button', { name: 'Generate Invented Film (2021)' }));
    expect(await screen.findByText('Queued')).toBeInTheDocument();
    expect(await bodies(calls, 'POST', '/library/generate')).toEqual([{ movieIds: [7], language: 'fr', priority: 0 }]);
    expect(screen.queryByRole('button', { name: 'Generate Invented Film (2021)' })).not.toBeInTheDocument();
  });

  it('shows the job state instead of the button for queued titles', async () => {
    mockApi({ ...commonRoutes(), 'GET /api/v1/recommendations': json(page([recommendation({ flags: { ...FILM.flags, generation: 'running' } })])) });
    render();
    expect(await screen.findByText('Generating')).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /^Generate / })).not.toBeInTheDocument();
  });

  it('bulk Generate shows the estimate and posts one request per language', async () => {
    const { calls } = mockApi({
      ...commonRoutes(),
      'GET /api/v1/recommendations': json(page([FILM, SHOW])),
      'POST /api/v1/estimate': json({
        items: [{ videoPath: '/media/a.mkv', title: 'Invented Film (2021)', estimate: FILM.estimate }],
        totalCostUsd: 0.4,
        totalSeconds: 600,
      }),
      'POST /api/v1/library/generate': json({ jobs: [{ id: 40, created: true, status: 'queued' }], skipped: [] }),
    });
    render();
    await userEvent.click(await screen.findByRole('button', { name: 'Select' }));
    await userEvent.click(screen.getByRole('checkbox', { name: 'Select all rows on this page' }));
    expect(screen.getByText('2 titles selected')).toBeInTheDocument();
    await userEvent.click(screen.getByRole('button', { name: 'Generate selected' }));
    const dialog = await screen.findByRole('dialog', { name: 'Generate 2 titles' });
    expect(await within(dialog).findByText('$0.40')).toBeInTheDocument();
    expect(within(dialog).getByText('Budget left')).toBeInTheDocument();
    expect(await bodies(calls, 'POST', '/estimate')).toEqual([{ movieIds: [7], seriesIds: [9], onlyMissing: true }]);
    await userEvent.click(within(dialog).getByText('High'));
    await userEvent.click(within(dialog).getByRole('button', { name: 'Generate' }));
    await waitFor(() => expect(screen.queryByRole('dialog', { name: 'Generate 2 titles' })).not.toBeInTheDocument());
    expect(await bodies(calls, 'POST', '/library/generate')).toEqual([
      { movieIds: [7], seriesIds: [], language: 'fr', priority: 10 },
      { movieIds: [], seriesIds: [9], language: 'ja', priority: 10 },
    ]);
  });

  it('sends the filters to the API', async () => {
    const { calls } = mockApi({ ...commonRoutes(), 'GET /api/v1/recommendations': json(page([SHOW])) });
    render('/recommendations?kind=series&minScore=50&language=ja');
    await screen.findByRole('link', { name: 'Invented Show' });
    const query = new URL(calls.filter((c) => c.url.includes('/recommendations')).at(-1)?.url ?? '').searchParams;
    expect([query.get('kind'), query.get('minScore'), query.get('language')]).toEqual(['series', '50', 'ja']);
    expect(screen.getByText('Score 50 or more')).toBeInTheDocument();
  });

  it('without learning languages, the empty state leads to Settings', async () => {
    mockApi({ ...commonRoutes([]), 'GET /api/v1/recommendations': json(page([])) });
    render();
    expect(await screen.findByRole('link', { name: 'Add a learning language' })).toHaveAttribute('href', '/settings/languages');
  });

  it('with learning languages but nothing to recommend, it offers a refresh', async () => {
    const { calls } = mockApi({
      ...commonRoutes(),
      'GET /api/v1/recommendations': json(page([])),
      'POST /api/v1/system/tasks/recommendations_refresh/run': json({ id: 3, created: true, status: 'queued' }),
    });
    render();
    expect(await screen.findByText('No recommendations right now')).toBeInTheDocument();
    expect(screen.getByText('Not refreshed yet')).toBeInTheDocument();
    await userEvent.click(screen.getByRole('button', { name: 'Refresh now' }));
    await waitFor(() => expect(calls.some((c) => c.method === 'POST' && c.url.endsWith('/recommendations_refresh/run'))).toBe(true));
  });

  it('filters that match nothing offer to clear them', async () => {
    mockApi({ ...commonRoutes(), 'GET /api/v1/recommendations': json(page([])) });
    const { router } = render('/recommendations?kind=movie');
    await userEvent.click(await screen.findByRole('button', { name: 'Clear filters' }));
    await waitFor(() => expect(router.state.location.search).toBe(''));
  });
});
