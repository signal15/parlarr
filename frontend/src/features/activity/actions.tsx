import { ActionIcon, Group, Menu, Stack, Text, Tooltip } from '@mantine/core';
import { useMediaQuery } from '@mantine/hooks';
import { notifications } from '@mantine/notifications';
import {
  IconArrowDown,
  IconArrowUp,
  IconBan,
  IconDotsVertical,
  IconPlayerPause,
  IconPlayerPlay,
  IconPlayerSkipForward,
  IconRefresh,
  IconRestore,
  IconTrash,
  IconX,
  type Icon,
} from '@tabler/icons-react';
import { useMutation, useQueryClient, type QueryClient } from '@tanstack/react-query';
import type { TFunction } from 'i18next';
import { useState } from 'react';
import { useTranslation } from 'react-i18next';
import { api, ApiError } from '../../api/client';
import { keys } from '../../api/keys';
import { invalidateSoon } from '../../api/ws';
import { ConfirmModal } from '../../components/ConfirmModal';
import { errorMessage } from '../../lib/errors';
import {
  dropJob,
  priorityDown,
  priorityUp,
  replaceJob,
  trackJob,
  type BulkAction,
  type JobAction,
  type JobBulkResult,
  type JobSummary,
} from './data';

export const ACTION_ICONS: Record<JobAction, Icon> = {
  pause: IconPlayerPause,
  resume: IconPlayerPlay,
  resumeOverride: IconPlayerSkipForward,
  cancel: IconX,
  retry: IconRefresh,
  retryFromScratch: IconRestore,
  priority: IconArrowUp,
  blocklist: IconBan,
  remove: IconTrash,
};

/** Actions that ask first (03-ui.md §4.1: destructive or costly). */
const CONFIRM: Partial<Record<JobAction | BulkAction, { danger?: boolean }>> = {
  remove: { danger: true },
  retryFromScratch: {},
  resumeOverride: {},
};

export interface JobCall {
  action: JobAction;
  job: JobSummary;
  /** For `priority`. */
  priority?: number;
}

function send({ action, job, priority }: JobCall, t: TFunction): Promise<JobSummary | undefined> {
  const path = `/jobs/${job.id}`;
  switch (action) {
    case 'pause':
    case 'cancel':
      return api.post<JobSummary>(`${path}/${action}`);
    case 'resume':
    case 'resumeOverride':
      return api.post<JobSummary>(`${path}/resume`, { overrideBudget: action === 'resumeOverride' });
    case 'retry':
    case 'retryFromScratch':
      return api.post<JobSummary>(`${path}/retry`, { fromScratch: action === 'retryFromScratch' });
    case 'priority':
      return api.put<JobSummary>(`${path}/priority`, { priority });
    case 'blocklist':
      return api.post('/blocklist', { jobId: job.id, reason: t('activity:blocklist.reasonFromActivity') }).then(() => undefined);
    case 'remove':
      return api.delete<undefined>(path);
  }
}

/** Refetch what an action changed; the returned row is already in the cache. */
function refresh(queryClient: QueryClient, action: JobAction | BulkAction) {
  invalidateSoon(queryClient, keys.queue());
  invalidateSoon(queryClient, keys.history());
  if (action === 'blocklist') invalidateSoon(queryClient, keys.blocklist());
}

export function toastError(error: unknown, t: TFunction) {
  notifications.show({
    color: 'red',
    title: t('activity:toast.failed'),
    message: errorMessage(error, t),
    autoClose: error instanceof ApiError && error.status >= 500 ? false : 4000,
  });
}

/** Toast for a bulk action: the title, then each id that failed with its message (stays open then). */
export function showBulkResult(title: string, failedHeading: string, failed: Record<string, unknown>[], t: TFunction) {
  notifications.show({
    color: failed.length ? 'yellow' : undefined,
    title,
    message: failed.length ? (
      <Stack gap={2}>
        <Text size="sm">{failedHeading}</Text>
        {failed.map((f) => (
          <Text key={String(f.id)} size="xs">
            {t('activity:bulk.failedItem', { id: f.id, message: f.message })}
          </Text>
        ))}
      </Stack>
    ) : undefined,
    autoClose: failed.length ? false : 4000,
  });
}

/**
 * Job actions with their confirmations: `run(call)` either calls the endpoint (C§13.1) or asks
 * first; render `modal` once. The returned `JobSummary` replaces the cached row at once.
 */
