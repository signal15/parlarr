import { notifications } from '@mantine/notifications';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { useTranslation } from 'react-i18next';
import { api } from '../../api/client';
import { keys } from '../../api/keys';
import type { components } from '../../api/schema';
import type { Page } from '../../api/shell-types';
import { errorMessage } from '../../lib/errors';
import { resourceOf, type Kind, type TitleOverridesUpdate } from '../library/data';

type Schemas = components['schemas'];
export type MovieDetail = Schemas['MovieDetail'];
export type SeriesDetail = Schemas['SeriesDetail'];
export type MediaFileDetail = Schemas['MediaFileDetail'];
export type EpisodeResource = Schemas['EpisodeResource'];
export type SeasonResource = Schemas['SeasonResource'];
export type TrackVerdict = Schemas['TrackVerdict'];
export type TrackRef = Schemas['TrackRef'];
export type TrackInfo = Schemas['TrackInfo'];
export type SidecarInfo = Schemas['SidecarInfo'];
export type SourcePlan = Schemas['SourcePlan'];
export type SourceChoice = Schemas['SourceChoice'];
export type GeneratedFileResource = Schemas['GeneratedFileResource'];
export type CueSetResource = Schemas['CueSetResource'];
export type JobSummary = Schemas['JobSummary'];
export type OutputsDeleteResult = Schemas['OutputsDeleteResult'];

export const ACTIVE = ['queued', 'running', 'paused'];

export function useMovie(id: number) {
  return useQuery({ queryKey: keys.movie(id), queryFn: ({ signal }) => api.get<MovieDetail>(`/movies/${id}`, undefined, signal) });
}

export function useSeries(id: number) {
  return useQuery({ queryKey: keys.series(id), queryFn: ({ signal }) => api.get<SeriesDetail>(`/series/${id}`, undefined, signal) });
}

export function useMediaFile(id: number | null) {
  return useQuery({
    queryKey: keys.mediaFile(id ?? 0),
    queryFn: ({ signal }) => api.get<MediaFileDetail>(`/mediafiles/${id}`, undefined, signal),
    enabled: id !== null,
  });
}

/** Finished jobs of these files (`GET /history?videoPath=…`, first 50 paths). */
export function useFileHistory(paths: string[]) {
  const videoPath = paths.slice(0, 50);
  return useQuery({
    queryKey: keys.history({ videoPath, pageSize: 50 }),
    queryFn: ({ signal }) => api.get<Page<JobSummary>>('/history', { videoPath, pageSize: 50 }, signal),
    enabled: videoPath.length > 0,
  });
}

/** Refreshes everything a title page shows. */
function useInvalidateTitle() {
  const queryClient = useQueryClient();
  return () => {
    for (const key of ['movies', 'series', 'mediafiles', 'outputs', 'cuesets']) void queryClient.invalidateQueries({ queryKey: [key] });
  };
}

function useNotifyError() {
  const { t } = useTranslation();
  return (error: unknown) => notifications.show({ color: 'red', message: errorMessage(error, t), autoClose: false });
}

/** `PUT /movies/{id}` or `PUT /series/{id}` (03-ui.md §5.4 Edit overrides, Change layout). */
export function useUpdateOverrides(kind: Kind, id: number) {
  const invalidate = useInvalidateTitle();
  const onError = useNotifyError();
  return useMutation({
    mutationFn: (body: TitleOverridesUpdate) => api.put(`/${resourceOf(kind)}/${id}`, body),
    onSuccess: invalidate,
    onError,
  });
}

/** `GET /probe?refresh=true`, then the file detail shows the new tracks and plan. */
export function useReprobe() {
  const { t } = useTranslation();
  const invalidate = useInvalidateTitle();
  const onError = useNotifyError();
  return useMutation({
    mutationFn: (videoPath: string) => api.get('/probe', { videoPath, refresh: true }),
    onSuccess: () => {
      invalidate();
      notifications.show({ message: t('title:toast.probed') });
    },
    onError,
  });
}

/** `POST /cuesets/{id}/render` for each current cue set (Change layout, D-U9). */
export function useRerender() {
  const { t } = useTranslation();
  const queryClient = useQueryClient();
  const onError = useNotifyError();
  return useMutation({
    mutationFn: ({ cueSetIds, layout }: { cueSetIds: number[]; layout: string | null }) =>
      Promise.all(cueSetIds.map((id) => api.post<Schemas['JobRef']>(`/cuesets/${id}/render`, { layout }))),
    onSuccess: (refs) => {
      void queryClient.invalidateQueries({ queryKey: ['queue'] });
      void queryClient.invalidateQueries({ queryKey: ['mediafiles'] });
      notifications.show({ message: t('title:toast.rerenderQueued', { count: refs.length }) });
    },
    onError,
  });
}

export function useDeleteOutputs() {
  const { t } = useTranslation();
  const invalidate = useInvalidateTitle();
  const onError = useNotifyError();
  return useMutation({
    mutationFn: (ids: number[]) =>
      ids.length === 1
        ? api.delete<OutputsDeleteResult>(`/outputs/${ids[0]}`)
        : api.post<OutputsDeleteResult>('/outputs/delete', { ids }),
    onSuccess: ({ deleted, keptModified }) => {
      invalidate();
      const kept = keptModified.length;
      notifications.show({
        message: !kept
          ? t('title:toast.deleted', { count: deleted.length })
          : deleted.length
            ? t('title:toast.deletedKept', { count: deleted.length, kept })
            : t('title:toast.kept', { count: kept }),
      });
    },
    onError,
  });
}
