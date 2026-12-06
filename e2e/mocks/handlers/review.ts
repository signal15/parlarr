import { errorReply, type HandlerSet, type MockContext, type MockReply, type MockRequest } from '../api';
import { AR_CUE_SET_ID, arabicCues, CUE_SET_ID, isFlagged, mandarinCues, OUTPUT_STYLE, REVIEW_LANGUAGES, reviewCues, reviewCueSet, ZH_CUE_SET_ID, type CueResource } from '../fixtures/review';

/** What the cue editor mocks serve (cues by cue set id); PUTs change the cues, re-renders are recorded. */
export interface ReviewState {
  sets: Record<number, CueResource[]>;
  puts: { index: number; body: Record<string, unknown> }[];
  renders: unknown[];
}

export function reviewState(context: Pick<MockContext, 'store'> & Partial<Pick<MockContext, 'state'>>): ReviewState {
  context.store.review ??= {
    sets: {
      [CUE_SET_ID]: context.state === 'empty' ? reviewCues().map((c) => ({ ...c, flags: [] })) : reviewCues(),
      [ZH_CUE_SET_ID]: mandarinCues(),
      [AR_CUE_SET_ID]: arabicCues(),
    },
    puts: [],
    renders: [],
  } satisfies ReviewState;
  return context.store.review as ReviewState;
}

/** The server's alignment check (lesson 6): a gloss pointing past the tokens is a 422 on its field. */
function invalid(cue: CueResource): MockReply | null {
  const i = cue.lit.findIndex(([, token]) => token >= cue.tokens.length);
  if (i === -1) return null;
  const [gloss, token] = cue.lit[i];
  const msg = `gloss '${gloss}' points at token ${token}, but the cue has ${cue.tokens.length} tokens`;
  return { status: 422, body: { code: 'validation_error', message: msg, details: [{ loc: ['body', 'lit', i, 'token'], msg, type: 'token_index' }], requestId: 'e2e0f00dcafe' } };
}

/**
 * Cue review routes (C§13.1): the cue set, its cues (`filter=review|all`, pages of 50), the cue
 * PUT (merge, check, mark edited, clear low_confidence and contamination_suspect), re-render and
 * the output style and languages. `error` fails the cue set read, `empty` serves a French set
 * with nothing flagged. Sets 13 (Mandarin) and 14 (Arabic) show the translit and RTL layouts.
 */
export const review: HandlerSet = (context) => {
  const cues = (params: Record<string, string>): CueResource[] | undefined => reviewState(context).sets[Number(params.id)];
  const read = (reply: (request: MockRequest) => MockReply) => (request: MockRequest): MockReply =>
    context.state === 'error' ? errorReply() : context.state === 'loading' ? 'never' : reply(request);
  const notFound = (id: string) => errorReply(404, 'not_found', `cue set ${id} does not exist`);
  return [
    { method: 'GET', path: '/api/v1/cuesets/:id', reply: read(({ params }) => {
        const set = cues(params);
        return set ? { body: reviewCueSet(Number(params.id), set) } : notFound(params.id);
      }),
    },
    {
      method: 'GET',
      path: '/api/v1/cuesets/:id/cues',
      reply: read(({ params, url }) => {
        const set = cues(params);
        if (!set) return notFound(params.id);
        const all = url.searchParams.get('filter') === 'all';
        const page = Number(url.searchParams.get('page') ?? 1);
        const pageSize = Number(url.searchParams.get('pageSize') ?? 50);
        const rows = all ? set : set.filter(isFlagged);
        return { body: { page, pageSize, totalRecords: rows.length, records: rows.slice((page - 1) * pageSize, page * pageSize) } };
      }),
    },
    {
      method: 'PUT',
      path: '/api/v1/cuesets/:id/cues/:index',
      reply: ({ params, body }) => {
        const index = Number(params.index);
        const set = cues(params);
        const at = set?.findIndex((c) => c.index === index) ?? -1;
        if (!set || at === -1) return errorReply(404, 'not_found', `cue set ${params.id} has no cue ${index}`);
        const update = body as Record<string, unknown> & { lit?: { gloss: string; token: number }[] };
        reviewState(context).puts.push({ index, body: update });
        const merged: CueResource = { ...set[at], ...update, lit: update.lit ? update.lit.map((p) => [p.gloss, p.token] as [string, number]) : set[at].lit } as CueResource;
        const refused = invalid(merged);
        if (refused) return refused;
        merged.flags = (merged.flags ?? []).filter((f) => f !== 'low_confidence' && f !== 'contamination_suspect');
        merged.edited = true;
        set[at] = merged;
        return { body: merged };
      },
    },
    {
      method: 'POST',
      path: '/api/v1/cuesets/:id/render',
      reply: ({ body }) => {
        const { renders } = reviewState(context);
        renders.push(body);
        return { body: { id: 950 + renders.length, created: true, status: 'queued' } };
      },
    },
    { method: 'GET', path: '/api/v1/settings/output_style', reply: () => ({ body: OUTPUT_STYLE }) },
    { method: 'GET', path: '/api/v1/languages', reply: () => ({ body: REVIEW_LANGUAGES }) },
  ];
};
