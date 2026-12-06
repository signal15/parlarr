import { ActionIcon, Group, Loader, NumberInput, Switch, Text, Tooltip } from '@mantine/core';
import { IconCalendarTime, IconPlayerPlay, IconRefresh } from '@tabler/icons-react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { useState } from 'react';
import type { TFunction } from 'i18next';
import { useTranslation } from 'react-i18next';
import { api } from '../../api/client';
import { keys } from '../../api/keys';
import { DataTable, type Column } from '../../components/DataTable';
import { EmptyState } from '../../components/EmptyState';
import { Page } from '../../components/Page';
import { PageToolbar } from '../../components/PageToolbar';
import { RelativeTime } from '../../components/RelativeTime';
import { StatusBadge } from '../../components/StatusBadge';
import { formatDuration } from '../../lib/format';
import { notify, notifyError, useRunTask, type TaskResource, type TaskUpdate } from './api';
import { useRowActionSize } from './parts';

/** The task's name from the catalogue by its stable `name`; the server's English title otherwise. */
const taskTitle = (t: TFunction, task: TaskResource) => t(`system:tasks.names.${task.name}`, { defaultValue: task.title });

const MIN_INTERVAL = 5;
const MAX_INTERVAL = 43200;

function useUpdateTask() {
  const { t } = useTranslation();
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: ({ name, body }: { name: string; body: TaskUpdate }) =>
      api.put<TaskResource>(`/system/tasks/${encodeURIComponent(name)}`, body),
    onSuccess: (task) => {
      queryClient.setQueryData<TaskResource[]>(keys.systemTasks(), (rows) => rows?.map((r) => (r.name === task.name ? task : r)));
      notify(t, 'green', t('system:tasks.saved', { title: taskTitle(t, task) }));
    },
    onError: (error) => notifyError(t, error),
  });
}

/** `7 days`, `6 hours`, `1h 30m`. */
function formatInterval(minutes: number): string {
  const unit = (value: number, name: string) =>
    new Intl.NumberFormat('en-US', { style: 'unit', unit: name, unitDisplay: 'long' }).format(value);
  if (minutes % 1440 === 0) return unit(minutes / 1440, 'day');
  if (minutes % 60 === 0) return unit(minutes / 60, 'hour');
  return formatDuration(minutes * 60_000);
}

/** Interval in minutes; saved on blur when changed and within 5–43200 (03-ui.md §5.12). */
function IntervalInput({ task, onSave }: { task: TaskResource; onSave: (minutes: number) => void }) {
  const { t } = useTranslation();
  const [value, setValue] = useState<number | string>(task.intervalMinutes);
  const minutes = typeof value === 'number' ? value : Number.NaN;
  const valid = Number.isInteger(minutes) && minutes >= MIN_INTERVAL && minutes <= MAX_INTERVAL;
  return (
    <Group gap={6} wrap="nowrap">
      <NumberInput
        size="xs"
        w={96}
        min={MIN_INTERVAL}
        max={MAX_INTERVAL}
        step={5}
        allowDecimal={false}
        value={value}
        onChange={setValue}
        onBlur={() => {
          if (valid && minutes !== task.intervalMinutes) onSave(minutes);
          else if (!valid) setValue(task.intervalMinutes);
        }}
        rightSection={<Text size="xs">{t('system:tasks.minutesUnit')}</Text>}
        rightSectionWidth={32}
        aria-label={t('system:tasks.intervalOf', { title: taskTitle(t, task) })}
        error={!valid}
      />
      <Text size="xs" c="var(--parlarr-text-secondary)" style={{ whiteSpace: 'nowrap' }}>
        {valid ? formatInterval(minutes) : t('system:tasks.intervalRange')}
      </Text>
    </Group>
  );
}

/** System → Tasks (03-ui.md §5.12): schedule, enable, last/next run, "Run now"; live via task.* events. */
export function TasksPage() {
  const { t } = useTranslation();
  const actionSize = useRowActionSize();
  const tasks = useQuery({
    queryKey: keys.systemTasks(),
    queryFn: ({ signal }) => api.get<TaskResource[]>('/system/tasks', undefined, signal),
  });
  const update = useUpdateTask();
  const run = useRunTask();
  const save = (task: TaskResource, body: Partial<TaskUpdate>) =>
    update.mutate({ name: task.name, body: { intervalMinutes: task.intervalMinutes, enabled: task.enabled, ...body } });

  const columns: Column<TaskResource>[] = [
    { key: 'title', header: t('system:tasks.columns.title'), primary: true, render: (task) => taskTitle(t, task) },
    {
      key: 'interval',
      header: t('system:tasks.columns.interval'),
      render: (task) => <IntervalInput key={task.intervalMinutes} task={task} onSave={(m) => save(task, { intervalMinutes: m })} />,
    },
    {
      key: 'enabled',
      header: t('system:tasks.columns.enabled'),
      render: (task) => (
        <Switch
          size="sm"
          checked={task.enabled}
          onChange={(e) => save(task, { enabled: e.currentTarget.checked })}
          aria-label={t('system:tasks.enabledOf', { title: taskTitle(t, task) })}
        />
      ),
    },
    {
      key: 'lastRun',
      header: t('system:tasks.columns.lastRun'),
      render: (task) => (task.lastStartedAt ? <RelativeTime value={task.lastStartedAt} /> : t('system:tasks.never')),
    },
    {
      key: 'duration',
      header: t('system:tasks.columns.duration'),
      lowPriority: true,
      render: (task) => (task.lastDurationMs == null ? '—' : formatDuration(task.lastDurationMs)),
    },
    {
      key: 'status',
      header: t('system:tasks.columns.status'),
      render: (task) => (task.lastStatus ? <StatusBadge domain="jobStatus" value={task.lastStatus} /> : '—'),
    },
    {
      key: 'nextRun',
      header: t('system:tasks.columns.nextRun'),
      render: (task) =>
        !task.enabled ? t('system:tasks.disabled') : task.nextRunAt ? <RelativeTime value={task.nextRunAt} /> : '—',
    },
    {
      key: 'run',
      header: t('common:table.rowActions'),
      width: 72,
      render: (task) =>
        task.running ? (
          <Tooltip label={t('system:tasks.running')}>
            <Loader size={18} role="status" aria-label={t('system:tasks.runningOf', { title: taskTitle(t, task) })} />
          </Tooltip>
        ) : (
          <Tooltip label={t('system:tasks.runNow')}>
            <ActionIcon
              variant="subtle"
              color="gray"
              size={actionSize}
              aria-label={t('system:tasks.runNowOf', { title: taskTitle(t, task) })}
              loading={run.isPending && run.variables === task.name}
              onClick={() => run.mutate(task.name)}
            >
              <IconPlayerPlay size={18} />
            </ActionIcon>
          </Tooltip>
        ),
    },
  ];

  const toolbar = (
    <PageToolbar
      actions={[{ key: 'refresh', label: t('system:refresh'), icon: IconRefresh, onClick: () => void tasks.refetch() }]}
      refreshing={tasks.isFetching && !tasks.isPending}
    />
  );
  return (
    <Page pageId="system-tasks" title={t('nav:items.tasks')} toolbar={toolbar}>
      <DataTable
        caption={t('system:tasks.caption')}
        columns={columns}
        rows={tasks.data}
        rowKey={(task) => task.name}
        loading={tasks.isPending}
        error={tasks.error}
        onRetry={() => void tasks.refetch()}
        empty={<EmptyState icon={IconCalendarTime} title={t('system:tasks.emptyTitle')} description={t('system:tasks.emptyBody')} />}
      />
    </Page>
  );
}
