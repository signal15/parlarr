import type { components } from '../../../frontend/src/api/schema';
import { job } from './activity';
import { movies, seriesList } from './library';

/**
 * Typed factories for title detail (03-ui.md §5.4, §5.5). Invented titles, paths and tracks (D18).
 * The movie's French "Forced" track is rejected with its reasons (spec lesson 1), the full French
 * track is the primary source, and a sidecar is a fallback.
 */
type Schemas = components['schemas'];
export type MovieDetail = Schemas['MovieDetail'];
export type SeriesDetail = Schemas['SeriesDetail'];
export type MediaFileDetail = Schemas['MediaFileDetail'];
export type TrackInfo = Schemas['TrackInfo'];
export type TrackVerdict = Schemas['TrackVerdict'];
export type EpisodeResource = Schemas['EpisodeResource'];

const at = (d: number, hh = 10) => `2026-01-${String(d).padStart(2, '0')}T${String(hh).padStart(2, '0')}:00:00Z`;

export function movieDetail(): MovieDetail {
  const m = movies()[0];
  return { ...m, jobs: [], costUsd: 1.37 };
}

function track(index: number, kind: TrackInfo['kind'], codec: string, language: string | null, title: string | null, extra: Partial<TrackInfo> = {}): TrackInfo {
  return {
    index,
    kind,
    codec,
    language,
    rawLanguage: language,
    title,
    forced: false,
    default: false,
    hearingImpaired: false,
    isText: kind === 'subtitle',
    isImage: false,
    ...extra,
  };
}

function verdict(ref: TrackVerdict['ref'], label: string, accepted: boolean, reasons: TrackVerdict['reasons'] = [], extra: Partial<TrackVerdict> = {}): TrackVerdict {
  return { ref, language: 'fr', accepted, usableAs: accepted ? 'text' : 'none', reasons, cueCount: null, referenceCueCount: null, languageShare: null, bilingual: false, label, provisional: false, ...extra };
}

