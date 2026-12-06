import { movie, series } from '../library/testing';
import type { EpisodeResource, MediaFileDetail, MovieDetail, SeriesDetail, TrackVerdict } from './data';

/** Invented title-detail data (D18). The forced French track is rejected (spec lesson 1). */
const FILE = movie().file as NonNullable<ReturnType<typeof movie>['file']>;
const SIDECAR = FILE.path.replace(/\.mkv$/, '.fr.srt');

export const movieDetail = (overrides: Partial<MovieDetail> = {}): MovieDetail => ({ ...movie(), jobs: [], costUsd: 0.5, ...overrides });

const verdict = (ref: TrackVerdict['ref'], label: string, accepted: boolean, reasons: TrackVerdict['reasons'] = [], provisional = false): TrackVerdict => ({
  ref,
  language: 'fr',
  accepted,
  usableAs: accepted ? 'text' : 'none',
  reasons,
  cueCount: accepted ? 410 : 61,
  referenceCueCount: 400,
  languageShare: accepted ? 0.96 : null,
  bilingual: false,
  label,
  provisional,
});

/** The embedded French tracks are judged on their metadata only (their cues are not read). */
export const VERDICTS: TrackVerdict[] = [
  verdict({ origin: 'embedded', streamIndex: 2 }, 'Embedded #2 · SubRip · French', true, [], true),
  verdict({ origin: 'embedded', streamIndex: 3 }, 'Embedded #3 · SubRip · French (forced)', false, [
    { code: 'forced_flag', message: 'Marked as forced in the file', params: {} },
    { code: 'low_cue_ratio', message: 'Only 61 cues against 400 in the reference track', params: { cues: 61, referenceCues: 400 } },
  ], true),
  verdict({ origin: 'sidecar', path: SIDECAR }, 'Sidecar · fr.srt', true),
];

const track = (index: number, kind: 'video' | 'audio' | 'subtitle', language: string | null, title: string | null, extra = {}) => ({
  index,
  kind,
  codec: kind === 'audio' ? 'aac' : 'subrip',
  language,
  rawLanguage: language,
  title,
  forced: false,
  default: false,
  hearingImpaired: false,
  isText: kind === 'subtitle',
  isImage: false,
  ...extra,
});

export function fileDetail(overrides: Partial<MediaFileDetail> = {}): MediaFileDetail {
  return {
    file: FILE,
    titleKind: 'movie',
    titleId: 1,
    displayTitle: 'Invented Film 1 (2021)',
    probe: {
      videoPath: FILE.path,
      size: FILE.size,
      mtimeNs: 1,
      durationMs: FILE.runtimeMs,
      formatName: 'matroska',
      tracks: [
        track(0, 'video', null, null),
        track(1, 'audio', 'fr', null, { default: true }),
        track(2, 'subtitle', 'fr', 'Français'),
        track(3, 'subtitle', 'fr', 'Forced', { forced: true }),
        track(4, 'subtitle', 'en', 'English', { hearingImpaired: true }),
      ],
      sidecars: [{ path: SIDECAR, format: 'srt', language: 'fr', forced: false, hearingImpaired: false, isText: true, isImage: false }],
    },
    verdicts: { fr: VERDICTS },
    plan: {
      language: 'fr',
      primary: { kind: 'embedded', ref: { origin: 'embedded', streamIndex: 2 }, label: 'Embedded #2 · SubRip · French' },
      reference: null,
      nativeReference: { origin: 'embedded', streamIndex: 4 },
      audioStreamIndex: 1,
      fallbacks: [{ kind: 'sidecar', ref: { origin: 'sidecar', path: SIDECAR }, label: 'Sidecar · fr.srt' }],
      skipped: [{ kind: 'bazarr', reason: 'no Bazarr connection' }],
      verdicts: VERDICTS,
    },
    outputs: [
      {
        id: 41,
        path: FILE.path.replace(/\.mkv$/, '.fr.learn.ass'),
        videoPath: FILE.path,
        language: 'fr',
        kind: 'ass',
        layout: 'inline',
        size: 900_000,
        sha256: 'a'.repeat(64),
        status: 'ok',
        jobId: 7,
        cueSetId: 12,
        createdAt: '2026-01-12T10:00:00Z',
        updatedAt: '2026-01-12T10:00:00Z',
      },
      {
        id: 42,
        path: FILE.path.replace(/\.mkv$/, '.fr.learn.srt'),
        videoPath: FILE.path,
        language: 'fr',
        kind: 'srt',
        layout: null,
        size: 200_000,
        sha256: 'b'.repeat(64),
        status: 'modified',
        jobId: 7,
        cueSetId: 12,
        createdAt: '2026-01-12T10:00:00Z',
        updatedAt: '2026-01-13T10:00:00Z',
      },
    ],
    cueSets: [
      { id: 12, videoPath: FILE.path, language: 'fr', jobId: 7, sourceKind: 'embedded', sourceDetail: {}, cueCount: 400, flaggedCount: 9, editedCount: 0, isCurrent: true, createdAt: '2026-01-12T10:00:00Z', editedAt: null, renderedAt: null },
    ],
    jobs: [
      {
        id: 7, type: 'generate', lane: 'media', status: 'running', priority: 0, title: 'Invented Film 1 (2021)', videoPath: FILE.path, language: 'fr',
        requestedBy: 'ui', attempt: 1, maxAttempts: 3, currentStage: 'translate', progress: 0.4, progressMessage: 'batch 3/8', etaSeconds: 300,
        pauseReason: null, errorCode: null, errorMessage: null, costUsd: 0.2, inputTokens: 0, outputTokens: 0, cachedTokens: 0,
        createdAt: '2026-01-15T11:00:00Z', startedAt: '2026-01-15T11:01:00Z', finishedAt: null, notBefore: null,
      },
    ],
    costUsd: 0.5,
    ...overrides,
  };
}

export function seriesDetail(): SeriesDetail {
  const episode = (season: number, number: number, file: boolean): EpisodeResource => ({
    id: season * 100 + number,
    seasonNumber: season,
    episodeNumber: number,
    title: `Episode ${season}-${number}`,
    airDateUtc: '2025-03-01T20:00:00Z',
    monitored: true,
    file: file ? { ...FILE, id: 700 + season * 10 + number, path: `/media/series/Show/S0${season}E0${number}.mkv` } : null,
    generation: file ? 'generated' : null,
    textTrack: file ? (season === 2 ? 'forced_only' : 'full') : null,
  });
  return {
    ...series({ id: 21, title: 'Invented Show 21' }),
    seasons: [
      { seasonNumber: 1, monitored: true, episodeCount: 2, fileCount: 2, generatedCount: 2 },
      { seasonNumber: 2, monitored: false, episodeCount: 2, fileCount: 1, generatedCount: 0 },
    ],
    episodes: [episode(1, 1, true), episode(1, 2, true), episode(2, 1, true), episode(2, 2, false)],
    costUsd: 3.5,
  };
}
