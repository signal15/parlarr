import { notifications } from '@mantine/notifications';
import { keepPreviousData, useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { useTranslation } from 'react-i18next';
import { api, apiUrl, mediaUrl, type QueryParams } from '../../api/client';
import { keys } from '../../api/keys';
import type { components } from '../../api/schema';
import type { Page } from '../../api/shell-types';
import { errorMessage } from '../../lib/errors';

type Schemas = components['schemas'];
export type MovieResource = Schemas['MovieResource'];
export type SeriesResource = Schemas['SeriesResource'];
export type TitleResource = MovieResource | SeriesResource;
export type SearchResult = Schemas['SearchResult'];
export type TitleEditorRequest = Schemas['TitleEditorRequest'];
export type TitleOverridesUpdate = Schemas['TitleOverridesUpdate'];
export type LayoutMode = NonNullable<TitleOverridesUpdate['layoutOverride']>;
/** `TitleFlags` of 02-contracts.md §12, typed by the API schema since PR-17 fills it. */
export type TitleFlags = Schemas['TitleFlags'];
export type Kind = 'movie' | 'series';

export const LAYOUTS: LayoutMode[] = ['inline', 'column', 'both'];
export const TEXT_TRACKS: TitleFlags['textTrack'][] = ['full', 'forced_only', 'image_only', 'none', 'unknown'];
export const GENERATION: TitleFlags['generation'][] = ['none', 'queued', 'running', 'generated', 'out_of_date', 'failed'];

export const flagsOf = (title: TitleResource): TitleFlags | null => title.flags ?? null;

export const isMovie = (title: TitleResource): title is MovieResource => 'hasFile' in title;

/** `movies` / `series`: the REST resource and the route segment. */
export const resourceOf = (kind: Kind) => (kind === 'movie' ? 'movies' : 'series');

/** Poster/fanart proxy path (under /api/v1) → URL with `apikey` for `<img>` (D-U10). */
export const coverSrc = (path: string | null) => (path ? mediaUrl(path) : null);

/** Episodes Parlarr generated, from `flags.fileCounts` (PR-17); null before. */
export const generatedCount = (title: TitleResource) => flagsOf(title)?.fileCounts?.generated ?? null;

export function useTitleList(kind: Kind, params: QueryParams) {
  return useQuery({
    queryKey: kind === 'movie' ? keys.movies(params) : keys.seriesList(params),
    queryFn: ({ signal }) => api.get<Page<TitleResource>>(`/${resourceOf(kind)}`, params, signal),
    placeholderData: keepPreviousData,
  });
}

/**
 * Header search (03-ui.md §3.4), wired into `TopSearch`. Poster paths are made absolute here; the
 * search box appends the key itself.
 */
export async function searchLibrary(term: string, signal: AbortSignal): Promise<SearchResult[]> {
  const results = await api.get<SearchResult[]>('/library/search', { term, limit: 8 }, signal);
  return results.map((r) => ({ ...r, posterUrl: r.posterUrl ? apiUrl(r.posterUrl) : null }));
}

/** `PUT /{movies|series}/editor` (bulk overrides) with a result toast. */
export function useEditTitles(kind: Kind) {
  const { t } = useTranslation();
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (body: TitleEditorRequest) => api.put<TitleResource[]>(`/${resourceOf(kind)}/editor`, body),
    onSuccess: (rows) => {
      void queryClient.invalidateQueries({ queryKey: [resourceOf(kind)] });
      notifications.show({ message: t('library:bulk.updated', { count: rows.length }) });
    },
    onError: (error) => notifications.show({ color: 'red', message: errorMessage(error, t) }),
  });
}

/** `POST /library/sync` (incremental, or full). The header indicator and toast follow the events. */
export function useSyncLibrary() {
  const { t } = useTranslation();
  return useMutation({
    mutationFn: (full: boolean) => api.post('/library/sync', { full }),
    onSuccess: () => notifications.show({ message: t('library:sync.queued') }),
    onError: (error) => notifications.show({ color: 'red', message: errorMessage(error, t) }),
  });
}
