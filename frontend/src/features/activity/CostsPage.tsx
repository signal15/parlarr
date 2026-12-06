import { Alert, Anchor, Group, Paper, SimpleGrid, Stack, Text, TextInput, Title } from '@mantine/core';
import { IconAlertTriangle, IconReceipt } from '@tabler/icons-react';
import { useTranslation } from 'react-i18next';
import { Link } from 'react-router';
import { DataTable, type Column } from '../../components/DataTable';
import { EmptyState } from '../../components/EmptyState';
import { ErrorState } from '../../components/ErrorState';
import { LoadingState } from '../../components/LoadingState';
import { RelativeTime } from '../../components/RelativeTime';
import { formatDuration, formatUsd } from '../../lib/format';
import { alertStyles } from '../../theme/tone';
import { useCostSummary, useLedger, type CostSummary, type LedgerEntry } from './data';
import { ActivityPage, CostMeter, formatCount, JobLink, useCardHidden, useListParams } from './ui';
import classes from './activity.module.css';

interface ModelRow {
  provider: string;
  model: string;
  costUsd: number;
  inputTokens: number;
  outputTokens: number;
}

/** `null` cost = the model has no price table entry (03-ui.md §4.2). */
export function Cost({ value }: { value: number | null }) {
  const { t } = useTranslation();
  return value === null ? <Text span size="sm" c="var(--parlarr-warning)">{t('common:states.unknownPrice')}</Text> : <>{formatUsd(value)}</>;
}

/** `YYYY-MM-DD` (local) → ISO start of that day; `nextDay` for the exclusive `until`. */
export function dayStart(value: string, nextDay = false): string | undefined {
  const m = /^(\d{4})-(\d{2})-(\d{2})$/.exec(value);
  if (!m) return undefined;
  return new Date(Number(m[1]), Number(m[2]) - 1, Number(m[3]) + (nextDay ? 1 : 0)).toISOString();
}

function SummaryCards({ summary }: { summary: CostSummary }) {
  const { t } = useTranslation();
  const cards = [
    { key: 'today', spent: summary.todayUsd, limit: summary.dailyLimitUsd },
    { key: 'month', spent: summary.monthUsd, limit: summary.monthlyLimitUsd },
    { key: 'total', spent: summary.totalUsd, limit: null },
  ] as const;
  return (
    <Stack gap="xs">
      <SimpleGrid cols={{ base: 1, sm: 3 }} spacing="md">
        {cards.map((c) => (
          <Paper key={c.key} withBorder p="md" radius="md" className={classes.card}>
            <Stack gap={6}>
              <Title order={2} size="h4" c="var(--parlarr-text-secondary)">
                {t(`activity:costs.cards.${c.key}`)}
              </Title>
              <Text className={classes.amount}>{formatUsd(c.spent)}</Text>
              {c.limit !== null ? (
                <CostMeter spent={c.spent} limit={c.limit} period={c.key} width="100%" caption />
              ) : (
                c.key !== 'total' && (
                  <Text size="xs" c="var(--parlarr-text-secondary)">
                    {t('activity:costs.noLimit')}
                  </Text>
                )
              )}
            </Stack>
          </Paper>
        ))}
      </SimpleGrid>
      <Text size="sm" c="var(--parlarr-text-secondary)">
        {summary.jobLimitUsd === null ? t('activity:costs.jobLimitNone') : t('activity:costs.jobLimit', { limit: formatUsd(summary.jobLimitUsd) })}
      </Text>
    </Stack>
  );
}

