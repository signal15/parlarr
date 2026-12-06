import type { Page } from '@playwright/test';
import { errorReply, type HandlerSet, type MockContext, type MockHandle, type MockReply, type MockRequest } from '../api';
import {
  costSummary,
  estimateFor,
  estimateForPaths,
  libraryConnections,
  listing,
  posterTitles,
  recommendations,
  refreshTask,
  rulePreview,
  rules,
  searchResults,
  type Recommendation,
  type RuleResource,
} from '../fixtures/recommendations';
import { posterDataUrl } from '../posters';

/** What the Recommendations mocks serve; actions change it, so the page shows the returned state. */
export interface RecommendationsState {
  recommendations: Recommendation[];
  rules: RuleResource[];
  learning: string[];
  /** Bodies of the writes (generate, rules, refresh), in order. */
  writes: { method: string; path: string; body: unknown }[];
  nextId: number;
}

export function recommendationsState(context: Pick<MockContext, 'store'> & Partial<Pick<MockContext, 'state'>>): RecommendationsState {
  const empty = context.state === 'empty';
  context.store.recommendations ??= {
    recommendations: empty ? [] : recommendations(),
    rules: empty ? [] : rules(),
    learning: ['fr', 'ja'],
    writes: [],
    nextId: 500,
  } satisfies RecommendationsState;
  return context.store.recommendations as RecommendationsState;
}

export const stateOf = (api: MockHandle) => recommendationsState({ store: api.store });

function paged<T>({ url }: MockRequest, records: T[]): MockReply {
  const page = Number(url.searchParams.get('page') ?? 1);
  const pageSize = Number(url.searchParams.get('pageSize') ?? 50);
  return { body: { page, pageSize, totalRecords: records.length, records: records.slice((page - 1) * pageSize, page * pageSize) } };
}

/**
 * Recommendations, rules, estimate, manual add and their helpers (C§13.1) for the screen specs.
 * `error` answers the page's main reads with a 500, `loading` never answers them.
 */