export function mediaFileDetail(): MediaFileDetail {
  const m = movies()[0];
  const file = m.file;
  if (!file) throw new Error('fixture movie has a file');
  const sidecar = file.path.replace(/\.mkv$/, '.fr.srt');
  const verdicts: TrackVerdict[] = [
    verdict({ origin: 'embedded', streamIndex: 2 }, 'Embedded #2 · SubRip · French', true, [], { cueCount: 1412, referenceCueCount: 1398, languageShare: 0.97, provisional: true }),
    verdict({ origin: 'embedded', streamIndex: 3 }, 'Embedded #3 · SubRip · French (forced)', false, [
      { code: 'forced_flag', message: 'Marked as forced in the file', params: {} },
      { code: 'title_keyword', message: 'Title contains "Forced"', params: { keyword: 'Forced' } },
      { code: 'low_cue_ratio', message: 'Only 254 cues against 1398 in the reference track (ratio 0.18, at least 0.6 needed)', params: { cues: 254, referenceCues: 1398, ratio: 0.18, threshold: 0.6 } },
    ], { cueCount: 254, referenceCueCount: 1398, provisional: true }),
    verdict({ origin: 'embedded', streamIndex: 5 }, 'Embedded #5 · PGS · French', false, [
      { code: 'image_needs_ocr', message: 'Image-based subtitles (hdmv_pgs_subtitle) need OCR', params: {} },
      { code: 'ocr_unavailable', message: 'OCR for French is off or tesseract and its French data are not installed', params: {} },
    ]),
    verdict({ origin: 'sidecar', path: sidecar }, 'Sidecar · fr.srt', true, [], { cueCount: 1405, referenceCueCount: 1398, languageShare: 0.95 }),
  ];
  return {
    file,
    titleKind: 'movie',
    titleId: m.id,
    displayTitle: `${m.title} (${m.year})`,
    probe: {
      videoPath: file.path,
      size: file.size,
      mtimeNs: 1_736_900_000_000_000_000,
      durationMs: file.runtimeMs,
      formatName: 'matroska,webm',
      tracks: [
        track(0, 'video', 'hevc', null, null),
        track(1, 'audio', 'eac3', 'fr', 'Français 5.1', { default: true, channels: 6 }),
        track(2, 'subtitle', 'subrip', 'fr', 'Français', { cueCountHint: 1412 }),
        track(3, 'subtitle', 'subrip', 'fr', 'Forced', { forced: true, cueCountHint: 254 }),
        track(4, 'subtitle', 'subrip', 'en', 'English', { default: true, cueCountHint: 1398 }),
        track(5, 'subtitle', 'hdmv_pgs_subtitle', 'fr', 'PGS', { isText: false, isImage: true }),
      ],
      sidecars: [{ path: sidecar, format: 'srt', language: 'fr', forced: false, hearingImpaired: false, isText: true, isImage: false }],
    },
    verdicts: { fr: verdicts },
    plan: {
      language: 'fr',
      primary: { kind: 'embedded', ref: { origin: 'embedded', streamIndex: 2 }, label: 'Embedded #2 · SubRip · French' },
      reference: null,
      nativeReference: { origin: 'embedded', streamIndex: 4 },
      audioStreamIndex: 1,
      fallbacks: [
        { kind: 'sidecar', ref: { origin: 'sidecar', path: sidecar }, label: 'Sidecar · fr.srt' },
        { kind: 'whisper', ref: null, label: 'Whisper (remote)' },
      ],
      skipped: [
        { kind: 'hybrid', reason: 'disabled' },
        { kind: 'bazarr', reason: 'no Bazarr connection' },
        { kind: 'ocr', reason: 'disabled' },
      ],
      verdicts,
    },
    outputs: [
      {
        id: 41,
        path: file.path.replace(/\.mkv$/, '.fr.learn.ass'),
        videoPath: file.path,
        language: 'fr',
        kind: 'ass',
        layout: 'inline',
        size: 912_384,
        sha256: 'a'.repeat(64),
        status: 'ok',
        jobId: 77,
        cueSetId: 12,
        createdAt: at(12),
        updatedAt: at(12),
      },
      {
        id: 42,
        path: file.path.replace(/\.mkv$/, '.fr.learn.srt'),
        videoPath: file.path,
        language: 'fr',
        kind: 'srt',
        layout: null,
        size: 204_118,
        sha256: 'b'.repeat(64),
        status: 'modified',
        jobId: 77,
        cueSetId: 12,
        createdAt: at(12),
        updatedAt: at(13),
      },
    ],
    cueSets: [
      { id: 12, videoPath: file.path, language: 'fr', jobId: 77, sourceKind: 'embedded', sourceDetail: {}, cueCount: 1398, flaggedCount: 23, editedCount: 0, isCurrent: true, createdAt: at(12), editedAt: null, renderedAt: at(12) },
      { id: 9, videoPath: file.path, language: 'fr', jobId: 61, sourceKind: 'whisper', sourceDetail: {}, cueCount: 1311, flaggedCount: 0, editedCount: 0, isCurrent: false, createdAt: at(4), editedAt: null, renderedAt: at(4) },
    ],
    jobs: [
      job({ id: 77, title: `${m.title} (${m.year})`, videoPath: file.path, status: 'completed', costUsd: 1.21, createdAt: at(12, 9), startedAt: at(12, 9), finishedAt: at(12) }),
      job({ id: 61, title: `${m.title} (${m.year})`, videoPath: file.path, status: 'failed', errorCode: 'source_unavailable', errorMessage: 'No source is available: embedded: no accepted track; whisper: transcription is not configured', costUsd: 0.16, createdAt: at(4, 8), startedAt: at(4, 8), finishedAt: at(4, 9) }),
    ],
    costUsd: 1.37,
  };
}

