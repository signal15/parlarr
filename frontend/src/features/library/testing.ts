import type { ConnectionResource } from '../settings/types';
import type { MovieResource, SeriesResource, TitleFlags } from './data';

/** Invented titles for the Library and title tests (D18: no real titles, paths or artwork). */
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

export function movie(overrides: Partial<MovieResource> = {}): MovieResource {
  const id = overrides.id ?? 1;
  const title = overrides.title ?? `Invented Film ${id}`;
  return {
    id,
    connectionId: 1,
    arrId: 100 + id,
    title,
    sortTitle: title.toLowerCase(),
    year: 2021,
    originalLanguage: 'fr',
    effectiveLanguage: 'fr',
    monitored: true,
    status: 'released',
    genres: ['Drama'],
    rating: 7.1,
    votes: 900,
    tags: ['learn'],
    qualityProfile: 'HD-1080p',
    overview: 'Two invented neighbours argue about bread.',
    posterUrl: `/mediacover/movie/${id}/poster`,
    fanartUrl: `/mediacover/movie/${id}/fanart`,
    path: `/media/movies/${title}`,
    languageOverride: null,
    layoutOverride: null,
    sourcePriorityOverride: null,
    flags: null,
    studio: 'Studio Imaginaire',
    popularity: 10,
    hasFile: true,
    file: { id: 500 + id, path: `/media/movies/${title}/${title}.mkv`, size: 1_610_612_736, quality: 'Bluray-1080p', audioLanguages: ['fr'], subtitleLanguages: ['fr'], runtimeMs: 5_400_000 },
    ...overrides,
  };
}

export function series(overrides: Partial<SeriesResource> = {}): SeriesResource {
  const id = overrides.id ?? 21;
  const title = overrides.title ?? `Invented Show ${id}`;
  // eslint-disable-next-line @typescript-eslint/no-unused-vars -- drop the movie-only fields
  const { studio, popularity, hasFile, file, ...common } = movie({ id, title });
  return {
    ...common,
    path: `/media/series/${title}`,
    posterUrl: `/mediacover/series/${id}/poster`,
    fanartUrl: null,
    network: 'Canal Inventé',
    seasonCount: 2,
    episodeFileCount: 12,
    ...overrides,
  } as SeriesResource;
}

export function connection(kind: 'radarr' | 'sonarr', id = kind === 'radarr' ? 1 : 2): ConnectionResource {
  const at = '2026-01-10T10:00:00Z';
  return { id, kind, category: 'library', name: kind === 'radarr' ? 'Radarr' : 'Sonarr', enabled: true, config: {}, createdAt: at, updatedAt: at };
}

export const LANGUAGES = [
  { code: 'en', name: 'English', nativeName: 'English', iso639_2b: 'eng', iso639_3: 'eng', script: 'Latin', rtl: false, needsTransliteration: false },
  { code: 'es', name: 'Spanish', nativeName: 'español', iso639_2b: 'spa', iso639_3: 'spa', script: 'Latin', rtl: false, needsTransliteration: false },
  { code: 'fr', name: 'French', nativeName: 'français', iso639_2b: 'fre', iso639_3: 'fra', script: 'Latin', rtl: false, needsTransliteration: false },
];

export const listPage = <T,>(records: T[]) => ({ page: 1, pageSize: 50, totalRecords: records.length, records });
