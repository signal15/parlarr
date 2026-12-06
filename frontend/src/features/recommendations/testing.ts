import { json } from '../../test/utils';
import type { Page, Recommendation, RuleResource, ScoreFactor } from './data';

/** Invented data for the Recommendations tests (D18: no real titles or paths). */
export const FACTORS: ScoreFactor[] = [
  { name: 'language', points: 30, maxPoints: 30, explanation: 'The original language is your learning language #1.' },
  { name: 'source_quality', points: 30, maxPoints: 30, explanation: 'A full text subtitle track is available.' },
  { name: 'cost', points: 14.4, maxPoints: 15, explanation: 'Estimated $0.40 of a $10.00 per-job limit.' },
  { name: 'popularity', points: 9.6, maxPoints: 15, explanation: 'Rated 6.4/10 from 9,000 votes.' },
  { name: 'audio_language', points: 10, maxPoints: 10, explanation: 'An audio track is tagged with the language.' },
];

export function recommendation(overrides: Partial<Recommendation> = {}): Recommendation {
  return {
    id: 1,
    titleKind: 'movie',
    titleId: 7,
    title: 'Invented Film (2021)',
    year: 2021,
    language: 'fr',
    score: 94,
    factors: FACTORS,
    estimate: { cueCount: 1200, costUsd: 0.4, lowUsd: 0.28, highUsd: 0.6, durationSeconds: 600, sourceKind: 'embedded' },
    posterUrl: null,
    flags: {
      foreign: true,
      learningLanguage: 'fr',
      audioLanguages: ['fr'],
      textTrack: 'full',
      needsWhisper: false,
      generation: 'none',
      lastGeneratedAt: null,
      blocklisted: false,
      fileCounts: null,
    },
    ...overrides,
  };
}

export const SHOW = recommendation({
  id: 2,
  titleKind: 'series',
  titleId: 9,
  title: 'Invented Show',
  language: 'ja',
  score: 61,
  estimate: { cueCount: 4000, costUsd: null, lowUsd: null, highUsd: null, durationSeconds: 5400, sourceKind: 'whisper' },
});

export const page = <T>(records: T[]): Page<T> => ({ page: 1, pageSize: 50, totalRecords: records.length, records });

export function rule(overrides: Partial<RuleResource> = {}): RuleResource {
  return {
    id: 4,
    name: 'Invented rule',
    enabled: true,
    onImport: true,
    scheduled: false,
    kinds: ['movie', 'series'],
    connectionIds: [],
    languages: ['fr'],
    tags: ['learn'],
    qualityProfiles: [],
    episodeScope: 'new_only',
    layout: null,
    maxCostUsdPerItem: 1.5,
    maxItemsPerRun: 20,
    createdAt: '2026-01-10T09:00:00Z',
    updatedAt: '2026-01-10T09:00:00Z',
    lastRunAt: null,
    ...overrides,
  };
}

const LANGUAGES = [
  { code: 'fr', name: 'French', nativeName: 'français', iso639_2b: 'fre', iso639_3: 'fra', script: 'Latin', rtl: false, needsTransliteration: false },
  { code: 'ja', name: 'Japanese', nativeName: '日本語', iso639_2b: 'jpn', iso639_3: 'jpn', script: 'Han', rtl: false, needsTransliteration: true },
];

/** The reads every Recommendations page makes besides its own list. */
export function commonRoutes(learning: string[] = ['fr', 'ja']) {
  return {
    'GET /api/v1/languages': json(LANGUAGES),
    'GET /api/v1/settings/languages': json({ nativeLanguage: 'en', learningLanguages: learning.map((code) => ({ code })), flagAudioLanguages: true }),
    'GET /api/v1/connections': json([]),
    'GET /api/v1/system/tasks': json([]),
    'GET /api/v1/costs/summary': json({ todayUsd: 3, monthUsd: 40, totalUsd: 90, dailyLimitUsd: 25, monthlyLimitUsd: 200, jobLimitUsd: 10, byModel: [], unknownPriceCalls: 0 }),
  };
}

/** JSON body of the requests to `path` with `method`, in order. */
export function bodies(calls: Request[], method: string, path: string): Promise<unknown[]> {
  return Promise.all(calls.filter((c) => c.method === method && new URL(c.url).pathname === `/api/v1${path}`).map((c) => c.clone().json()));
}
