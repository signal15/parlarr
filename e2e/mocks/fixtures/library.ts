import type { components } from '../../../frontend/src/api/schema';

/**
 * Typed factories for the Library screens (03-ui.md §13.1). Every title, path and number is
 * invented (D18); posters are generated (`posters.ts`). Flags follow 02-contracts.md §12, so the
 * lists show each `TextTrackStatus` and `GenerationStatus` value.
 */
type Schemas = components['schemas'];
export type MovieResource = Schemas['MovieResource'];
export type SeriesResource = Schemas['SeriesResource'];
export type TitleResource = MovieResource | SeriesResource;
export type ConnectionResource = Schemas['ConnectionResource'];
export type SearchResult = Schemas['SearchResult'];

export interface Flags {
  foreign: boolean;
  learningLanguage: string | null;
  audioLanguages: string[];
  textTrack: 'full' | 'forced_only' | 'image_only' | 'none' | 'unknown';
  needsWhisper: boolean;
  generation: 'none' | 'queued' | 'running' | 'generated' | 'out_of_date' | 'failed';
  lastGeneratedAt: string | null;
  blocklisted: boolean;
  fileCounts: Record<string, number> | null;
}

export function flags(overrides: Partial<Flags> = {}): Flags {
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

const sortTitle = (title: string) => title.toLowerCase().replace(/^(the|le|la|les|el|der|die) /, '');

function base(id: number, title: string, year: number, language: string, kind: 'movies' | 'series') {
  return {
    id,
    connectionId: kind === 'movies' ? 1 : 2,
    arrId: 100 + id,
    title,
    sortTitle: sortTitle(title),
    year,
    originalLanguage: language,
    effectiveLanguage: language,
    monitored: true,
    status: kind === 'movies' ? 'released' : 'continuing',
    genres: ['Drama', 'Comedy'],
    rating: 7.4,
    votes: 1840,
    tags: ['learn'],
    qualityProfile: 'HD-1080p',
    overview: `An invented ${kind === 'movies' ? 'film' : 'series'} made up for Parlarr's screenshots: ${title} follows two neighbours who trade recipes, arguments and, eventually, a very old bicycle.`,
    posterUrl: `/mediacover/${kind === 'movies' ? 'movie' : 'series'}/${id}/poster`,
    fanartUrl: `/mediacover/${kind === 'movies' ? 'movie' : 'series'}/${id}/fanart`,
    path: `/media/${kind}/${title} (${year})`,
    languageOverride: null,
    layoutOverride: null,
    sourcePriorityOverride: null,
  };
}

export function movie(id: number, title: string, year: number, language: string, overrides: Partial<MovieResource> = {}): MovieResource {
  const b = base(id, title, year, language, 'movies');
  return {
    ...b,
    studio: 'Studio Imaginaire',
    popularity: 12.5,
    hasFile: true,
    file: {
      id: 500 + id,
      path: `${b.path}/${title} (${year}).mkv`,
      size: 2_254_857_830,
      quality: 'Bluray-1080p',
      audioLanguages: [language],
      subtitleLanguages: [language, 'en'],
      runtimeMs: 6_120_000,
    },
    ...overrides,
  };
}

export function series(id: number, title: string, year: number, language: string, overrides: Partial<SeriesResource> = {}): SeriesResource {
  return { ...base(id, title, year, language, 'series'), network: 'Canal Inventé', seasonCount: 2, episodeFileCount: 16, ...overrides };
}

const day = (d: number) => `2026-01-${String(d).padStart(2, '0')}T09:30:00Z`;

/** Twelve invented films: every text-track and generation status appears at least once. */
export function movies(): MovieResource[] {
  return [
    movie(1, 'Le Voyage de Mireille', 2021, 'fr', { flags: { ...flags({ generation: 'generated', lastGeneratedAt: day(12) }) }, layoutOverride: 'column' }),
    movie(2, 'Marée Basse à Saint-Ouen', 2019, 'fr', { flags: { ...flags({ textTrack: 'forced_only', needsWhisper: true }) } }),
    movie(3, 'El Jardín de las Horas Lentas', 2022, 'es', { flags: { ...flags({ learningLanguage: 'es', audioLanguages: ['es'], generation: 'running' }) } }),
    movie(4, 'Kanazawa no Ame', 2020, 'ja', { flags: { ...flags({ learningLanguage: 'ja', audioLanguages: ['ja'], textTrack: 'image_only', needsWhisper: true, generation: 'queued' }) } }),
    movie(5, 'Les Chaussettes de Clémence', 2022, 'fr', { flags: { ...flags({ generation: 'out_of_date', lastGeneratedAt: day(2) }) } }),
    movie(6, 'Der Kleine Uhrmacher', 2019, 'de', { flags: { ...flags({ learningLanguage: null, audioLanguages: ['de'], textTrack: 'none', needsWhisper: true, generation: 'failed' }) } }),
    movie(7, 'The Quiet Lighthouse', 2020, 'en', { flags: { ...flags({ foreign: false, learningLanguage: null, audioLanguages: ['en'], textTrack: 'unknown' }) } }),
    movie(8, 'Belaya Lodka', 2018, 'ru', { flags: { ...flags({ learningLanguage: null, audioLanguages: ['ru'], blocklisted: true }) }, monitored: false }),
    movie(9, 'La Bicyclette Rouge', 2023, 'fr', { flags: { ...flags({ generation: 'generated', lastGeneratedAt: day(14) }) }, languageOverride: 'fr', effectiveLanguage: 'fr' }),
    movie(10, 'Un Été à Pontivy', 2017, 'fr', { flags: { ...flags() }, hasFile: false, file: null }),
    movie(11, 'O Último Bonde', 2021, 'pt', { flags: { ...flags({ learningLanguage: null, audioLanguages: ['pt'], textTrack: 'full' }) } }),
    movie(12, 'Il Pane del Lunedì', 2024, 'it', { flags: { ...flags({ learningLanguage: null, audioLanguages: ['it'], generation: 'generated', lastGeneratedAt: day(10) }) }, posterUrl: null }),
  ];
}

export function seriesList(): SeriesResource[] {
  return [
    series(21, 'Rue des Cerisiers Bleus', 2023, 'fr', {
      flags: { ...flags({ generation: 'out_of_date', lastGeneratedAt: day(11), fileCounts: { generated: 9, out_of_date: 2, none: 5 } }) },
    }),
    series(22, 'Kanazawa Rain Diary', 2022, 'ja', {
      seasonCount: 1,
      episodeFileCount: 8,
      flags: { ...flags({ learningLanguage: 'ja', audioLanguages: ['ja'], textTrack: 'image_only', needsWhisper: true, generation: 'running', fileCounts: { running: 1, generated: 3, none: 4 } }) },
    }),
    series(23, 'Los Vecinos del Quinto', 2021, 'es', {
      seasonCount: 3,
      episodeFileCount: 30,
      flags: { ...flags({ learningLanguage: 'es', audioLanguages: ['es'], generation: 'generated', lastGeneratedAt: day(13), fileCounts: { generated: 30 } }) },
    }),
    series(24, 'Les Escargots de Minuit', 2023, 'fr', { seasonCount: 1, episodeFileCount: 6, flags: { ...flags({ textTrack: 'forced_only', needsWhisper: true, fileCounts: { none: 6 } }) } }),
    series(25, 'Nachtzug nach Görlitz', 2020, 'de', { seasonCount: 2, episodeFileCount: 12, network: null, flags: { ...flags({ learningLanguage: null, audioLanguages: ['de'], textTrack: 'none', generation: 'failed', fileCounts: { failed: 1, none: 11 } }) } }),
  ];
}

export function connections(): ConnectionResource[] {
  const at = '2026-01-10T10:00:00Z';
  return [
    { id: 1, kind: 'radarr', category: 'library', name: 'Radarr', enabled: true, config: { baseUrl: 'http://radarr.lan:7878' }, createdAt: at, updatedAt: at },
    { id: 2, kind: 'sonarr', category: 'library', name: 'Sonarr', enabled: true, config: { baseUrl: 'http://sonarr.lan:8989' }, createdAt: at, updatedAt: at },
  ];
}
