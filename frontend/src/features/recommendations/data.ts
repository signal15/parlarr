import { notifications } from '@mantine/notifications';
import { keepPreviousData, useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { api, type QueryParams } from '../../api/client';
import { keys } from '../../api/keys';
import type { components } from '../../api/schema';
import i18n from '../../i18n';
import { trackJob } from '../activity/data';

type Schemas = components['schemas'];
export type Recommendation = Schemas['Recommendation'];
export type ScoreFactor = Schemas['ScoreFactor'];
export type ItemEstimate = Schemas['ItemEstimate'];
export type TitleFlags = Schemas['TitleFlags'];
export type RuleResource = Schemas['RuleResource'];
export type RuleCreate = Schemas['RuleCreate'];
export type RulePreview = Schemas['RulePreview'];
export type EstimateResponse = Schemas['EstimateResponse'];
export type EstimateRequest = Schemas['EstimateRequest'];
export type GenerateResponse = Schemas['GenerateResponse'];
export type LibraryGenerateRequest = Schemas['LibraryGenerateRequest'];
export type GenerateRequest = Schemas['GenerateRequest'];
export type JobRef = Schemas['JobRef'];
export type SearchResult = Schemas['SearchResult'];
export type ConnectionResource = Schemas['ConnectionResource'];
export type TaskResource = Schemas['TaskResource'];
export type FilesystemListing = Schemas['FilesystemListing'];
export type Page<T> = { page: number; pageSize: number; totalRecords: number; records: T[] };
export type LayoutMode = 'inline' | 'column' | 'both';

interface LearningLanguage {
  code: string;
}
interface LanguagesSection {
  nativeLanguage: string;
  learningLanguages: LearningLanguage[];
}

export const REFRESH_TASK = 'recommendations_refresh';
export const LAYOUTS: LayoutMode[] = ['inline', 'column', 'both'];

/** High / Normal / Low (02-contracts.md §8.1 `Priority`). */
export const PRIORITIES = { high: 10, normal: 0, low: -10 } as const;
export type PriorityName = keyof typeof PRIORITIES;

export const recommendationKey = (r: Pick<Recommendation, 'titleKind' | 'titleId'>) => `${r.titleKind}:${r.titleId}`;

export function useRecommendations(params: QueryParams) {
  return useQuery({
    queryKey: keys.recommendations(params),
    queryFn: ({ signal }) => api.get<Page<Recommendation>>('/recommendations', params, signal),
    placeholderData: keepPreviousData,
  });
}

/** The languages section: the learning languages drive the filter and the empty state. */
export function useLanguageSettings() {
  return useQuery({
    queryKey: keys.settings('languages'),
    queryFn: ({ signal }) => api.get<LanguagesSection>('/settings/languages', undefined, signal),
  });
}

/** Sonarr and Radarr connections, for the library filter and the rule editor. */
export function useLibraryConnections() {
  const params = { category: 'library' };
  return useQuery({
    queryKey: keys.connections(params),
    queryFn: ({ signal }) => api.get<ConnectionResource[]>('/connections', params, signal),
  });
}

/** The refresh task, for "Last refreshed …" in the empty state. */
export function useRefreshTask() {
  return useQuery({
    queryKey: keys.systemTasks(),
    queryFn: ({ signal }) => api.get<TaskResource[]>('/system/tasks', undefined, signal),
    select: (tasks) => tasks.find((task) => task.name === REFRESH_TASK) ?? null,
  });
}

export function useRules() {
  return useQuery({
    queryKey: keys.rules(),
    queryFn: ({ signal }) => api.get<RuleResource[]>('/rules', undefined, signal),
  });
}

/** Toast for a generate result: queued count with a link to the first job, skipped reasons. */
export function announceGenerate(result: GenerateResponse, openJob?: (id: number) => void): void {
  const created = result.jobs.filter((job) => job.created);
  result.jobs.forEach((job) => trackJob(job.id));
  const reasons = [...new Set(result.skipped.map((s) => s.reason))].join('; ');
  const parts = [
    result.jobs.length ? i18n.t('recommendations:generate.toast', { count: result.jobs.length }) : i18n.t('recommendations:generate.nothing'),
    result.skipped.length ? i18n.t('recommendations:generate.skipped', { count: result.skipped.length, reasons }) : null,
  ];
  const first = created[0] ?? result.jobs[0];
  notifications.show({
    title: parts[0],
    message: parts[1] ?? (first && openJob ? i18n.t('recommendations:generate.openJob') : ''),
    color: result.jobs.length ? undefined : 'yellow',
    onClick: first && openJob ? () => openJob(first.id) : undefined,
    style: first && openJob ? { cursor: 'pointer' } : undefined,
  });
}

export function useGenerate() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (body: Partial<LibraryGenerateRequest>) => api.post<GenerateResponse>('/library/generate', body),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ['recommendations'] });
      void queryClient.invalidateQueries({ queryKey: keys.queue() });
    },
    onError: (error) =>
      notifications.show({ color: 'red', title: i18n.t('recommendations:generate.failed'), message: error.message, autoClose: false }),
  });
}

export function useRefreshNow() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: () => api.post<JobRef>(`/system/tasks/${REFRESH_TASK}/run`),
    onSuccess: (ref) => {
      trackJob(ref.id);
      notifications.show({ title: i18n.t('recommendations:refresh.started'), message: '' });
      void queryClient.invalidateQueries({ queryKey: keys.systemTasks() });
    },
    onError: (error) => notifications.show({ color: 'red', title: i18n.t('recommendations:refresh.failed'), message: error.message }),
  });
}
