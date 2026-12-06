import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { api } from '../../api/client';
import { keys } from '../../api/keys';
import type { components } from '../../api/schema';
import type { Page } from '../../api/shell-types';
import type { CueResource, CueUpdate } from './edit';

type Schemas = components['schemas'];
export type CueSetResource = Schemas['CueSetResource'];
export type OutputStyle = Schemas['OutputStyleSettings'];
export type JobRef = Schemas['JobRef'];
export type CueFilter = 'review' | 'all';

export const PAGE_SIZE = 50;

export function useCueSet(id: number) {
  return useQuery({ queryKey: keys.cueSet(id), queryFn: ({ signal }) => api.get<CueSetResource>(`/cuesets/${id}`, undefined, signal) });
}

export function useCues(id: number, filter: CueFilter, page: number) {
  const params = { filter, page, pageSize: PAGE_SIZE };
  return useQuery({
    queryKey: keys.cues(id, params),
    queryFn: ({ signal }) => api.get<Page<CueResource>>(`/cuesets/${id}/cues`, params, signal),
  });
}

/** Palette and natural-line colour for the HTML preview (03-ui.md §5.6). */
export function useOutputStyle() {
  return useQuery({ queryKey: keys.settings('output_style'), queryFn: ({ signal }) => api.get<OutputStyle>('/settings/output_style', undefined, signal) });
}

/** `PUT /cuesets/{id}/cues/{index}`; the saved cue replaces the cached one in every cue list. */
export function useSaveCue(cueSetId: number) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: ({ index, update }: { index: number; update: CueUpdate }) => api.put<CueResource>(`/cuesets/${cueSetId}/cues/${index}`, update),
    onSuccess: (saved) => {
      queryClient.setQueriesData<Page<CueResource>>({ queryKey: ['cuesets', cueSetId, 'cues'] }, (page) =>
        page && { ...page, records: page.records.map((c) => (c.index === saved.index ? saved : c)) },
      );
      void queryClient.invalidateQueries({ queryKey: keys.cueSet(cueSetId), exact: true });
    },
  });
}

/** `POST /cuesets/{id}/render` (PR-16's endpoint): a render-only job from the stored cues. */
export function useRenderCueSet(cueSetId: number) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (layout: string | null) => api.post<JobRef>(`/cuesets/${cueSetId}/render`, { layout }),
    onSuccess: () => void queryClient.invalidateQueries({ queryKey: ['queue'] }),
  });
}
