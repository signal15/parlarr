import type { Page } from '@playwright/test';
import { errorReply, type HandlerSet, type MockContext, type MockReply, type MockRequest } from '../api';
import { costSummary } from '../fixtures/activity';
import { connections, movies, seriesList, type ConnectionResource, type Flags, type MovieResource, type SeriesResource, type TitleResource } from '../fixtures/library';
import { fanartDataUrl, posterDataUrl } from '../posters';

/** What the Library mocks serve; editor PUTs and generate requests change or record it. */
export interface LibraryState {
  movies: MovieResource[];
  series: SeriesResource[];
  connections: ConnectionResource[];
  /** Bodies of the write requests, for assertions. */
  sent: { method: string; path: string; body: unknown }[];
  /** `POST /estimate` answers 404 (route of PR-17 not merged) unless set. */
  estimate: boolean;
  nextJobId: number;
}

export function libraryState(context: Pick<MockContext, 'store'> & Partial<Pick<MockContext, 'state'>>): LibraryState {
  const empty = context.state === 'empty';
  context.store.library ??= {
    movies: empty ? [] : movies(),
    series: empty ? [] : seriesList(),
    connections: empty ? [] : connections(),
    sent: [],
    estimate: false,
    nextJobId: 900,
  } satisfies LibraryState;
  return context.store.library as LibraryState;
}

/** The languages of the invented library (base.ts serves a shorter list for other pages). */
const LANGUAGES = (
  [
    ['de', 'German', 'Deutsch', 'ger', 'deu', 'Latin'],
    ['en', 'English', 'English', 'eng', 'eng', 'Latin'],
    ['es', 'Spanish', 'español', 'spa', 'spa', 'Latin'],
    ['fr', 'French', 'français', 'fre', 'fra', 'Latin'],
    ['it', 'Italian', 'italiano', 'ita', 'ita', 'Latin'],
    ['ja', 'Japanese', '日本語', 'jpn', 'jpn', 'Han'],
    ['pt', 'Portuguese', 'português', 'por', 'por', 'Latin'],
    ['ru', 'Russian', 'русский', 'rus', 'rus', 'Cyrillic'],
  ] as const
).map(([code, name, nativeName, iso639_2b, iso639_3, script]) => ({
  code,
  name,
  nativeName,
  iso639_2b,
  iso639_3,
  script,
  rtl: false,
  needsTransliteration: script !== 'Latin',
}));

const flagsOf = (t: TitleResource) => (t.flags ?? null) as Flags | null;

const SORTS: Record<string, (t: TitleResource) => string | number> = {
  sortTitle: (t) => t.sortTitle,
  year: (t) => t.year ?? 0,
  originalLanguage: (t) => t.originalLanguage ?? '',
  rating: (t) => t.rating ?? 0,
  popularity: (t) => ('popularity' in t ? (t.popularity ?? 0) : 0),
  episodeFileCount: (t) => ('episodeFileCount' in t ? t.episodeFileCount : 0),
  lastGeneratedAt: (t) => flagsOf(t)?.lastGeneratedAt ?? '',
};

/** `GET /movies` and `GET /series`: the filters, sort and paging of 02-contracts.md §13.1. */
function list({ url }: MockRequest, rows: TitleResource[]): MockReply {
  const q = url.searchParams;
  const search = (q.get('search') ?? '').toLowerCase();
  const filtered = rows.filter((t) => {
    const f = flagsOf(t);
    if (search && !t.title.toLowerCase().includes(search)) return false;
    if (q.get('connectionId') && t.connectionId !== Number(q.get('connectionId'))) return false;
    if (q.get('language') && t.effectiveLanguage !== q.get('language')) return false;
    if (q.get('monitored') && String(t.monitored) !== q.get('monitored')) return false;
    if (q.get('flag') === 'foreign' && !f?.foreign) return false;
    if (q.get('flag') === 'learning' && !f?.learningLanguage) return false;
    if (q.get('textTrack') && f?.textTrack !== q.get('textTrack')) return false;
    if (q.get('generation') && f?.generation !== q.get('generation')) return false;
    return true;
  });
  const key = SORTS[q.get('sortKey') ?? 'sortTitle'] ?? SORTS.sortTitle;
  const dir = q.get('sortDirection') === 'desc' ? -1 : 1;
  filtered.sort((a, b) => (key(a) < key(b) ? -dir : key(a) > key(b) ? dir : a.id - b.id));
  const page = Number(q.get('page') ?? 1);
  const pageSize = Number(q.get('pageSize') ?? 50);
  return { body: { page, pageSize, totalRecords: filtered.length, records: filtered.slice((page - 1) * pageSize, page * pageSize) } };
}

/**
 * Library routes (C§13.1) for the screen specs: lists, connections, editor, sync, library
 * generate, search, estimate and what the generate dialog reads. `error` answers the lists with
 * a 500, `loading` never answers them, `empty` has no titles and no library connection.
 */
