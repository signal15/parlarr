import { Badge, Group, Select, Stack, Text, TextInput } from '@mantine/core';
import { IconAlertTriangle, IconHistory, IconSearch } from '@tabler/icons-react';
import { useTranslation } from 'react-i18next';
import { DataTable, type Column } from '../../components/DataTable';
import { EmptyState } from '../../components/EmptyState';
import { LanguageBadge } from '../../components/LanguageBadge';
import { RelativeTime } from '../../components/RelativeTime';
import { StatusBadge } from '../../components/StatusBadge';
import { formatDuration, formatUsd } from '../../lib/format';
import { RowActions, useBulkJobs, useJobActions } from './actions';
import { availableActions, durationMs, useJobPage, type BulkAction, type JobSummary } from './data';
import { ActivityPage, BulkBar, errorLabel, JobLink, stageLabel, useCardHidden, useListParams, useSelection } from './ui';
import classes from './activity.module.css';

const STATUSES = ['all', 'completed', 'failed', 'cancelled'];
const TYPES = ['all', 'generate', 'probe', 'library_sync', 'auto_generate', 'recommendations_refresh', 'backup', 'update_check', 'cleanup', 'usage_ping', 'model_check'];
const SINCE = ['all', 'today', '7d', '30d'];
/** The API has no text search (C§13.1): a title/path search scans the most recent jobs (API maximum). */
export const SEARCH_WINDOW = 500;

/** Start of the local day, `days` days ago: stable within a day, so the query key does not churn. */
export function sinceDate(value: string, now = new Date()): string | undefined {
  const days = { today: 0, '7d': 7, '30d': 30 }[value];
  if (days === undefined) return undefined;
  const start = new Date(now.getFullYear(), now.getMonth(), now.getDate() - days);
  return start.toISOString();
}

const matches = (job: JobSummary, term: string) =>
  job.title.toLowerCase().includes(term) || (job.videoPath ?? '').toLowerCase().includes(term);

interface JobListProps {
  pageId: 'activity-history' | 'activity-failed';
  /** Fixed status (Failed page); History filters by status itself. */
  failedOnly?: boolean;
}

