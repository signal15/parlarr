import { screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { notifications } from '@mantine/notifications';
import { describe, expect, it, vi } from 'vitest';
import { apiError, json, mockApi } from '../../test/utils';
import { BlocklistPage } from './BlocklistPage';
import type { BlocklistResource } from './data';
import { page, renderActivity, sentBody, summaryRoute } from './testing';
import { middleTruncate } from './ui';

const entries: BlocklistResource[] = [
  {
    id: 1,
    videoPath: '/media/series/Kanazawa Rain Diary/Season 02/Kanazawa Rain Diary - S02E05 - The Umbrella Shop.mkv',
    language: 'ja',
    jobId: 41,
    reason: 'Added from Activity',
    createdAt: '2026-01-14T09:00:00Z',
  },
  { id: 2, videoPath: '/media/movies/The Quiet Orchard (2020)/The Quiet Orchard.mkv', language: null, jobId: null, reason: 'Added manually', createdAt: '2026-01-10T09:00:00Z' },
];

function server(addReply: Response = json({ ...entries[1], id: 3 }, 201)) {
  return mockApi({
    'GET /api/v1/blocklist': json(page(entries)),
    'GET /api/v1/costs/summary': summaryRoute(),
    'GET /api/v1/languages': json([{ code: 'fr', name: 'French', nativeName: 'français', iso639_2b: 'fre', iso639_3: 'fra', script: 'Latin', rtl: false, needsTransliteration: false }]),
    'DELETE /api/v1/blocklist/1': json(null, 204),
    'DELETE /api/v1/blocklist/2': json(null, 204),
    'POST /api/v1/blocklist': addReply,
  });
}

describe('Blocklist', () => {
  it('lists entries: middle-truncated path, language or "All languages", reason, job link', async () => {
    server();
    renderActivity(<BlocklistPage />, '/activity/blocklist');
    const path = await screen.findByTitle(entries[0].videoPath);
    expect(path).toHaveTextContent(middleTruncate(entries[0].videoPath));
    expect(screen.getAllByRole('button', { name: 'Copy' })).toHaveLength(2);
    expect(path.textContent).toContain('…');
    expect(screen.getByText('All languages')).toBeInTheDocument();
    expect(screen.getByRole('link', { name: '#41' })).toHaveAttribute('href', '/activity/blocklist?job=41');
  });

  it('removes one entry without asking; bulk removal asks first', async () => {
    const { calls } = server();
    renderActivity(<BlocklistPage />, '/activity/blocklist');
    await userEvent.click(await screen.findByRole('button', { name: `Remove ${entries[1].videoPath} from the blocklist` }));
    await waitFor(() => expect(calls.some((c) => c.method === 'DELETE' && c.url.endsWith('/blocklist/2'))).toBe(true));

    await userEvent.click(screen.getByRole('button', { name: 'Select' }));
    await userEvent.click(screen.getByRole('checkbox', { name: 'Select all rows on this page' }));
    await userEvent.click(screen.getByRole('button', { name: 'Remove from blocklist' }));
    const dialog = await screen.findByRole('dialog', { name: 'Remove from blocklist' });
    expect(within(dialog).getByText(/Remove 2 entries/)).toBeInTheDocument();
    await userEvent.click(within(dialog).getByRole('button', { name: 'Remove from blocklist' }));
    await waitFor(() => expect(calls.filter((c) => c.method === 'DELETE')).toHaveLength(3));
  });

  it('bulk removal with one failing DELETE: reports it, closes the confirm and keeps only the failed entry selected', async () => {
    const show = vi.spyOn(notifications, 'show');
    const { calls } = mockApi({
      'GET /api/v1/blocklist': json(page(entries)),
      'GET /api/v1/costs/summary': summaryRoute(),
      'DELETE /api/v1/blocklist/1': json(null, 204),
      'DELETE /api/v1/blocklist/2': apiError(500, 'internal_error', 'db down', 'req-bl-2'),
    });
    renderActivity(<BlocklistPage />, '/activity/blocklist');
    await screen.findByTitle(entries[0].videoPath);
    await userEvent.click(screen.getByRole('button', { name: 'Select' }));
    await userEvent.click(screen.getByRole('checkbox', { name: 'Select all rows on this page' }));
    await userEvent.click(screen.getByRole('button', { name: 'Remove from blocklist' }));
    const dialog = await screen.findByRole('dialog', { name: 'Remove from blocklist' });
    await userEvent.click(within(dialog).getByRole('button', { name: 'Remove from blocklist' }));
    await waitFor(() => expect(screen.queryByRole('dialog', { name: 'Remove from blocklist' })).not.toBeInTheDocument());
    expect(calls.filter((c) => c.method === 'DELETE')).toHaveLength(2);
    expect(show).toHaveBeenCalledWith(expect.objectContaining({ title: 'Removed 1 entry from the blocklist', color: 'yellow', autoClose: false }));
    const boxes = screen.getAllByRole('checkbox', { name: 'Select row' });
    expect(boxes[0]).not.toBeChecked();
    expect(boxes[1]).toBeChecked(); // still in select mode with only the failed entry
    // Removing one row by its own button does not leave select mode.
    await userEvent.click(screen.getByRole('button', { name: `Remove ${entries[0].videoPath} from the blocklist` }));
    await waitFor(() => expect(calls.filter((c) => c.method === 'DELETE')).toHaveLength(3));
    expect(screen.getAllByRole('checkbox', { name: 'Select row' })[1]).toBeChecked();
    show.mockRestore();
  });

  it('adds a path with language and reason; a duplicate shows its message on the path field', async () => {
    const { calls } = server(apiError(409, 'conflict', 'this file and language are already on the blocklist'));
    renderActivity(<BlocklistPage />, '/activity/blocklist');
    await screen.findByTitle(entries[0].videoPath);
    await userEvent.click(screen.getByRole('button', { name: 'Add' }));
    const dialog = await screen.findByRole('dialog', { name: 'Add to blocklist' });
    // Paste rather than type: per-key typing of long paths is slow enough to time out under coverage.
    await userEvent.click(within(dialog).getByRole('textbox', { name: /Video path/ }));
    await userEvent.paste('/media/movies/Invented/Invented.mkv');
    await userEvent.click(within(dialog).getByRole('textbox', { name: 'Reason' }));
    await userEvent.paste('Already have subtitles');
    await userEvent.click(within(dialog).getByRole('button', { name: 'Add to blocklist' }));
    expect(await within(dialog).findByText('This file and language are already on the blocklist.')).toBeInTheDocument();
    const body = await sentBody(calls, '/blocklist', 'POST');
    expect(body).toEqual({ videoPath: '/media/movies/Invented/Invented.mkv', language: null, reason: 'Already have subtitles' });
  });

  it('empty: explains the blocklist and offers Add', async () => {
    mockApi({ 'GET /api/v1/blocklist': json(page([])), 'GET /api/v1/costs/summary': summaryRoute() });
    renderActivity(<BlocklistPage />, '/activity/blocklist');
    expect(await screen.findByText('The blocklist is empty')).toBeInTheDocument();
    expect(screen.getAllByRole('button', { name: 'Add' })).toHaveLength(2);
  });
});