export const library: HandlerSet = (context) => {
  const s = () => libraryState(context);
  const read = (reply: (request: MockRequest) => MockReply) => (request: MockRequest): MockReply =>
    context.state === 'error' ? errorReply() : context.state === 'loading' ? 'never' : reply(request);
  const record = (request: MockRequest) => s().sent.push({ method: request.method, path: request.url.pathname, body: request.body });
  const editor = (kind: 'movies' | 'series') => (request: MockRequest): MockReply => {
    record(request);
    const body = request.body as { ids: number[] } & Record<string, unknown>;
    const rows = (s()[kind] as TitleResource[]).filter((t) => body.ids.includes(t.id));
    for (const row of rows) {
      for (const field of ['languageOverride', 'layoutOverride', 'sourcePriorityOverride'] as const) {
        if (field in body) Object.assign(row, { [field]: body[field] });
      }
      row.effectiveLanguage = row.languageOverride ?? row.originalLanguage;
    }
    return { body: rows };
  };
  const queued = (request: MockRequest): MockReply => {
    record(request);
    const id = s().nextJobId++;
    return { body: { jobs: [{ id, created: true, status: 'queued' }], skipped: [] } };
  };
  return [
    { method: 'GET', path: '/api/v1/movies', reply: read((request) => list(request, s().movies)) },
    { method: 'GET', path: '/api/v1/series', reply: read((request) => list(request, s().series)) },
    {
      method: 'GET',
      path: '/api/v1/connections',
      reply: ({ url }) => ({ body: s().connections.filter((c) => !url.searchParams.get('category') || c.category === url.searchParams.get('category')) }),
    },
    { method: 'PUT', path: '/api/v1/movies/editor', reply: editor('movies') },
    { method: 'PUT', path: '/api/v1/series/editor', reply: editor('series') },
    {
      method: 'POST',
      path: '/api/v1/library/sync',
      reply: (request) => {
        record(request);
        return { body: { id: s().nextJobId++, created: true, status: 'queued' } };
      },
    },
    { method: 'POST', path: '/api/v1/library/generate', reply: queued },
    { method: 'POST', path: '/api/v1/generate', reply: queued },
    {
      method: 'GET',
      path: '/api/v1/library/search',
      reply: ({ url }) => {
        const term = (url.searchParams.get('term') ?? '').toLowerCase();
        const hits = [...s().movies.map((m) => ['movie', m] as const), ...s().series.map((t) => ['series', t] as const)]
          .filter(([, t]) => t.title.toLowerCase().includes(term))
          .map(([kind, t]) => ({ kind, id: t.id, title: t.title, year: t.year, posterUrl: t.posterUrl }));
        return { body: hits.slice(0, Number(url.searchParams.get('limit') ?? 20)) };
      },
    },
    {
      method: 'POST',
      path: '/api/v1/estimate',
      reply: () =>
        s().estimate
          ? {
              body: {
                items: [{ videoPath: '/media/movies/x.mkv', title: 'x', estimate: { cueCount: 1400, costUsd: 1.84, lowUsd: 1.5, highUsd: 2.3, durationSeconds: 1260, sourceKind: 'embedded' } }],
                totalCostUsd: 1.84,
                totalSeconds: 1260,
              },
            }
          : errorReply(404, 'not_found', 'Not Found'),
    },
    { method: 'GET', path: '/api/v1/languages', reply: () => ({ body: LANGUAGES }) },
    { method: 'GET', path: '/api/v1/settings/languages', reply: () => ({ body: { nativeLanguage: 'en', learningLanguages: [{ code: 'fr' }, { code: 'es' }, { code: 'ja' }] } }) },
    { method: 'GET', path: '/api/v1/costs/summary', reply: () => ({ body: costSummary() }) },
    // Images: specs that look at posters call `mockCovers`; elsewhere the placeholder shows.
    { method: 'GET', path: '/api/v1/mediacover/:kind/:id/:type', reply: () => errorReply(404, 'not_found', 'no cover') },
  ];
};

/** Generated SVG artwork for `/mediacover/{kind}/{id}/{type}` (D18: never real posters). */
export async function mockCovers(page: Page, context: Pick<MockContext, 'store'>): Promise<void> {
  await page.route(
    (url) => url.pathname.startsWith('/api/v1/mediacover/'),
    async (route) => {
      const [, , , , kind, id, type] = new URL(route.request().url()).pathname.split('/');
      const s = libraryState(context);
      const rows: TitleResource[] = kind === 'movie' ? s.movies : s.series;
      const title = rows.find((t) => t.id === Number(id))?.title ?? 'Parlarr';
      const dataUrl = type === 'fanart' ? fanartDataUrl(title) : posterDataUrl(title);
      await route.fulfill({ contentType: 'image/svg+xml', body: decodeURIComponent(dataUrl.slice(dataUrl.indexOf(',') + 1)) });
    },
  );
}
