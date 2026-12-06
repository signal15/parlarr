import { screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it } from 'vitest';
import { json, mockApi, renderRoutes } from '../../test/utils';
import { AddPage } from './AddPage';
import { bodies, commonRoutes } from './testing';

function render(path = '/recommendations/add') {
  return renderRoutes([{ path: '/recommendations/add', element: <AddPage /> }], { path });
}

const FOLDER = {
  path: '/media/films',
  parent: '/media',
  entries: [
    { name: 'Extras', path: '/media/films/Extras', type: 'directory', size: null },
    { name: 'Invented Film (2021).mkv', path: '/media/films/Invented Film (2021).mkv', type: 'video', size: 2048 },
  ],
};

describe('Add manually', () => {
  it('searches the library and links each result to its title page', async () => {
    const { calls } = mockApi({
      ...commonRoutes(),
      'GET /api/v1/library/search': json([
        { kind: 'movie', id: 3, title: 'Invented Film', year: 2021, posterUrl: null },
        { kind: 'series', id: 8, title: 'Invented Show', year: null, posterUrl: null },
      ]),
    });
    render();
    expect(screen.getByText(/Type at least two characters/)).toBeInTheDocument();
    await userEvent.type(screen.getByRole('searchbox', { name: 'Search the library' }), 'inv');
    expect(await screen.findByRole('link', { name: /Invented Film/ })).toHaveAttribute('href', '/movies/3');
    expect(screen.getByRole('link', { name: /Invented Show/ })).toHaveAttribute('href', '/series/8');
    expect(new URL(calls.find((c) => c.url.includes('/library/search'))?.url ?? '').searchParams.get('term')).toBe('inv');
  });

  it('no results suggests checking the spelling, not typing more', async () => {
    mockApi({ ...commonRoutes(), 'GET /api/v1/library/search': json([]) });
    render();
    await userEvent.type(screen.getByRole('searchbox', { name: 'Search the library' }), 'zzz');
    expect(await screen.findByText('No titles match "zzz".')).toBeInTheDocument();
    expect(screen.getByText(/Check the spelling/)).toBeInTheDocument();
    expect(screen.queryByText(/Type at least two characters/)).not.toBeInTheDocument();
  });

  it('browses folders, selects video files and generates them', async () => {
    const { calls } = mockApi({
      ...commonRoutes(),
      'GET /api/v1/filesystem': (request) =>
        json(new URL(request.url).searchParams.get('path') ? FOLDER : { path: null, parent: null, entries: [{ name: 'films', path: '/media/films', type: 'directory', size: null }] }),
      'POST /api/v1/generate': json({ jobs: [], skipped: [{ videoPath: '/media/films/Invented Film (2021).mkv', reason: 'the file does not exist' }] }),
      'POST /api/v1/estimate': json({
        items: [{ videoPath: '/media/films/Invented Film (2021).mkv', title: 'Invented Film (2021)', estimate: { cueCount: 1400, costUsd: 0.42, lowUsd: 0.29, highUsd: 0.63, durationSeconds: 900, sourceKind: 'embedded' } }],
        totalCostUsd: 0.42,
        totalSeconds: 900,
      }),
    });
    render('/recommendations/add?tab=path');
    await userEvent.click(await screen.findByRole('button', { name: 'films' }));
    await userEvent.click(await screen.findByRole('checkbox', { name: 'Select Invented Film (2021).mkv' }));
    expect(screen.getByText('1 file selected')).toBeInTheDocument();
    expect(await screen.findByText('Estimated cost $0.42 · 15m 00s')).toBeInTheDocument();
    expect(await bodies(calls, 'POST', '/estimate')).toEqual([{ videoPaths: ['/media/films/Invented Film (2021).mkv'], language: null }]);
    await userEvent.click(screen.getByRole('button', { name: 'Generate' }));
    await waitFor(async () =>
      expect(await bodies(calls, 'POST', '/generate')).toEqual([
        { videoPaths: ['/media/films/Invented Film (2021).mkv'], regenerate: false, language: null, layout: null },
      ]),
    );
    expect(await screen.findByText('Skipped files')).toBeInTheDocument();
    expect(screen.getByText(/the file does not exist/)).toBeInTheDocument();
    await userEvent.click(screen.getByRole('button', { name: 'Up' }));
    expect(new URL(calls.filter((c) => c.url.includes('/filesystem')).at(-1)?.url ?? '').searchParams.get('path')).toBe('/media');
  });
});
