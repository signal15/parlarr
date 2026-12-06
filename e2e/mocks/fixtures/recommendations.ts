import type { components } from '../../../frontend/src/api/schema';

/**
 * Typed factories for the Recommendations screens (03-ui.md §13.1). Every title, path, rating and
 * price is invented (D18). Scores follow the binding weights of 02-contracts.md §12, so the
 * breakdown popover adds up.
 */
type Schemas = components['schemas'];
export type Recommendation = Schemas['Recommendation'];
export type ScoreFactor = Schemas['ScoreFactor'];
export type TitleFlags = Schemas['TitleFlags'];
export type RuleResource = Schemas['RuleResource'];
export type RulePreview = Schemas['RulePreview'];
export type EstimateResponse = Schemas['EstimateResponse'];
export type SearchResult = Schemas['SearchResult'];
export type FilesystemListing = Schemas['FilesystemListing'];
export type TaskResource = Schemas['TaskResource'];
export type ConnectionResource = Schemas['ConnectionResource'];
export type CostSummary = Schemas['CostSummary'];

const JOB_LIMIT = 10;

type Source = 'text' | 'hybrid' | 'whisper' | 'ocr';
const SOURCE: Record<Source, [number, string]> = {
  text: [30, 'A full text subtitle track is available.'],
  hybrid: [22, 'No full text track yet: Bazarr can fetch subtitles to fuse with a Whisper transcription (Hybrid).'],
  whisper: [15, 'No full text track: Whisper will transcribe the audio.'],
  ocr: [8, 'Only image subtitles: they need OCR.'],
};

interface Inputs {
  rank: number | null; // learning language #k; null = only the audio matches
  source: Source;
  costUsd: number | null;
  rating: number | null;
  votes: number | null;
  audio: 'match' | 'untagged' | 'other';
}

const round = (n: number) => Math.round(n * 100) / 100;

/** The score and its factors, as `library.recommend.score` computes them. */
export function scored({ rank, source, costUsd, rating, votes, audio }: Inputs): { score: number; factors: ScoreFactor[] } {
  const factors: ScoreFactor[] = [
    rank === null
      ? { name: 'language', points: 15, maxPoints: 30, explanation: 'Only the audio includes one of your learning languages.' }
      : { name: 'language', points: Math.max(15, 30 - 5 * (rank - 1)), maxPoints: 30, explanation: `The original language is your learning language #${rank}.` },
    { name: 'source_quality', points: SOURCE[source][0], maxPoints: 30, explanation: SOURCE[source][1] },
    costUsd === null
      ? { name: 'cost', points: 7.5, maxPoints: 15, explanation: 'The translation model has no price, so the cost is unknown.' }
      : {
          name: 'cost',
          points: round(15 * (1 - Math.min(1, costUsd / JOB_LIMIT))),
          maxPoints: 15,
          explanation: `Estimated $${costUsd.toFixed(2)} of a $${JOB_LIMIT.toFixed(2)} per-job limit.`,
        },
    rating === null || votes === null
      ? { name: 'popularity', points: 5, maxPoints: 15, explanation: 'Sonarr or Radarr has no rating for it.' }
      : {
          name: 'popularity',
          points: round(((15 * rating) / 10) * Math.min(1, Math.log10(votes + 1) / 4)),
          maxPoints: 15,
          explanation: `Rated ${rating.toFixed(1)}/10 from ${votes.toLocaleString('en-US')} votes.`,
        },
    {
      name: 'audio_language',
      points: { match: 10, untagged: 5, other: 0 }[audio],
      maxPoints: 10,
      explanation: {
        match: 'An audio track is tagged with the language.',
        untagged: 'The audio tracks have no language tags.',
        other: 'The audio tracks are in other languages.',
      }[audio],
    },
  ];
  return { score: round(factors.reduce((sum, f) => sum + f.points, 0)), factors };
}

export function flags(overrides: Partial<TitleFlags> = {}): TitleFlags {
  return {
    foreign: true,
    learningLanguage: 'fr',
    audioLanguages: ['fr'],
    textTrack: 'full',
    needsWhisper: false,
    generation: 'none',
    lastGeneratedAt: null,
    blocklisted: false,
    fileCounts: null,
    ...overrides,
  };
}

interface Seed extends Inputs {
  id: number;
  kind: 'movie' | 'series';
  titleId: number;
  title: string;
  year: number;
  language: string;
  cues: number;
  seconds: number;
  sourceKind: Recommendation['estimate']['sourceKind'];
  flags?: Partial<TitleFlags>;
}

function recommendation(seed: Seed): Recommendation {
  const { score, factors } = scored(seed);
  const name = seed.kind === 'movie' ? `${seed.title} (${seed.year})` : seed.title;
  return {
    id: seed.id,
    titleKind: seed.kind,
    titleId: seed.titleId,
    title: name,
    year: seed.year,
    language: seed.language,
    score,
    factors,
    estimate: {
      cueCount: seed.cues,
      costUsd: seed.costUsd,
      lowUsd: seed.costUsd === null ? null : round(seed.costUsd * 0.7),
      highUsd: seed.costUsd === null ? null : round(seed.costUsd * 1.5),
      durationSeconds: seed.seconds,
      sourceKind: seed.sourceKind,
    },
    posterUrl: `/mediacover/${seed.kind}/${seed.titleId}/poster`,
    flags: flags({ learningLanguage: seed.language, audioLanguages: [seed.language], ...seed.flags }),
  };
}