/** History and Failed share data, filters, bulk mode and actions; their columns differ (03-ui.md §5.10). */
function JobList({ pageId, failedOnly }: JobListProps) {
  const { t } = useTranslation();
  const list = useListParams({ status: 'all', type: 'all', since: 'all' });
  const status = failedOnly ? 'failed' : list.value('status');
  const type = list.value('type');
  const since = list.value('since');
  const term = list.value('search').trim().toLowerCase();
  const params = {
    ...(term ? { page: 1, pageSize: SEARCH_WINDOW, sortKey: list.sort?.key, sortDirection: list.sort?.direction } : list.apiParams),
    status: status === 'all' ? undefined : status,
    type: type === 'all' ? undefined : type,
    since: sinceDate(since),
  };
  const query = useJobPage('/history', params);
  const rows = term ? query.data?.records.filter((j) => matches(j, term)) : query.data?.records;
  const select = useSelection(rows);
  const actions = useJobActions();
  const bulk = useBulkJobs(select.stop);
  const filtered = Boolean(term) || type !== 'all' || since !== 'all' || (!failedOnly && status !== 'all');

  const title: Column<JobSummary> = {
    key: 'title',
    header: t('activity:columns.title'),
    primary: true,
    sortKey: 'title',
    render: (j) => <JobLink id={j.id}>{j.title}</JobLink>,
  };
  const language: Column<JobSummary> = {
    key: 'language',
    header: t('activity:columns.language'),
    render: (j) => (j.language ? <LanguageBadge code={j.language} /> : null),
  };
  const finished: Column<JobSummary> = {
    key: 'finished',
    header: t('activity:columns.finished'),
    sortKey: 'finishedAt',
    render: (j) => (j.finishedAt ? <RelativeTime value={j.finishedAt} /> : null),
  };
  const rowActions = (exclude: string[]): Column<JobSummary> => ({
    key: 'actions',
    header: t('common:table.rowActions'),
    render: (j) => <RowActions job={j} actions={availableActions(j).filter((a) => !exclude.includes(a))} run={actions.run} busy={actions.busy} />,
  });

  const columns: Column<JobSummary>[] = failedOnly
    ? [
        title,
        language,
        { key: 'stage', header: t('activity:columns.failedStage'), render: (j) => (j.currentStage ? stageLabel(t, j.currentStage) : null) },
        {
          key: 'error',
          header: t('activity:columns.error'),
          width: '34%',
          render: (j) => (
            <Stack gap={2}>
              {j.errorCode && (
                <Group gap={6} wrap="wrap">
                  <Text size="xs" fw={600} c="var(--parlarr-danger)">
                    {errorLabel(t, j.errorCode)}
                  </Text>
                  <Badge
                    size="xs"
                    radius="xs"
                    variant="outline"
                    ff="monospace"
                    tt="none"
                    style={{ color: 'var(--parlarr-text-secondary)', borderColor: 'var(--parlarr-border-input)' }}
                  >
                    {j.errorCode}
                  </Badge>
                </Group>
              )}
              {j.errorMessage && (
                <Text size="xs" className={classes.clamp2} title={j.errorMessage}>
                  {j.errorMessage}
                </Text>
              )}
            </Stack>
          ),
        },
        { key: 'attempts', header: t('activity:columns.attempts'), render: (j) => t('activity:attemptOf', { attempt: j.attempt, max: j.maxAttempts }) },
        finished,
        rowActions([]),
      ]
    : [
        { key: 'status', header: t('activity:columns.status'), sortKey: 'status', width: 112, render: (j) => <StatusBadge domain="jobStatus" value={j.status} /> },
        {
          key: 'type',
          header: t('activity:columns.type'),
          sortKey: 'type',
          lowPriority: true,
          render: (j) => t(`enums:jobType.${j.type}`, { defaultValue: j.type }),
        },
        {
          ...title,
          render: (j) => (
            <Stack gap={0}>
              <JobLink id={j.id}>{j.title}</JobLink>
              {j.errorMessage && (
                <Text size="xs" c="var(--parlarr-danger)" className={classes.clamp2} title={j.errorMessage}>
                  {j.errorMessage}
                </Text>
              )}
            </Stack>
          ),
        },
        language,
        {
          key: 'duration',
          header: t('activity:columns.duration'),
          render: (j) => {
            const ms = durationMs(j);
            return ms === null ? '—' : formatDuration(ms);
          },
        },
        { key: 'cost', header: t('activity:columns.cost'), sortKey: 'costUsd', render: (j) => formatUsd(j.costUsd) },
        finished,
        {
          key: 'requestedBy',
          header: t('activity:columns.requestedBy'),
          lowPriority: true,
          render: (j) => t(`enums:requestedBy.${j.requestedBy}`, { defaultValue: j.requestedBy }),
        },
        rowActions(['retryFromScratch']),
      ];

  const hidden = useCardHidden(columns);
  const bulkActions: BulkAction[] = failedOnly ? ['retry', 'blocklist', 'remove'] : ['retry', 'remove', 'blocklist'];
  const empty = filtered ? (
    <EmptyState
      icon={IconSearch}
      title={t('activity:history.emptyFiltered.title')}
      description={t('activity:history.emptyFiltered.body')}
      action={{ label: t('common:actions.clearFilters'), onClick: list.clear }}
    />
  ) : failedOnly ? (
    <EmptyState icon={IconAlertTriangle} title={t('activity:failed.empty.title')} description={t('activity:failed.empty.body')} />
  ) : (
    <EmptyState
      icon={IconHistory}
      title={t('activity:history.empty.title')}
      description={t('activity:history.empty.body')}
      action={{ label: t('activity:history.empty.action'), to: '/activity/queue' }}
    />
  );

  return (
    <ActivityPage
      pageId={pageId}
      title={t(failedOnly ? 'activity:failed.title' : 'activity:history.title')}
      onRefresh={() => void query.refetch()}
      refreshing={query.isFetching && !query.isLoading}
      select={select}
      filters={
        <>
          <TextInput
            size="xs"
            w={220}
            leftSection={<IconSearch size={14} />}
            aria-label={t('activity:filters.search')}
            placeholder={t('activity:filters.search')}
            value={list.value('search')}
            onChange={(e) => list.update({ search: e.currentTarget.value })}
          />
          {!failedOnly && (
            <Select
              size="xs"
              w={140}
              aria-label={t('activity:filters.status')}
              value={status}
              allowDeselect={false}
              onChange={(value) => list.update({ status: value })}
              data={STATUSES.map((value) => ({ value, label: value === 'all' ? t('activity:filters.allStatuses') : t(`enums:jobStatus.${value}`) }))}
            />
          )}
          <Select
            size="xs"
            w={190}
            aria-label={t('activity:filters.type')}
            value={type}
            allowDeselect={false}
            onChange={(value) => list.update({ type: value })}
            data={TYPES.map((value) => ({ value, label: value === 'all' ? t('activity:filters.allTypes') : t(`enums:jobType.${value}`) }))}
          />
          <Select
            size="xs"
            w={130}
            aria-label={t('activity:filters.since')}
            value={since}
            allowDeselect={false}
            onChange={(value) => list.update({ since: value })}
            data={SINCE.map((value) => ({ value, label: t(`activity:filters.sinceOptions.${value}`) }))}
          />
          {term && (
            <Text size="xs" c="var(--parlarr-text-dimmed)">
              {t('activity:filters.searchWindow', { count: SEARCH_WINDOW })}
            </Text>
          )}
        </>
      }
    >
      {select.active && (
        <BulkBar
          count={select.ids.length}
          busy={bulk.pending}
          onClear={select.stop}
          actions={bulkActions.map((action) => ({
            key: action,
            label: t(`activity:bulk.actions.${action}`),
            danger: action === 'remove',
            onClick: () => bulk.run(action, select.ids),
          }))}
        />
      )}
      <DataTable
        caption={t(failedOnly ? 'activity:failed.title' : 'activity:history.title')}
        columns={columns}
        hiddenColumns={hidden}
        rows={rows}
        rowKey={(j) => j.id}
        loading={query.isLoading}
        error={query.error}
        onRetry={() => void query.refetch()}
        sort={list.sort}
        onSort={list.onSort}
        selection={select.selection}
        paging={term ? undefined : list.paging(query.data?.totalRecords ?? 0)}
        empty={empty}
      />
      {actions.modal}
      {bulk.modal}
    </ActivityPage>
  );
}

export const HistoryPage = () => <JobList pageId="activity-history" />;
export const FailedPage = () => <JobList pageId="activity-failed" failedOnly />;
