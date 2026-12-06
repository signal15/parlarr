import { notifications } from '@mantine/notifications';
import { screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { connectSocket } from '../../api/ws';
import { apiError, FakeWebSocket, json, mockApi, renderRoutes, testQueryClient } from '../../test/utils';
import { LANGUAGES } from '../library/testing';
import type { MediaFileDetail } from './data';
import { handlers } from './events';
import { EpisodeFilePage, MoviePage, SeriesPage } from './pages';
import { fileDetail, movieDetail, seriesDetail } from './testing';

type Routes = Parameters<typeof mockApi>[0];

function server(extra: Routes = {}, detail: MediaFileDetail = fileDetail()) {
  return mockApi({
    'GET /api/v1/movies/1': json(movieDetail({ layoutOverride: 'column' })),
    'GET /api/v1/mediafiles/501': json(detail),
    'GET /api/v1/series/21': json(seriesDetail()),
    'GET /api/v1/mediafiles/721': json({ ...detail, titleKind: 'episode', titleId: 201, displayTitle: 'Invented Show 21 S02E01 · Episode 2-1' }),
    'GET /api/v1/history': json({ page: 1, pageSize: 50, totalRecords: 0, records: [] }),
    'GET /api/v1/languages': json(LANGUAGES),
    'GET /api/v1/probe': json({}),
    'PUT /api/v1/movies/1': async (request) => json({ ...movieDetail(), ...((await request.clone().json()) as object) }),
    'PUT /api/v1/series/21': async (request) => json({ ...seriesDetail(), ...((await request.clone().json()) as object) }),
    'POST /api/v1/cuesets/12/render': json({ id: 90, created: true, status: 'queued' }),
    'DELETE /api/v1/outputs/41': json({ deleted: ['a.ass'], keptModified: [] }),
    'POST /api/v1/outputs/delete': json({ deleted: ['a.ass'], keptModified: ['a.srt'] }),
    'POST /api/v1/library/generate': json({ jobs: [{ id: 60, created: true, status: 'queued' }], skipped: [] }),
    'POST /api/v1/generate': json({ jobs: [{ id: 61, created: true, status: 'queued' }], skipped: [] }),
    'POST /api/v1/estimate': apiError(404, 'not_found'),
    'GET /api/v1/settings/languages': json({ learningLanguages: [{ code: 'fr' }, { code: 'es' }] }),
    'GET /api/v1/costs/summary': json({ todayUsd: 0, monthUsd: 0, totalUsd: 0, dailyLimitUsd: null, monthlyLimitUsd: null, jobLimitUsd: null, byModel: [], unknownPriceCalls: 0 }),
    'GET /api/v1/system/status': json({ transcriptionLeavesLocalNetwork: false }),
    'GET /api/v1/settings/sources': json({ priority: [{ kind: 'hybrid', enabled: true }, { kind: 'embedded', enabled: true }] }),
    ...extra,
  });
}

const render = (path: string) =>
  renderRoutes(
    [
      { path: '/movies/:movieId', element: <MoviePage /> },
      { path: '/series/:seriesId', element: <SeriesPage /> },
      { path: '/series/:seriesId/files/:mediaFileId', element: <EpisodeFilePage /> },
      { path: '/movies', element: <p>movies list</p> },
    ],
    { path },
  );

const sent = (calls: Request[], method: string, path: string) => calls.filter((c) => c.method === method && new URL(c.url).pathname === path);
const body = async (calls: Request[], method: string, path: string) => sent(calls, method, path).at(-1)?.clone().json();

describe('title detail', () => {
  let toast: ReturnType<typeof vi.spyOn>;
  beforeEach(() => {
    toast = vi.spyOn(notifications, 'show').mockImplementation(() => '');
  });
  afterEach(() => vi.restoreAllMocks());

  it('lesson1: title detail shows why a track was rejected', async () => {
    server();
    render('/movies/1');
    const tracks = await screen.findByRole('region', { name: 'Tracks' });
    const forced = within(tracks).getByText('Stream #3').closest('tr') as HTMLElement;
    expect(within(forced).getByText('Rejected')).toBeInTheDocument();
    expect(within(forced).getByText('Marked as forced in the file')).toBeInTheDocument();
    expect(within(forced).getByText('Only 61 cues against 400 in the reference track')).toBeInTheDocument();
    expect(within(forced).getByRole('img', { name: 'Forced' })).toBeInTheDocument();
    const accepted = within(tracks).getByText('Stream #2').closest('tr') as HTMLElement;
    expect(within(accepted).getByText('Accepted')).toBeInTheDocument();
    expect(within(accepted).getByText('410 of 400')).toBeInTheDocument();
    expect(within(tracks).getByText('Verdicts for learning French.')).toBeInTheDocument();
  });

  it('issue 97: a verdict judged without reading every cue is labelled provisional', async () => {
    server();
    render('/movies/1');
    const tracks = await screen.findByRole('region', { name: 'Tracks' });
    const embedded = within(tracks).getByText('Stream #2').closest('tr') as HTMLElement;
    expect(within(embedded).getByText('Accepted')).toBeInTheDocument();
    expect(within(embedded).getByText('Provisional')).toBeInTheDocument();
    // A rejected verdict can be provisional too; one neutral explanation under the header fits both.
    const rejected = within(tracks).getByText('Stream #3').closest('tr') as HTMLElement;
    expect(within(rejected).getByText('Rejected')).toBeInTheDocument();
    expect(within(rejected).getByText('Provisional')).toBeInTheDocument();
    expect(within(tracks).getByText(/^Provisional: only some checks could run in this preview\. A job reads the whole track and can reach a different verdict/)).toBeInTheDocument();
    const sidecar = within(tracks).getByText(/\.fr\.srt$/).closest('tr') as HTMLElement;
    expect(within(sidecar).getByText('Accepted')).toBeInTheDocument();
    expect(within(sidecar).queryByText('Provisional')).not.toBeInTheDocument();
  });

  it('acceptance 4: the source chain lists primary, references, fallbacks and skipped sources', async () => {
    server();
    render('/movies/1');
    const chain = await screen.findByTestId('source-chain');
    expect(chain).toHaveTextContent('Primary: Embedded subtitles · Embedded #2 · SubRip · French');
    expect(chain).toHaveTextContent('Native-language reference: Stream #4 (en)');
    expect(chain).toHaveTextContent('Fallback: Subtitle file · Sidecar · fr.srt');
    expect(chain).toHaveTextContent('Skipped Bazarr: no Bazarr connection');
  });

  it('header, file facts, outputs, cue sets, cost, history and the live job strip', async () => {
    server();
    render('/movies/1');
    expect(await screen.findByRole('heading', { level: 1, name: 'Invented Film 1' })).toBeInTheDocument();
    expect(screen.getByText('Original: French')).toBeInTheDocument();
    expect(screen.getByTestId('title-meta')).toHaveTextContent('2021··7.1 / 10·1h 30m·Studio Imaginaire'); // year · monitored icon · …
    expect((await screen.findAllByText('/media/movies/Invented Film 1/Invented Film 1.mkv')).length).toBeGreaterThan(0);
    const outputs = screen.getByRole('region', { name: 'Outputs' });
    expect(within(outputs).getByText('Invented Film 1.fr.learn.ass')).toBeInTheDocument();
    expect(within(outputs).getByRole('link', { name: 'Download Invented Film 1.fr.learn.ass' })).toHaveAttribute('href', '/api/v1/outputs/41/content');
    expect(screen.getByRole('link', { name: 'Review 9 flagged cues' })).toHaveAttribute('href', '/cuesets/12/review');
    expect(screen.getByText('Spent on this file so far: $0.50')).toBeInTheDocument();
    expect(screen.getByTestId('active-jobs')).toHaveTextContent('batch 3/8');
    expect(screen.getByRole('progressbar', { name: 'Translating, 40%' })).toBeInTheDocument();
  });

  it('acceptance 5: Generate and Regenerate post the title; Change source posts the file with source and track', async () => {
    const { calls } = server();
    render('/movies/1');
    await screen.findByRole('region', { name: 'Tracks' });
    await userEvent.click(screen.getByRole('button', { name: 'Generate' }));
    let dialog = await screen.findByRole('dialog', { name: 'Generate: Invented Film 1' });
    expect(within(dialog).getByText('Estimate unavailable.')).toBeInTheDocument();
    await userEvent.click(within(dialog).getByRole('button', { name: 'Generate' }));
    await waitFor(async () => expect(await body(calls, 'POST', '/api/v1/library/generate')).toMatchObject({ movieIds: [1], regenerate: false, onlyMissing: true }));
    expect(toast).toHaveBeenCalledWith(expect.objectContaining({ title: '1 job queued' }));

    await userEvent.click(screen.getByRole('button', { name: 'Regenerate' }));
    dialog = await screen.findByRole('dialog', { name: 'Regenerate: Invented Film 1' });
    await userEvent.click(within(dialog).getByRole('radio', { name: 'High' }));
    await userEvent.click(within(dialog).getByRole('button', { name: 'Regenerate' }));
    await waitFor(() => expect(sent(calls, 'POST', '/api/v1/library/generate')).toHaveLength(2));
    expect(await body(calls, 'POST', '/api/v1/library/generate')).toMatchObject({ movieIds: [1], regenerate: true, priority: 10 });

    await userEvent.click(screen.getByRole('button', { name: 'Change source' }));
    dialog = await screen.findByRole('dialog', { name: 'Change source: Invented Film 1' });
    await userEvent.click(within(dialog).getByRole('combobox', { name: 'Source' }));
    await userEvent.click(await screen.findByRole('option', { name: 'Embedded subtitles' }));
    await userEvent.click(within(dialog).getByRole('combobox', { name: 'Track' }));
    const rejected = await screen.findByRole('option', { name: /Embedded #3 · SubRip · French \(forced\) \(rejected: Marked as forced/ });
    expect(rejected).toHaveAttribute('data-combobox-disabled', 'true');
    await userEvent.click(screen.getByRole('option', { name: 'Embedded #2 · SubRip · French' }));
    await userEvent.click(within(dialog).getByRole('button', { name: 'Generate with this source' }));
    await waitFor(async () =>
      expect(await body(calls, 'POST', '/api/v1/generate')).toMatchObject({
        videoPaths: ['/media/movies/Invented Film 1/Invented Film 1.mkv'],
        source: 'embedded',
        track: { origin: 'embedded', streamIndex: 2 },
      }),
    );
  });

  it('acceptance 6: Change layout stores the override, then re-renders the current cue set', async () => {
    const { calls } = server();
    render('/movies/1');
    await screen.findByRole('region', { name: 'Tracks' });
    await userEvent.click(screen.getByRole('button', { name: 'Change layout' }));
    const dialog = await screen.findByRole('dialog', { name: 'Change layout' });
    expect(within(dialog).getByRole('radio', { name: 'Columns' })).toBeChecked(); // the stored override
    await userEvent.click(within(dialog).getByRole('radio', { name: 'Inline' }));
    await userEvent.click(within(dialog).getByRole('button', { name: 'Save and re-render' }));
    await waitFor(async () => expect(await body(calls, 'POST', '/api/v1/cuesets/12/render')).toEqual({ layout: 'inline' }));
    expect(await body(calls, 'PUT', '/api/v1/movies/1')).toEqual({ layoutOverride: 'inline' });
    const put = calls.findIndex((c) => c.method === 'PUT');
    const rerender = calls.findIndex((c) => new URL(c.url).pathname.endsWith('/render'));
    expect(put).toBeLessThan(rerender);
    expect(toast).toHaveBeenCalledWith(expect.objectContaining({ message: 'Re-render queued' }));
  });

  it('Change layout without a current cue set only stores the override', async () => {
    const { calls } = server({}, fileDetail({ cueSets: [] }));
    render('/movies/1');
    await screen.findByRole('region', { name: 'Tracks' });
    await userEvent.click(screen.getByRole('button', { name: 'Change layout' }));
    const dialog = await screen.findByRole('dialog', { name: 'Change layout' });
    expect(within(dialog).getByText('Nothing has been generated yet: the next generation uses this layout.')).toBeInTheDocument();
    await userEvent.click(within(dialog).getByRole('radio', { name: 'From settings' }));
    await userEvent.click(within(dialog).getByRole('button', { name: 'Save' }));
    await waitFor(async () => expect(await body(calls, 'PUT', '/api/v1/movies/1')).toEqual({ layoutOverride: null }));
    expect(sent(calls, 'POST', '/api/v1/cuesets/12/render')).toHaveLength(0);
  });

  it('Edit overrides sends the full TitleOverridesUpdate; the header pencil opens it too', async () => {
    const { calls } = server();
    render('/movies/1');
    await screen.findByRole('region', { name: 'Tracks' });
    await userEvent.click(screen.getByRole('button', { name: 'Change the language to learn' }));
    const dialog = await screen.findByRole('dialog', { name: 'Overrides: Invented Film 1' });
    // The searchable language Select is not auto-focused: focus would open its list over the form.
    await waitFor(() => expect(within(dialog).getByRole('button', { name: 'Close' })).toHaveFocus());
    expect(screen.queryByRole('listbox')).toBeNull();
    await userEvent.click(within(dialog).getByRole('combobox', { name: 'Language to learn' }));
    await userEvent.click(await screen.findByRole('option', { name: 'Spanish (es)' }));
    await userEvent.click(within(dialog).getByRole('button', { name: 'Save' }));
    await waitFor(async () => expect(await body(calls, 'PUT', '/api/v1/movies/1')).toEqual({ languageOverride: 'es', layoutOverride: 'column', sourcePriorityOverride: null }));
  });

  it('Edit overrides: the source priority list replaces the inherited order and can be removed', async () => {
    const { calls } = server({
      'GET /api/v1/movies/1': json(movieDetail({ sourcePriorityOverride: [{ kind: 'sidecar', enabled: true }] })),
    });
    render('/movies/1');
    await screen.findByRole('region', { name: 'Tracks' });
    await userEvent.click(screen.getByRole('button', { name: 'Edit overrides' }));
    const dialog = await screen.findByRole('dialog', { name: 'Overrides: Invented Film 1' });
    const custom = within(dialog).getByRole('switch', { name: 'Use a custom source order for this title' });
    expect(custom).toBeChecked();
    const list = within(dialog).getByRole('list', { name: 'Source priority' });
    // The stored subset comes first; unlisted kinds are shown switched off (never used).
    expect(within(list).getAllByRole('listitem')[0]).toHaveTextContent('Subtitle file');
    await userEvent.click(within(list).getByRole('switch', { name: 'Use Whisper only' }));
    await userEvent.click(within(dialog).getByRole('button', { name: 'Save' }));
    await waitFor(async () =>
      expect((await body(calls, 'PUT', '/api/v1/movies/1')).sourcePriorityOverride).toEqual([
        { kind: 'sidecar', enabled: true },
        { kind: 'hybrid', enabled: false },
        { kind: 'embedded', enabled: false },
        { kind: 'bazarr', enabled: false },
        { kind: 'whisper', enabled: true },
        { kind: 'ocr', enabled: false },
      ]),
    );
    await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull());
    await userEvent.click(screen.getByRole('button', { name: 'Edit overrides' }));
    const again = await screen.findByRole('dialog', { name: 'Overrides: Invented Film 1' });
    await userEvent.click(within(again).getByRole('switch', { name: 'Use a custom source order for this title' }));
    expect(within(again).getByTestId('source-priority-inherited')).toHaveTextContent("Uses this server's order if it has one, otherwise Settings → Sources: Hybrid → Embedded subtitles");
    await userEvent.click(within(again).getByRole('button', { name: 'Save' }));
    await waitFor(async () => expect((await body(calls, 'PUT', '/api/v1/movies/1')).sourcePriorityOverride).toBeNull());
  });

  it('not probed: Re-probe asks GET /probe with refresh; outputs delete after a confirmation', async () => {
    const { calls } = server({}, fileDetail({ probe: null, plan: null, verdicts: {} }));
    render('/movies/1');
    expect(await screen.findByText('Not probed yet. Re-probe to read the tracks and judge them.')).toBeInTheDocument();
    await userEvent.click(within(screen.getByRole('region', { name: 'Source chain' })).getByRole('button', { name: 'Re-probe' }));
    await waitFor(() => expect(sent(calls, 'GET', '/api/v1/probe')).toHaveLength(1));
    const probe = new URL(sent(calls, 'GET', '/api/v1/probe')[0].url).searchParams;
    expect([probe.get('videoPath'), probe.get('refresh')]).toEqual(['/media/movies/Invented Film 1/Invented Film 1.mkv', 'true']);

    await userEvent.click(screen.getByRole('button', { name: 'Delete Invented Film 1.fr.learn.ass' }));
    const confirm = await screen.findByRole('dialog', { name: 'Delete output' });
    await userEvent.click(within(confirm).getByRole('button', { name: 'Delete' }));
    await waitFor(() => expect(sent(calls, 'DELETE', '/api/v1/outputs/41')).toHaveLength(1));
    await waitFor(() => expect(toast).toHaveBeenCalledWith(expect.objectContaining({ message: 'Output deleted' })));
    await userEvent.click(screen.getByRole('button', { name: 'Delete all outputs' }));
    const all = await screen.findByRole('dialog', { name: 'Delete 2 outputs' });
    await userEvent.click(within(all).getByRole('button', { name: 'Delete' }));
    await waitFor(async () => expect(await body(calls, 'POST', '/api/v1/outputs/delete')).toEqual({ ids: [41, 42] }));
    expect(toast).toHaveBeenCalledWith(expect.objectContaining({ message: '1 deleted; 1 kept because someone changed them' }));
  });

  it('deleting an output someone changed says the file was kept (issue #121)', async () => {
    const { calls } = server({ 'DELETE /api/v1/outputs/41': json({ deleted: [], keptModified: ['a.ass'] }) });
    render('/movies/1');
    await userEvent.click(await screen.findByRole('button', { name: 'Delete Invented Film 1.fr.learn.ass' }));
    const confirm = await screen.findByRole('dialog', { name: 'Delete output' });
    await userEvent.click(within(confirm).getByRole('button', { name: 'Delete' }));
    await waitFor(() => expect(sent(calls, 'DELETE', '/api/v1/outputs/41')).toHaveLength(1));
    await waitFor(() =>
      expect(toast).toHaveBeenCalledWith(
        expect.objectContaining({ message: "File kept because someone changed it; only Parlarr's record of it was removed" }),
      ),
    );
  });

  it('a movie without a file and a removed movie', async () => {
    server({ 'GET /api/v1/movies/1': json(movieDetail({ hasFile: false, file: null })) });
    const first = render('/movies/1');
    expect(await screen.findByText('No file yet')).toBeInTheDocument();
    expect(screen.getByText(/^Radarr has no file for this movie yet\./)).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Generate' })).toBeDisabled();
    first.unmount();
    server({ 'GET /api/v1/movies/1': apiError(404, 'not_found') });
    render('/movies/1');
    expect(await screen.findByText('This movie is no longer in the library')).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'Back to Movies' })).toHaveAttribute('href', '/movies');
  });

  it('series: seasons newest first, generate a season or an episode, episode links, history', async () => {
    const { calls } = server();
    render('/series/21');
    expect(await screen.findByRole('heading', { level: 1, name: 'Invented Show 21' })).toBeInTheDocument();
    expect(screen.getByText('0 / 1 generated')).toBeInTheDocument();
    expect(screen.getByText('2 / 2 generated')).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'Details of episode 1' })).toHaveAttribute('href', '/series/21/files/721');
    // Each episode shows its file's text track: season 2's only file is forced-only (#134).
    const row = screen.getByRole('link', { name: 'Details of episode 1' }).closest('tr');
    expect(row && within(row).getByText('Forced only')).toBeInTheDocument();
    await userEvent.click(screen.getByRole('button', { name: 'Generate season 2' }));
    let dialog = await screen.findByRole('dialog', { name: 'Generate: Invented Show 21 season 2' });
    expect(within(dialog).queryByRole('switch', { name: /Replace existing outputs/ })).toBeNull(); // nothing generated yet
    // The estimate takes no season: it prices that season's episodes with a file.
    await waitFor(async () => expect(await body(calls, 'POST', '/api/v1/estimate')).toMatchObject({ seriesIds: [], episodeIds: [201] }));
    await userEvent.click(within(dialog).getByRole('button', { name: 'Generate' }));
    await waitFor(async () => expect(await body(calls, 'POST', '/api/v1/library/generate')).toMatchObject({ seriesIds: [21], seasonNumber: 2 }));
    await userEvent.click(screen.getByRole('button', { name: 'Generate episode 1' }));
    dialog = await screen.findByRole('dialog', { name: 'Generate: Invented Show 21 S2E1' });
    await userEvent.click(within(dialog).getByRole('button', { name: 'Generate' }));
    await waitFor(async () => expect(await body(calls, 'POST', '/api/v1/library/generate')).toMatchObject({ episodeIds: [201] }));
    await userEvent.click(screen.getByRole('button', { name: 'Expand all' }));
    expect(await screen.findByRole('button', { name: 'Collapse all' })).toBeInTheDocument();
    const history = new URL(sent(calls, 'GET', '/api/v1/history')[0].url).searchParams.getAll('videoPath');
    expect(history).toEqual(['/media/series/Show/S01E01.mkv', '/media/series/Show/S01E02.mkv', '/media/series/Show/S02E01.mkv']);
    await userEvent.click(screen.getByRole('button', { name: 'Generate series' }));
    dialog = await screen.findByRole('dialog', { name: 'Generate: Invented Show 21' });
    await userEvent.click(within(dialog).getByRole('button', { name: 'Cancel' }));
    await userEvent.click(screen.getByRole('button', { name: 'Edit overrides' }));
    dialog = await screen.findByRole('dialog', { name: 'Overrides: Invented Show 21' });
    await userEvent.click(within(dialog).getByRole('button', { name: 'Save' }));
    await waitFor(async () => expect(await body(calls, 'PUT', '/api/v1/series/21')).toEqual({ languageOverride: null, layoutOverride: null, sourcePriorityOverride: null }));
  });

  it('series: the regenerate switch shows for targets with outputs; a failed history says so', async () => {
    const { calls } = server({ 'GET /api/v1/history': apiError(500, 'internal_error', 'History is broken') });
    render('/series/21');
    expect(await screen.findByTestId('error-state')).toBeInTheDocument();
    expect(screen.queryByText('No jobs for this title yet.')).toBeNull();
    await userEvent.click(screen.getByRole('button', { name: 'Retry' }));
    await waitFor(() => expect(sent(calls, 'GET', '/api/v1/history')).toHaveLength(2));

    await userEvent.click(screen.getByRole('button', { name: 'Generate season 1' }));
    let dialog = await screen.findByRole('dialog', { name: 'Generate: Invented Show 21 season 1' });
    await userEvent.click(within(dialog).getByRole('switch', { name: /Replace existing outputs/ }));
    await userEvent.click(within(dialog).getByRole('button', { name: 'Generate' }));
    await waitFor(async () => expect(await body(calls, 'POST', '/api/v1/library/generate')).toMatchObject({ seriesIds: [21], seasonNumber: 1, regenerate: true }));
    await userEvent.click(screen.getByRole('button', { name: 'Generate series' }));
    dialog = await screen.findByRole('dialog', { name: 'Generate: Invented Show 21' });
    expect(within(dialog).getByRole('switch', { name: /Replace existing outputs/ })).toBeInTheDocument();
  });

  it('episode file page: breadcrumb, sections and file actions on the series overrides', async () => {
    const { calls } = server();
    render('/series/21/files/721');
    expect(await screen.findByRole('heading', { level: 1, name: 'Invented Show 21 S02E01 · Episode 2-1' })).toBeInTheDocument();
    const crumbs = screen.getByRole('navigation', { name: 'Location' });
    expect(within(crumbs).getByRole('link', { name: 'Invented Show 21' })).toHaveAttribute('href', '/series/21');
    expect(within(crumbs).getByText('Season 2')).toBeInTheDocument();
    expect(screen.getByTestId('file-badges')).toHaveTextContent('Forced only');
    await userEvent.click(screen.getByRole('button', { name: 'Generate' }));
    const dialog = await screen.findByRole('dialog', { name: 'Generate: Invented Show 21 S02E01 · Episode 2-1' });
    await userEvent.click(within(dialog).getByRole('button', { name: 'Generate' }));
    await waitFor(async () => expect(await body(calls, 'POST', '/api/v1/library/generate')).toMatchObject({ mediaFileIds: [721] }));
    await userEvent.click(screen.getByRole('button', { name: 'Change layout' }));
    const layout = await screen.findByRole('dialog', { name: 'Change layout' });
    await userEvent.click(within(layout).getByRole('button', { name: 'Save only' }));
    await waitFor(async () => expect(await body(calls, 'PUT', '/api/v1/series/21')).toEqual({ layoutOverride: null }));
  });

  it('error: the page shows the API message', async () => {
    server({ 'GET /api/v1/series/21': apiError(500, 'internal_error', 'Database is locked') });
    render('/series/21');
    expect(await screen.findByTestId('error-state')).toHaveTextContent('req-test-1');
  });
});