const SEEDS: Seed[] = [
  { id: 1, kind: 'movie', titleId: 11, title: 'La Boulangère de Minuit', year: 2022, language: 'fr', rank: 1, source: 'text', costUsd: 0.44, rating: 7.9, votes: 18_240, audio: 'match', cues: 1320, seconds: 660, sourceKind: 'embedded' },
  { id: 2, kind: 'series', titleId: 21, title: 'Les Escargots de Minuit', year: 2020, language: 'fr', rank: 1, source: 'hybrid', costUsd: 2.86, rating: 7.6, votes: 4_210, audio: 'match', cues: 8400, seconds: 9180, sourceKind: 'hybrid', flags: { textTrack: 'none', needsWhisper: true, fileCounts: { none: 12, queued: 0, running: 0, generated: 4, out_of_date: 0, failed: 0 } } },
  { id: 3, kind: 'movie', titleId: 12, title: 'Le Phare des Oubliés', year: 2018, language: 'fr', rank: 1, source: 'text', costUsd: 0.39, rating: 6.8, votes: 2_950, audio: 'match', cues: 1180, seconds: 590, sourceKind: 'sidecar', flags: { generation: 'out_of_date', lastGeneratedAt: '2025-11-02T18:30:00Z' } },
  { id: 4, kind: 'movie', titleId: 13, title: 'Kumo no Ressha', year: 2019, language: 'ja', rank: 2, source: 'whisper', costUsd: 0.71, rating: 7.2, votes: 9_870, audio: 'match', cues: 1610, seconds: 2240, sourceKind: 'whisper', flags: { textTrack: 'forced_only', needsWhisper: true } },
  { id: 5, kind: 'series', titleId: 22, title: 'Tokyo Bento Club', year: 2021, language: 'ja', rank: 2, source: 'whisper', costUsd: 1.92, rating: 8.1, votes: 1_260, audio: 'untagged', cues: 4800, seconds: 6420, sourceKind: 'whisper', flags: { textTrack: 'unknown', audioLanguages: [], fileCounts: { none: 10, queued: 0, running: 0, generated: 0, out_of_date: 0, failed: 0 } } },
  { id: 6, kind: 'movie', titleId: 14, title: "L'Horloger de Lyon", year: 2021, language: 'fr', rank: 1, source: 'ocr', costUsd: 0.36, rating: 6.1, votes: 640, audio: 'match', cues: 1090, seconds: 545, sourceKind: 'ocr', flags: { textTrack: 'image_only', needsWhisper: true } },
  { id: 7, kind: 'movie', titleId: 15, title: 'Hoshi to Kitsune', year: 2023, language: 'ja', rank: null, source: 'whisper', costUsd: 0.58, rating: 6.4, votes: 3_300, audio: 'match', cues: 1420, seconds: 2010, sourceKind: 'whisper', flags: { foreign: false, textTrack: 'none', needsWhisper: true, audioLanguages: ['en', 'ja'] } },
  { id: 8, kind: 'movie', titleId: 16, title: 'Le Jardin Suspendu', year: 2017, language: 'fr', rank: 1, source: 'text', costUsd: null, rating: null, votes: null, audio: 'match', cues: 1250, seconds: 625, sourceKind: 'embedded' },
];

/** Recommendations, best first (what `GET /recommendations` returns without filters). */
export function recommendations(): Recommendation[] {
  return SEEDS.map(recommendation).sort((a, b) => b.score - a.score || a.id - b.id);
}

export function libraryConnections(): ConnectionResource[] {
  const at = '2025-12-01T10:00:00Z';
  return [
    { id: 1, kind: 'radarr', category: 'library', name: 'Radarr', enabled: true, config: { baseUrl: 'http://radarr.lan:7878' }, createdAt: at, updatedAt: at },
    { id: 2, kind: 'sonarr', category: 'library', name: 'Sonarr', enabled: true, config: { baseUrl: 'http://sonarr.lan:8989' }, createdAt: at, updatedAt: at },
  ];
}

export function refreshTask(): TaskResource {
  return {
    name: 'recommendations_refresh',
    title: 'Refresh recommendations',
    jobType: 'recommendations_refresh',
    intervalMinutes: 720,
    enabled: true,
    lastStartedAt: '2026-01-15T09:12:00Z',
    lastFinishedAt: '2026-01-15T09:12:04Z',
    lastDurationMs: 4100,
    lastStatus: 'completed',
    nextRunAt: '2026-01-15T21:12:00Z',
    running: false,
  };
}

