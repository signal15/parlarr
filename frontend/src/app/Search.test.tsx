import { screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it, vi } from 'vitest';
import { ApiError } from '../api/client';
import type { SearchResult } from '../api/shell-types';
import { renderRoutes } from '../test/utils';
import { TopSearch, type SearchFn } from './Search';

const results: SearchResult[] = [
  { kind: 'movie', id: 1, title: 'The Quiet Lighthouse', year: 2019, posterUrl: null },
  { kind: 'series', id: 4, title: 'Les Escargots de Minuit', year: 2022, posterUrl: '/api/v1/mediacover/series/4/poster' },
];

function renderSearch(search?: SearchFn) {
  return renderRoutes([{ path: '*', element: <TopSearch search={search} /> }], { path: '/movies' });
}

describe('TopSearch', () => {
  it('"/" and Ctrl/Cmd+K focus the box; Escape clears and blurs it', async () => {
    renderSearch();
    const box = await screen.findByRole('textbox', { name: 'Search the library' });
    await userEvent.keyboard('/');
    expect(box).toHaveFocus();
    await userEvent.type(box, 'abc');
    await userEvent.keyboard('{Escape}');
    expect(box).toHaveValue('');
    expect(box).not.toHaveFocus();
    await userEvent.keyboard('{Control>}k{/Control}');
    expect(box).toHaveFocus();
  });

  it('without a search backend offers the list rows, which hand the term over', async () => {
    const { router } = renderSearch();
    const box = await screen.findByRole('textbox', { name: 'Search the library' });
    await userEvent.type(box, 'lighthouse');
    await userEvent.click(await screen.findByRole('option', { name: 'Search series for “lighthouse”' }));
    expect(router.state.location.pathname + router.state.location.search).toBe('/series?search=lighthouse');
  });

  it('groups results by kind after the debounce and opens the title', async () => {
    const search = vi.fn<SearchFn>().mockResolvedValue(results);
    const { router } = renderSearch(search);
    const box = await screen.findByRole('textbox', { name: 'Search the library' });
    await userEvent.type(box, 'l');
    await new Promise((r) => setTimeout(r, 300));
    expect(search).not.toHaveBeenCalled(); // fewer than 2 characters
    await userEvent.type(box, 'ig');
    expect(await screen.findByRole('group', { name: 'Movies' })).toBeInTheDocument();
    expect(screen.getByRole('group', { name: 'Series' })).toBeInTheDocument();
    expect(search).toHaveBeenCalledTimes(1);
    expect(search.mock.calls[0][0]).toBe('lig');
    await userEvent.click(screen.getByRole('option', { name: /Les Escargots de Minuit/ }));
    expect(router.state.location.pathname).toBe('/series/4');
  });

  it('says "No titles match" and shows a failed search as one muted line', async () => {
    const search = vi.fn<SearchFn>().mockResolvedValueOnce([]).mockRejectedValueOnce(new ApiError(500, 'teapot', 'kaputt', null, null));
    renderSearch(search);
    const box = await screen.findByRole('textbox', { name: 'Search the library' });
    await userEvent.type(box, 'zz');
    expect(await screen.findByText('No titles match')).toBeInTheDocument();
    await userEvent.type(box, 'z');
    await waitFor(() => expect(screen.getByText('Search failed — kaputt')).toBeInTheDocument());
  });
});
