import { Anchor, Group } from '@mantine/core';
import { notifications } from '@mantine/notifications';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import type { TFunction } from 'i18next';
import type { ReactNode } from 'react';
import { useTranslation } from 'react-i18next';
import { api, ApiError } from '../../api/client';
import { keys } from '../../api/keys';
import type { components } from '../../api/schema';
import { errorMessage } from '../../lib/errors';
import { useJobParam } from '../../lib/jobParam';
import { trackJob } from '../activity/data';

type Schemas = components['schemas'];
export type SystemStatus = Schemas['SystemStatus'];
export type HealthCheck = Schemas['HealthCheck'];
export type TaskResource = Schemas['TaskResource'];
export type TaskUpdate = Schemas['TaskUpdate'];
export type JobRef = Schemas['JobRef'];
export type LogEntry = Schemas['LogEntry'];
export type LogFile = Schemas['LogFile'];
export type LogPage = Schemas['Page_LogEntry_'];
export type BackupResource = Schemas['BackupResource'];
export type RestoreResponse = Schemas['RestoreResponse'];
export type UpdateInfo = Schemas['UpdateInfo'];

/** `SystemStatus.ffmpeg` (02-contracts.md §13.2: FfmpegCapabilities as JSON). */
export interface FfmpegInfo {
  available?: boolean;
  version: string | null;
  hasLibass: boolean;
  encoders: string[];
  decoders: string[];
  filters: string[];
}

/** `SystemStatus.tesseract`. */
export interface TesseractInfo {
  available: boolean;
  version: string | null;
  languages: string[];
}

/** Toast with a labelled close button (03-ui.md §4.1: success closes after 4 s). */
export function notify(t: TFunction, color: 'blue' | 'green', message: ReactNode): void {
  notifications.show({ color, message, closeButtonProps: { 'aria-label': t('common:actions.close') } });
}

/** Failure toast; it stays open for server errors (5xx) and network failures. */
export function notifyError(t: TFunction, error: unknown): void {
  const transient = error instanceof ApiError && error.status > 0 && error.status < 500;
  notifications.show({
    color: 'red',
    message: errorMessage(error, t),
    autoClose: transient ? undefined : false,
    closeButtonProps: { 'aria-label': t('common:actions.close') },
  });
}

export function useSystemStatus() {
  return useQuery({
    queryKey: keys.systemStatus(),
    queryFn: ({ signal }) => api.get<SystemStatus>('/system/status', undefined, signal),
  });
}

/**
 * Runs a scheduled task now ("Run now", "Check now"); the toast links to the job (`?job=`), and
 * the job is tracked so its end (failure included) gets the finished toast (03-ui.md §8).
 */
export function useRunTask() {
  const { t } = useTranslation();
  const queryClient = useQueryClient();
  const [, openJob] = useJobParam();
  return useMutation({
    mutationFn: (name: string) => api.post<JobRef>(`/system/tasks/${encodeURIComponent(name)}/run`),
    onSuccess: (ref) => {
      trackJob(ref.id);
      void queryClient.invalidateQueries({ queryKey: keys.systemTasks() });
      notify(
        t,
        'blue',
        <Group gap="xs" wrap="nowrap">
          <span>{t(ref.created ? 'system:tasks.queued' : 'system:tasks.alreadyRunning')}</span>
          <Anchor component="button" type="button" size="sm" onClick={() => openJob(ref.id)}>
            {t('system:tasks.viewJob')}
          </Anchor>
        </Group>,
      );
    },
    onError: (error) => notifyError(t, error),
  });
}