export const recommendationsMocks: HandlerSet = (context) => {
  const s = () => recommendationsState(context);
  const read = (reply: (request: MockRequest) => MockReply) => (request: MockRequest): MockReply =>
    context.state === 'error' ? errorReply() : context.state === 'loading' ? 'never' : reply(request);
  const write = (request: MockRequest, reply: MockReply): MockReply => {
    s().writes.push({ method: request.method, path: request.url.pathname.replace('/api/v1', ''), body: request.body });
    return reply;
  };
  const jobs = (count: number) => Array.from({ length: count }, () => ({ id: s().nextId++, created: true, status: 'queued' }));

  return [
    {
      method: 'GET',
      path: '/api/v1/recommendations',
      reply: read((request) => {
        const q = request.url.searchParams;
        const rows = s().recommendations.filter(
          (r) =>
            (!q.get('language') || r.language === q.get('language')) &&
            (!q.get('kind') || r.titleKind === q.get('kind')) &&
            r.score >= Number(q.get('minScore') ?? 0) &&
            (!q.get('connectionId') || (q.get('connectionId') === '1') === (r.titleKind === 'movie')),
        );
        return paged(request, rows);
      }),
    },
    {
      method: 'GET',
      path: '/api/v1/settings/languages',
      reply: () => ({ body: { nativeLanguage: 'en', learningLanguages: s().learning.map((code) => ({ code, transliteration: true, scheme: null })), flagAudioLanguages: true } }),
    },
    { method: 'GET', path: '/api/v1/connections', reply: () => ({ body: libraryConnections() }) },
    { method: 'GET', path: '/api/v1/system/tasks', reply: () => ({ body: [refreshTask()] }) },
    { method: 'GET', path: '/api/v1/costs/summary', reply: () => ({ body: costSummary() }) },
    {
      method: 'POST',
      path: '/api/v1/system/tasks/recommendations_refresh/run',
      reply: (request) => write(request, { body: { id: s().nextId++, created: true, status: 'queued' } }),
    },
    {
      method: 'POST',
      path: '/api/v1/estimate',
      reply: ({ body }) => {
        const { movieIds = [], seriesIds = [], videoPaths = [] } = (body ?? {}) as { movieIds?: number[]; seriesIds?: number[]; videoPaths?: string[] };
        const items = s().recommendations.filter((r) => (r.titleKind === 'movie' ? movieIds : seriesIds).includes(r.titleId));
        return { body: videoPaths.length ? estimateForPaths(videoPaths) : estimateFor(items) };
      },
    },
    {
      method: 'POST',
      path: '/api/v1/library/generate',
      reply: (request) => {
        const { movieIds = [], seriesIds = [] } = (request.body ?? {}) as { movieIds?: number[]; seriesIds?: number[] };
        for (const r of s().recommendations) {
          if ((r.titleKind === 'movie' ? movieIds : seriesIds).includes(r.titleId)) r.flags = { ...r.flags, generation: 'queued' };
        }
        return write(request, { body: { jobs: jobs(movieIds.length + seriesIds.length), skipped: [] } });
      },
    },
    { method: 'GET', path: '/api/v1/rules', reply: read(() => ({ body: s().rules })) },
    {
      method: 'POST',
      path: '/api/v1/rules/preview',
      reply: (request) => write(request, { body: rulePreview() }),
    },
    {
      method: 'POST',
      path: '/api/v1/rules',
      reply: (request) => {
        const at = '2026-01-15T12:00:00Z';
        const rule = { ...(request.body as RuleResource), id: s().nextId++, createdAt: at, updatedAt: at, lastRunAt: null };
        s().rules.push(rule);
        return write(request, { body: rule });
      },
    },
    {
      method: 'PUT',
      path: '/api/v1/rules/:id',
      reply: (request) => {
        const rule = s().rules.find((r) => r.id === Number(request.params.id));
        if (!rule) return errorReply(404, 'not_found', `rule ${request.params.id} does not exist`);
        Object.assign(rule, request.body);
        return write(request, { body: rule });
      },
    },
    {
      method: 'DELETE',
      path: '/api/v1/rules/:id',
      reply: (request) => {
        s().rules = s().rules.filter((r) => r.id !== Number(request.params.id));
        return write(request, { status: 204 });
      },
    },
    {
      method: 'POST',
      path: '/api/v1/rules/:id/run',
      reply: (request) => write(request, { body: { id: s().nextId++, created: true, status: 'queued' } }),
    },
    {
      method: 'GET',
      path: '/api/v1/library/search',
      reply: read((request) => {
        const term = (request.url.searchParams.get('term') ?? '').toLowerCase();
        return { body: context.state === 'empty' ? [] : searchResults().filter((r) => r.title.toLowerCase().includes(term)) };
      }),
    },
    {
      method: 'GET',
      path: '/api/v1/filesystem',
      reply: read((request) => ({ body: listing(request.url.searchParams.get('path') ?? '') })),
    },
    // Specs that want artwork call `servePosters`, which runs before these JSON mocks; elsewhere the
    // thumbnails fall back to their generated gradient.
    { method: 'GET', path: '/api/v1/mediacover/:kind/:id/:cover', reply: () => errorReply(404, 'not_found', 'No cover') },
    {
      method: 'POST',
      path: '/api/v1/generate',
      reply: (request) => {
        const { videoPaths = [] } = (request.body ?? {}) as { videoPaths?: string[] };
        return write(request, { body: { jobs: jobs(videoPaths.length), skipped: [] } });
      },
    },
  ];
};

/**
 * Generated artwork for `GET /mediacover/...` (D18: never real posters). Registered after
 * `mockApi`, so Playwright runs it first; image responses cannot go through the JSON mocks.
 */
export async function servePosters(page: Page): Promise<void> {
  const titles = posterTitles();
  await page.route(
    (url) => url.pathname.startsWith('/api/v1/mediacover/'),
    async (route) => {
      const [kind, id] = new URL(route.request().url()).pathname.split('/').slice(4, 6);
      const svg = decodeURIComponent(posterDataUrl(titles[`${kind}/${id}`] ?? 'Invented', 64).split(',')[1]);
      await route.fulfill({ status: 200, contentType: 'image/svg+xml', body: svg });
    },
  );
}