export function CostsPage() {
  const { t } = useTranslation();
  const summary = useCostSummary();
  const list = useListParams();
  const since = list.value('since');
  const until = list.value('until');
  const ledger = useLedger({ ...list.apiParams, since: dayStart(since), until: dayStart(until, true) });
  const byModel = (summary.data?.byModel ?? []) as unknown as ModelRow[];

  const modelColumns: Column<ModelRow>[] = [
    { key: 'provider', header: t('activity:columns.provider'), render: (r) => t(`enums:provider.${r.provider}`, { defaultValue: r.provider }) },
    { key: 'model', header: t('activity:columns.model'), primary: true, render: (r) => <Text span className={classes.mono}>{r.model}</Text> },
    { key: 'input', header: t('activity:columns.inputTokens'), render: (r) => formatCount(r.inputTokens) },
    { key: 'output', header: t('activity:columns.outputTokens'), render: (r) => formatCount(r.outputTokens) },
    { key: 'cost', header: t('activity:columns.cost'), render: (r) => formatUsd(r.costUsd) },
  ];
  const ledgerColumns: Column<LedgerEntry>[] = [
    { key: 'time', header: t('activity:columns.time'), sortKey: 'createdAt', render: (e) => <RelativeTime value={e.createdAt} /> },
    { key: 'job', header: t('activity:columns.job'), render: (e) => (e.jobId ? <JobLink id={e.jobId}>{t('activity:jobNumber', { id: e.jobId })}</JobLink> : '—') },
    { key: 'task', header: t('activity:columns.task'), sortKey: 'task', primary: true, render: (e) => t(`activity:ledger.task.${e.task}`, { defaultValue: e.task }) },
    {
      key: 'model',
      header: t('activity:columns.providerModel'),
      sortKey: 'model',
      render: (e) => (
        <Text span size="sm">
          {t(`enums:provider.${e.provider}`, { defaultValue: e.provider })} / <span className={classes.mono}>{e.model}</span>
        </Text>
      ),
    },
    { key: 'input', header: t('activity:columns.inputTokens'), render: (e) => formatCount(e.inputTokens) },
    { key: 'output', header: t('activity:columns.outputTokens'), render: (e) => formatCount(e.outputTokens) },
    { key: 'cached', header: t('activity:columns.cachedTokens'), lowPriority: true, render: (e) => formatCount(e.cachedInputTokens) },
    { key: 'cacheWrite', header: t('activity:columns.cacheWriteTokens'), lowPriority: true, render: (e) => formatCount(e.cacheWriteTokens) },
    { key: 'audio', header: t('activity:columns.audio'), lowPriority: true, render: (e) => (e.audioMs ? formatDuration(e.audioMs) : '—') },
    { key: 'cost', header: t('activity:columns.cost'), sortKey: 'costUsd', render: (e) => <Cost value={e.costUsd} /> },
  ];

  const hidden = useCardHidden(ledgerColumns);
  const ranged = Boolean(since || until);
  return (
    <ActivityPage
      pageId="activity-costs"
      title={t('activity:costs.title')}
      onRefresh={() => {
        void summary.refetch();
        void ledger.refetch();
      }}
      refreshing={(summary.isFetching && !summary.isLoading) || (ledger.isFetching && !ledger.isLoading)}
      costStrip={false}
    >
      <Stack gap="xl">
        {summary.error ? (
          <ErrorState error={summary.error} onRetry={() => void summary.refetch()} section />
        ) : !summary.data ? (
          <LoadingState variant="detail" />
        ) : (
          <Stack gap="lg">
            <SummaryCards summary={summary.data} />
            {summary.data.unknownPriceCalls > 0 && (
              <Alert variant="light" icon={<IconAlertTriangle size={18} />} styles={alertStyles('warning')} title={t('activity:costs.unknownPrice.title')}>
                <Text size="sm">{t('activity:costs.unknownPrice.body', { count: summary.data.unknownPriceCalls })}</Text>
                <Anchor component={Link} to="/settings/translation#price-table" size="sm" underline="always" fw={600} c="var(--parlarr-text)">
                  {t('activity:costs.unknownPrice.link')}
                </Anchor>
              </Alert>
            )}
            <Stack gap="sm">
              <Title order={2}>{t('activity:costs.byModel')}</Title>
              <DataTable
                caption={t('activity:costs.byModel')}
                columns={modelColumns}
                rows={byModel}
                rowKey={(r) => `${r.provider}/${r.model}`}
                empty={<Text size="sm" c="var(--parlarr-text-secondary)">{t('activity:costs.byModelEmpty')}</Text>}
              />
            </Stack>
          </Stack>
        )}
        <Stack gap="sm">
          <Group justify="space-between" align="flex-end" wrap="wrap" gap="sm">
            <Title order={2}>{t('activity:costs.ledger')}</Title>
            <Group gap="sm" wrap="wrap">
              <TextInput
                type="date"
                size="xs"
                label={t('activity:filters.from')}
                value={since}
                max={until || undefined}
                onChange={(e) => list.update({ since: e.currentTarget.value })}
              />
              <TextInput
                type="date"
                size="xs"
                label={t('activity:filters.to')}
                value={until}
                min={since || undefined}
                onChange={(e) => list.update({ until: e.currentTarget.value })}
              />
            </Group>
          </Group>
          <DataTable
            caption={t('activity:costs.ledger')}
            columns={ledgerColumns}
        hiddenColumns={hidden}
            rows={ledger.data?.records}
            rowKey={(e) => e.id}
            loading={ledger.isLoading}
            error={ledger.error}
            onRetry={() => void ledger.refetch()}
            sort={list.sort}
            onSort={list.onSort}
            paging={list.paging(ledger.data?.totalRecords ?? 0)}
            empty={
              <EmptyState
                icon={IconReceipt}
                title={t(ranged ? 'activity:costs.ledgerEmptyFiltered.title' : 'activity:costs.ledgerEmpty.title')}
                description={t(ranged ? 'activity:costs.ledgerEmptyFiltered.body' : 'activity:costs.ledgerEmpty.body')}
                action={ranged ? { label: t('common:actions.clearFilters'), onClick: list.clear } : undefined}
              />
            }
          />
        </Stack>
      </Stack>
    </ActivityPage>
  );
}