/** The file detail before any probe (Tracks and Source chain offer Re-probe). */
export function unprobedFileDetail(): MediaFileDetail {
  return { ...mediaFileDetail(), probe: null, verdicts: {}, plan: null, outputs: [], cueSets: [], jobs: [], costUsd: 0 };
}

export function seriesDetail(): SeriesDetail {
  const s = seriesList()[0];
  const titles = ['La Boulangère', 'Le Facteur', 'Le Parapluie', 'La Fanfare', 'Le Marché', 'La Panne', 'Le Concours', 'La Fête'];
  const episodes: EpisodeResource[] = [1, 2].flatMap((season) =>
    titles.map((name, i) => {
      const number = i + 1;
      const hasFile = season === 1 || number <= 5;
      return {
        id: season * 100 + number,
        seasonNumber: season,
        episodeNumber: number,
        title: name,
        airDateUtc: `202${season + 2}-0${Math.min(number, 9)}-1${season}T20:00:00Z`,
        monitored: true,
        file: hasFile
          ? {
              id: 700 + season * 10 + number,
              path: `/media/series/${s.title}/Season 0${season}/${s.title} - S0${season}E0${number}.mkv`,
              size: 734_003_200,
              quality: 'WEBDL-1080p',
              audioLanguages: ['fr'],
              subtitleLanguages: ['fr'],
              runtimeMs: 1_560_000,
            }
          : null,
        generation: !hasFile ? null : season === 1 ? (number <= 2 ? 'out_of_date' : 'generated') : number === 1 ? 'running' : 'none',
        // S02E03 has only a forced French track (#134: forced-only shows per episode).
        textTrack: !hasFile ? null : season === 2 && number === 3 ? 'forced_only' : 'full',
      };
    }),
  );
  return {
    ...s,
    seasons: [
      { seasonNumber: 1, monitored: true, episodeCount: 8, fileCount: 8, generatedCount: 8 },
      { seasonNumber: 2, monitored: true, episodeCount: 8, fileCount: 5, generatedCount: 0 },
    ],
    episodes,
    costUsd: 9.84,
  };
}

/** The file detail of S02E01, generating right now (the live progress strip). */
export function episodeFileDetail(): MediaFileDetail {
  const series = seriesDetail();
  const episode = series.episodes.find((e) => e.seasonNumber === 2 && e.episodeNumber === 1);
  if (!episode?.file) throw new Error('fixture episode has a file');
  const base = mediaFileDetail();
  if (!base.probe || !base.plan) throw new Error('fixture file is probed');
  // The episode has no subtitle file next to it: only the embedded tracks.
  const verdicts = (base.verdicts.fr ?? []).filter((v) => v.ref.origin !== 'sidecar');
  return {
    ...base,
    probe: { ...base.probe, videoPath: episode.file.path, size: episode.file.size, sidecars: [] },
    verdicts: { fr: verdicts },
    plan: { ...base.plan, fallbacks: base.plan.fallbacks.filter((f) => f.kind !== 'sidecar'), verdicts },
    file: episode.file,
    titleKind: 'episode',
    titleId: episode.id,
    displayTitle: `${series.title} S02E01 · ${episode.title}`,
    outputs: [],
    cueSets: [],
    jobs: [
      job({
        id: 120,
        title: `${series.title} S02E01 · ${episode.title}`,
        videoPath: episode.file.path,
        status: 'running',
        currentStage: 'translate',
        progress: 0.46,
        progressMessage: 'batch 4/9',
        etaSeconds: 420,
        costUsd: 0.31,
        createdAt: at(15, 11),
        startedAt: at(15, 11),
      }),
      job({
        id: 104,
        title: `${series.title} S02E01 · ${episode.title}`,
        videoPath: episode.file.path,
        status: 'cancelled',
        currentStage: 'transcribe',
        progress: 0.12,
        costUsd: 0,
        createdAt: at(14, 18),
        startedAt: at(14, 18),
        finishedAt: at(14, 19),
      }),
    ],
    costUsd: 0.31,
  };
}