export function useJobActions(onRemoved?: (id: number) => void) {
  const { t } = useTranslation();
  const queryClient = useQueryClient();
  const [pending, setPending] = useState<JobCall | null>(null);
  const [opened, setOpened] = useState(false);
  const mutation = useMutation({
    mutationFn: (call: JobCall) => send(call, t),
    onSuccess: (result, { action, job }) => {
      if (result) replaceJob(queryClient, result);
      if (action === 'remove') {
        dropJob(queryClient, job.id);
        onRemoved?.(job.id);
      }
      if (action === 'retry' || action === 'retryFromScratch') trackJob(job.id);
      notifications.show({ message: t(`activity:toast.${action}`, { title: job.title }) });
      refresh(queryClient, action);
    },
    onError: (error) => toastError(error, t),
    onSettled: () => setOpened(false),
  });
  const run = (call: JobCall) => {
    if (CONFIRM[call.action]) {
      setPending(call);
      setOpened(true);
    } else mutation.mutate(call);
  };
  const modal = pending && (
    <ConfirmModal
      opened={opened}
      title={t(`activity:confirm.${pending.action}.title`)}
      message={t(`activity:confirm.${pending.action}.message`, { title: pending.job.title })}
      confirmLabel={t(`activity:actions.${pending.action}`)}
      danger={CONFIRM[pending.action]?.danger}
      loading={mutation.isPending}
      onConfirm={() => mutation.mutate(pending)}
      onClose={() => setOpened(false)}
    />
  );
  return { run, modal, busy: mutation.isPending ? mutation.variables : undefined };
}

/** `POST /jobs/bulk`; the toast lists the ids that failed with their messages. */
export function useBulkJobs(onDone: () => void) {
  const { t } = useTranslation();
  const queryClient = useQueryClient();
  const [pending, setPending] = useState<{ action: BulkAction; ids: number[] } | null>(null);
  const [opened, setOpened] = useState(false);
  const mutation = useMutation({
    mutationFn: ({ action, ids }: { action: BulkAction; ids: number[] }) =>
      api.post<JobBulkResult>('/jobs/bulk', { action, ids }),
    onSuccess: (result, { action }) => {
      if (action === 'retry') result.succeeded.forEach(trackJob);
      if (action === 'remove') result.succeeded.forEach((id) => dropJob(queryClient, id));
      showBulkResult(
        t(`activity:bulk.done.${action}`, { count: result.succeeded.length }),
        t('activity:bulk.failed', { count: result.failed.length }),
        result.failed,
        t,
      );
      refresh(queryClient, action);
      onDone();
    },
    onError: (error) => toastError(error, t),
    onSettled: () => setOpened(false),
  });
  const run = (action: BulkAction, ids: number[]) => {
    if (action === 'cancel' || CONFIRM[action]) {
      setPending({ action, ids });
      setOpened(true);
    } else mutation.mutate({ action, ids });
  };
  const modal = pending && (
    <ConfirmModal
      opened={opened}
      title={t(`activity:bulk.confirm.${pending.action}.title`)}
      message={t(`activity:bulk.confirm.${pending.action}.message`, { count: pending.ids.length })}
      confirmLabel={t(`activity:bulk.actions.${pending.action}`)}
      danger
      loading={mutation.isPending}
      onConfirm={() => mutation.mutate(pending)}
      onClose={() => setOpened(false)}
    />
  );
  return { run, modal, pending: mutation.isPending };
}

interface RowActionsProps {
  job: JobSummary;
  actions: JobAction[];
  run: (call: JobCall) => void;
  /** Adds Priority up/down to the overflow menu (active jobs). */
  priority?: boolean;
  /** The call in flight (`useJobActions().busy`): its button shows a loader. */
  busy?: JobCall;
}

/** Icon buttons for a row's actions, plus an overflow menu for priority (03-ui.md §5.10). */
export function RowActions({ job, actions, run, priority, busy }: RowActionsProps) {
  const { t } = useTranslation();
  const mobile = useMediaQuery('(max-width: 48em)');
  const size = mobile ? 40 : 28;
  const up = priorityUp(job.priority);
  const down = priorityDown(job.priority);
  return (
    <Group gap={2} wrap="nowrap" justify={mobile ? 'flex-start' : 'flex-end'}>
      {actions.map((action) => {
        const Glyph = ACTION_ICONS[action];
        const label = t(`activity:actions.${action}`);
        return (
          <Tooltip key={action} label={label}>
            <ActionIcon
              variant="subtle"
              color={action === 'remove' || action === 'cancel' ? 'var(--parlarr-danger)' : 'gray'}
              size={size}
              aria-label={t('activity:actions.forJob', { action: label, title: job.title })}
              loading={busy?.job.id === job.id && busy.action === action}
              onClick={() => run({ action, job })}
            >
              <Glyph size={16} />
            </ActionIcon>
          </Tooltip>
        );
      })}
      {priority && (
        <Menu position="bottom-end">
          <Menu.Target>
            <ActionIcon variant="subtle" color="gray" size={size} aria-label={t('activity:actions.moreFor', { title: job.title })}>
              <IconDotsVertical size={16} />
            </ActionIcon>
          </Menu.Target>
          <Menu.Dropdown>
            <Menu.Item
              leftSection={<IconArrowUp size={16} />}
              disabled={up === undefined}
              onClick={() => run({ action: 'priority', job, priority: up })}
            >
              {t('activity:actions.priorityUp')}
            </Menu.Item>
            <Menu.Item
              leftSection={<IconArrowDown size={16} />}
              disabled={down === undefined}
              onClick={() => run({ action: 'priority', job, priority: down })}
            >
              {t('activity:actions.priorityDown')}
            </Menu.Item>
          </Menu.Dropdown>
        </Menu>
      )}
    </Group>
  );
}