export function rules(): RuleResource[] {
  const at = '2025-12-10T08:00:00Z';
  const base = { connectionIds: [], languages: [], tags: [], qualityProfiles: [], layout: null, maxCostUsdPerItem: null, createdAt: at, updatedAt: at };
  return [
    { ...base, id: 1, name: 'French imports', enabled: true, onImport: true, scheduled: false, kinds: ['movie', 'series'], languages: ['fr'], tags: ['learn'], episodeScope: 'new_only', maxCostUsdPerItem: 1.5, maxItemsPerRun: 20, lastRunAt: '2026-01-15T07:40:00Z' },
    { ...base, id: 2, name: 'Japanese anime, latest season', enabled: true, onImport: false, scheduled: true, kinds: ['series'], connectionIds: [2], languages: ['ja'], qualityProfiles: ['HD-1080p'], episodeScope: 'latest_season', layout: 'column', maxItemsPerRun: 10, lastRunAt: '2026-01-14T03:00:00Z' },
    { ...base, id: 3, name: 'Weekend films', enabled: false, onImport: false, scheduled: true, kinds: ['movie'], episodeScope: 'all', layout: 'both', maxCostUsdPerItem: 0.75, maxItemsPerRun: 5, lastRunAt: null },
  ];
}

export function rulePreview(): RulePreview {
  const titles = ['La Boulangère de Minuit (2022)', 'Le Phare des Oubliés (2018)', 'Les Escargots de Minuit S01E05 · Le Phare', 'Les Escargots de Minuit S01E06 · La Marée'];
  return {
    matches: titles.map((title, i) => ({
      videoPath: `/media/invented/${i + 1}.mkv`,
      mediaFileId: 100 + i,
      titleKind: title.includes(' S01E') ? 'episode' : 'movie',
      titleId: 200 + i,
      title,
      language: 'fr',
      layout: null,
    })),
    totalMatches: 4,
    estimatedCostUsd: 2.41,
  };
}

export function estimateFor(items: Recommendation[]): EstimateResponse {
  const rows = items.map((r) => ({ videoPath: `/media/invented/${r.titleId}.mkv`, title: r.title, estimate: r.estimate }));
  const unknown = rows.some((r) => r.estimate.costUsd === null);
  return {
    items: rows,
    totalCostUsd: unknown ? null : round(rows.reduce((sum, r) => sum + (r.estimate.costUsd ?? 0), 0)),
    totalSeconds: rows.reduce((sum, r) => sum + r.estimate.durationSeconds, 0),
  };
}

/** Manual add: about 1,300 cues and $0.42 per picked file. */
export function estimateForPaths(paths: string[]): EstimateResponse {
  const estimate = { cueCount: 1300, costUsd: 0.42, lowUsd: 0.29, highUsd: 0.63, durationSeconds: 650, sourceKind: 'embedded' as const };
  return {
    items: paths.map((videoPath) => ({ videoPath, title: videoPath.slice(videoPath.lastIndexOf('/') + 1), estimate })),
    totalCostUsd: round(0.42 * paths.length),
    totalSeconds: 650 * paths.length,
  };
}

export function costSummary(): CostSummary {
  return { todayUsd: 1.2, monthUsd: 23.4, totalUsd: 88.1, dailyLimitUsd: 25, monthlyLimitUsd: 200, jobLimitUsd: JOB_LIMIT, byModel: [], unknownPriceCalls: 0 };
}

export function searchResults(): SearchResult[] {
  return [
    { kind: 'movie', id: 11, title: 'La Boulangère de Minuit', year: 2022, posterUrl: '/mediacover/movie/11/poster' },
    { kind: 'series', id: 21, title: 'Les Escargots de Minuit', year: 2020, posterUrl: '/mediacover/series/21/poster' },
    { kind: 'movie', id: 17, title: 'La Minute de Silence', year: 2016, posterUrl: null },
  ];
}

/** An invented folder tree: roots, then /media/films with three video files. */
export function listing(path: string): FilesystemListing {
  if (!path) {
    return {
      path: null,
      parent: null,
      entries: [
        { name: 'media', path: '/media', type: 'directory', size: null },
        { name: 'config', path: '/config', type: 'directory', size: null },
      ],
    };
  }
  if (path === '/media') {
    return {
      path,
      parent: '',
      entries: [
        { name: 'films', path: '/media/films', type: 'directory', size: null },
        { name: 'series', path: '/media/series', type: 'directory', size: null },
      ],
    };
  }
  const file = (name: string, size: number) => ({ name, path: `${path}/${name}`, type: 'video' as const, size });
  return {
    path,
    parent: path.slice(0, path.lastIndexOf('/')) || '',
    entries: [
      { name: 'Extras', path: `${path}/Extras`, type: 'directory', size: null },
      file('La Boulangère de Minuit (2022).mkv', 4_294_967_296),
      file('Le Jardin Suspendu (2017).mkv', 3_221_225_472),
      file('Une Lettre pour Odile (2015).mp4', 1_610_612_736),
    ],
  };
}

/** Title of each poster id, for the generated artwork. */
export function posterTitles(): Record<string, string> {
  const titles: Record<string, string> = {};
  for (const seed of SEEDS) titles[`${seed.kind}/${seed.titleId}`] = seed.title;
  titles['movie/17'] = 'La Minute de Silence';
  return titles;
}
