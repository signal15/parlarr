import { errorReply, type HandlerSet, type MockContext, type MockReply, type MockRequest } from '../api';
import { episodeFileDetail, mediaFileDetail, movieDetail, seriesDetail, type MediaFileDetail, type MovieDetail, type SeriesDetail } from '../fixtures/title';
import { libraryState } from './library';

/** What the title-detail mocks serve; override PUTs, deletes and re-renders change or record it. */
export interface TitleState {
  movie: MovieDetail;
  series: SeriesDetail;
  files: Record<number, MediaFileDetail>;
  /** Re-render requests (`POST /cuesets/{id}/render`) with their bodies. */
  renders: { cueSetId: number; body: unknown }[];
  probes: string[];
}

export function titleState(context: Pick<MockContext, 'store'> & Partial<Pick<MockContext, 'state'>>): TitleState {
  if (!context.store.title) {
    const movie = movieDetail();
    const file = context.state === 'empty' ? { ...mediaFileDetail(), probe: null, verdicts: {}, plan: null, outputs: [], cueSets: [], jobs: [], costUsd: 0 } : mediaFileDetail();
    const episode = episodeFileDetail();
    context.store.title = {
      movie,
      series: seriesDetail(),
      files: { [file.file.id]: file, [episode.file.id]: episode },
      renders: [],
      probes: [],
    } satisfies TitleState;
  }
  return context.store.title as TitleState;
}

/**
 * Title detail routes (C§13.1): movie and series detail, media file detail, history by path,
 * probe, override PUTs, re-render and output deletes. `error` answers the detail reads with a
 * 500; `empty` serves a movie whose file was never probed or generated.
 */
export const title: HandlerSet = (context) => {
  const s = () => titleState(context);
  const read = (reply: (request: MockRequest) => MockReply) => (request: MockRequest): MockReply =>
    context.state === 'error' ? errorReply() : context.state === 'loading' ? 'never' : reply(request);
  const notFound = (what: string) => errorReply(404, 'not_found', `${what} does not exist`);
  const record = (request: MockRequest) => libraryState(context).sent.push({ method: request.method, path: request.url.pathname, body: request.body });
  const overrides = (target: MovieDetail | SeriesDetail, request: MockRequest): MockReply => {
    record(request);
    const body = request.body as Record<string, unknown>;
    for (const field of ['languageOverride', 'layoutOverride', 'sourcePriorityOverride'] as const) {
      if (field in body) Object.assign(target, { [field]: body[field] });
    }
    target.effectiveLanguage = target.languageOverride ?? target.originalLanguage;
    return { body: target };
  };
  return [
    { method: 'GET', path: '/api/v1/movies/:id', reply: read(({ params }) => (Number(params.id) === s().movie.id ? { body: s().movie } : notFound(`movie ${params.id}`))) },
    { method: 'GET', path: '/api/v1/series/:id', reply: read(({ params }) => (Number(params.id) === s().series.id ? { body: s().series } : notFound(`series ${params.id}`))) },
    { method: 'GET', path: '/api/v1/mediafiles/:id', reply: read(({ params }) => (s().files[Number(params.id)] ? { body: s().files[Number(params.id)] } : notFound(`media file ${params.id}`))) },
    {
      method: 'GET',
      path: '/api/v1/history',
      reply: read(({ url }) => {
        const paths = url.searchParams.getAll('videoPath');
        const records = Object.values(s().files)
          .flatMap((f) => f.jobs)
          .filter((j) => j.videoPath && paths.includes(j.videoPath) && ['completed', 'failed', 'cancelled'].includes(j.status));
        return { body: { page: 1, pageSize: 50, totalRecords: records.length, records } };
      }),
    },
    {
      method: 'GET',
      path: '/api/v1/probe',
      reply: ({ url }) => {
        const path = url.searchParams.get('videoPath') ?? '';
        s().probes.push(path);
        const full = mediaFileDetail();
        const file = Object.values(s().files).find((f) => f.file.path === path);
        if (file && !file.probe) Object.assign(file, { probe: full.probe, verdicts: full.verdicts, plan: full.plan });
        return { body: { probe: full.probe, language: 'fr', verdicts: full.verdicts.fr, plan: full.plan } };
      },
    },
    { method: 'PUT', path: '/api/v1/movies/:id', reply: (request) => overrides(s().movie, request) },
    { method: 'PUT', path: '/api/v1/series/:id', reply: (request) => overrides(s().series, request) },
    {
      method: 'POST',
      path: '/api/v1/cuesets/:id/render',
      reply: ({ params, body }) => {
        s().renders.push({ cueSetId: Number(params.id), body });
        return { body: { id: 950 + s().renders.length, created: true, status: 'queued' } };
      },
    },
    {
      method: 'DELETE',
      path: '/api/v1/outputs/:id',
      reply: ({ params }) => {
        const output = Object.values(s().files).flatMap((f) => f.outputs).find((o) => o.id === Number(params.id));
        if (!output) return { status: 404, body: { code: 'not_found', message: `output ${params.id} does not exist` } };
        for (const f of Object.values(s().files)) f.outputs = f.outputs.filter((o) => o.id !== output.id);
        const kept = output.status === 'modified';
        return { body: { deleted: kept ? [] : [output.path], keptModified: kept ? [output.path] : [] } };
      },
    },
    {
      method: 'POST',
      path: '/api/v1/outputs/delete',
      reply: ({ body }) => {
        const ids = (body as { ids: number[] }).ids;
        const all = Object.values(s().files).flatMap((f) => f.outputs.filter((o) => ids.includes(o.id)));
        const kept = all.filter((o) => o.status === 'modified');
        for (const f of Object.values(s().files)) f.outputs = f.outputs.filter((o) => !ids.includes(o.id) || o.status === 'modified');
        return { body: { deleted: all.filter((o) => o.status !== 'modified').map((o) => o.path), keptModified: kept.map((o) => o.path) } };
      },
    },
  ];
};