describe('title events', () => {
  beforeEach(() => {
    vi.stubGlobal('WebSocket', FakeWebSocket);
    FakeWebSocket.instances = [];
  });
  afterEach(() => vi.unstubAllGlobals());

  it('job.progress moves the file’s job in place; job.created refreshes the detail', () => {
    const queryClient = testQueryClient();
    queryClient.setQueryData(['mediafiles', 501], fileDetail());
    queryClient.setQueryData(['mediafiles', 502], fileDetail({ jobs: [] }));
    const invalidate = vi.spyOn(queryClient, 'invalidateQueries');
    const close = connectSocket({ queryClient, url: () => 'ws://test/api/v1/ws', handlers: [handlers] });
    FakeWebSocket.last.open();
    handlers['job.progress']?.(
      { jobId: 7, status: 'running', stage: 'verify', stageIndex: 9, stageCount: 12, stageProgress: 0.5, overall: 0.9, message: 'Verifying', done: null, total: null, etaSeconds: 30, costUsd: 0.4 },
      queryClient,
    );
    const job = queryClient.getQueryData<MediaFileDetail>(['mediafiles', 501])?.jobs[0];
    expect([job?.progress, job?.currentStage, job?.etaSeconds, job?.costUsd]).toEqual([0.9, 'verify', 30, 0.4]);
    expect(queryClient.getQueryData<MediaFileDetail>(['mediafiles', 502])?.jobs).toEqual([]);
    vi.useFakeTimers();
    handlers['job.created']?.({}, queryClient);
    vi.advanceTimersByTime(300);
    expect(invalidate.mock.calls.map(([f]) => JSON.stringify(f?.queryKey))).toContain('["mediafiles"]');
    vi.useRealTimers();
    close();
  });
});
