import { SegmentedControl, Select, Stack, Text } from '@mantine/core';
import { IconListDetails } from '@tabler/icons-react';
import { useTranslation } from 'react-i18next';
import { DataTable, type Column } from '../../components/DataTable';
import { EmptyState } from '../../components/EmptyState';
import { LanguageBadge } from '../../components/LanguageBadge';
import { ProgressCell } from '../../components/ProgressCell';
import { RelativeTime } from '../../components/RelativeTime';
import { StatusBadge } from '../../components/StatusBadge';
import { formatEta, formatUsd } from '../../lib/format';
import { RowActions, useBulkJobs, useJobActions } from './actions';
import { availableActions, latestProgress, useJobPage, type JobSummary } from './data';
import { ActivityPage, BulkBar, JobLink, priorityLabel, stageLabel, useCardHidden, useListParams, useSelection } from './ui';
import classes from './activity.module.css';

const LANES = ['media', 'probe', 'system'];
const STATUSES = ['active', 'queued', 'running', 'paused'];
const TONES = { running: 'accent', paused: 'warning', queued: 'neutral' } as const;

/** "Translating · batch 3/8" from the latest `job.progress`; paused rows say why. */
function StageCell({ job }: { job: JobSummary }) {
  const { t } = useTranslation();
  if (job.status === 'paused') {
    const reason = job.pauseReason ?? 'user';
    return (
      <Text size="sm" c="var(--parlarr-warning)">
        {t('activity:queue.pausedReason', { reason: t(`enums:pauseReason.${reason}`, { defaultValue: reason }) })}
      </Text>
    );
  }
  if (job.status === 'queued' && job.notBefore) {
    return (
      <Text size="sm" c="var(--parlarr-text-secondary)">
        {t('activity:queue.retryAt')} <RelativeTime value={job.notBefore} />
      </Text>
    );
  }
  if (!job.currentStage) return null;
  const label = stageLabel(t, job.currentStage);
  const p = latestProgress(job.id);
  const batch = p && job.status === 'running' && p.stage === job.currentStage && p.total != null ? t('activity:queue.batch', { done: p.done ?? 0, total: p.total }) : null;
  return (
    <Text size="sm" className={classes.nowrap}>
      {batch ? `${label} · ${batch}` : label}
    </Text>
  );
}

export function QueuePage() {
  const { t } = useTranslation();
  const list = useListParams({ lane: 'media', status: 'active' });
  const status = list.value('status');
  const params = { ...list.apiParams, lane: list.value('lane'), status: status === 'active' ? undefined : status };
  const query = useJobPage('/queue', params);
  const select = useSelection(query.data?.records);
  const actions = useJobActions();
  const bulk = useBulkJobs(select.stop);
  const filtered = status !== 'active';

  const columns: Column<JobSummary>[] = [
    { key: 'status', header: t('activity:columns.status'), width: 112, render: (j) => <StatusBadge domain="jobStatus" value={j.status} />, sortKey: 'status' },
    { key: 'title', header: t('activity:columns.title'), primary: true, sortKey: 'title', render: (j) => <JobLink id={j.id}>{j.title}</JobLink> },
    { key: 'language', header: t('activity:columns.language'), render: (j) => (j.language ? <LanguageBadge code={j.language} /> : null) },
    { key: 'stage', header: t('activity:columns.stage'), render: (j) => <StageCell job={j} /> },
    {
      key: 'progress',
      header: t('activity:columns.progress'),
      sortKey: 'progress',
      render: (j) => (
        <ProgressCell
          value={j.progress}
          label={j.currentStage ? stageLabel(t, j.currentStage) : t(`enums:jobStatus.${j.status}`)}
          tone={TONES[j.status as keyof typeof TONES] ?? 'accent'}
          running={j.status === 'running'}
        />
      ),
    },
    {
      key: 'eta',
      header: t('activity:columns.eta'),
      render: (j) => (
        <Text size="sm" className={classes.nowrap}>
          {j.status === 'running' ? (formatEta(j.etaSeconds) ?? t('common:states.estimating')) : '—'}
        </Text>
      ),
    },
    { key: 'cost', header: t('activity:columns.cost'), sortKey: 'costUsd', render: (j) => formatUsd(j.costUsd) },
    { key: 'priority', header: t('activity:columns.priority'), sortKey: 'priority', lowPriority: true, render: (j) => priorityLabel(t, j.priority) },
    {
      key: 'requestedBy',
      header: t('activity:columns.requestedBy'),
      lowPriority: true,
      render: (j) => t(`enums:requestedBy.${j.requestedBy}`, { defaultValue: j.requestedBy }),
    },
    { key: 'added', header: t('activity:columns.added'), sortKey: 'createdAt', lowPriority: true, render: (j) => <RelativeTime value={j.createdAt} /> },
    {
      key: 'actions',
      header: t('common:table.rowActions'),
      render: (j) => <RowActions job={j} actions={availableActions(j)} run={actions.run} busy={actions.busy} priority />,
    },
  ];

  const hidden = useCardHidden(columns);
  return (
    <ActivityPage
      pageId="activity-queue"
      title={t('activity:queue.title')}
      onRefresh={() => void query.refetch()}
      refreshing={query.isFetching && !query.isLoading}
      select={select}
      filters={
        <>
          <SegmentedControl
            size="xs"
            aria-label={t('activity:queue.lane')}
            value={list.value('lane')}
            onChange={(lane) => list.update({ lane })}
            data={LANES.map((value) => ({ value, label: t(`enums:lane.${value}`) }))}
          />
          <Select
            size="xs"
            w={150}
            aria-label={t('activity:filters.status')}
            value={status}
            onChange={(value) => list.update({ status: value })}
            allowDeselect={false}
            data={STATUSES.map((value) => ({ value, label: t(`activity:queue.status.${value}`) }))}
          />
        </>
      }
    >
      <Stack gap={0}>
        {select.active && (
          <BulkBar
            count={select.ids.length}
            busy={bulk.pending}
            onClear={select.stop}
            actions={[{ key: 'cancel', label: t('activity:bulk.actions.cancel'), danger: true, onClick: () => bulk.run('cancel', select.ids) }]}
          />
        )}
        <DataTable
          caption={t('activity:queue.title')}
          columns={columns}
        hiddenColumns={hidden}
          rows={query.data?.records}
          rowKey={(j) => j.id}
          loading={query.isLoading}
          error={query.error}
          onRetry={() => void query.refetch()}
          sort={list.sort}
          onSort={list.onSort}
          selection={select.selection}
          paging={list.paging(query.data?.totalRecords ?? 0)}
          empty={
            filtered ? (
              <EmptyState
                icon={IconListDetails}
                title={t('activity:queue.emptyFiltered.title')}
                description={t('activity:queue.emptyFiltered.body')}
                action={{ label: t('common:actions.clearFilters'), onClick: () => list.update({ status: null }) }}
              />
            ) : (
              <EmptyState
                icon={IconListDetails}
                title={t('activity:queue.empty.title')}
                description={t('activity:queue.empty.body')}
                action={{ label: t('activity:queue.empty.action'), to: '/recommendations' }}
              />
            )
          }
        />
      </Stack>
      {actions.modal}
      {bulk.modal}
    </ActivityPage>
  );
}
