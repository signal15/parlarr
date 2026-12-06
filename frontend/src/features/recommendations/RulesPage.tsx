import { Badge, Group, Stack, Switch, Text } from '@mantine/core';
import { notifications } from '@mantine/notifications';
import { IconEdit, IconPlayerPlay, IconPlus, IconRefresh, IconRobot, IconTrash } from '@tabler/icons-react';
import { useMutation, useQueryClient } from '@tanstack/react-query';
import { useState } from 'react';
import { useTranslation } from 'react-i18next';
import { useSearchParams } from 'react-router';
import { api } from '../../api/client';
import { keys } from '../../api/keys';
import { ConfirmModal } from '../../components/ConfirmModal';
import { DataTable, type Column } from '../../components/DataTable';
import { EmptyState } from '../../components/EmptyState';
import { Page } from '../../components/Page';
import { PageToolbar } from '../../components/PageToolbar';
import { RelativeTime } from '../../components/RelativeTime';
import { formatUsd } from '../../lib/format';
import { trackJob } from '../activity/data';
import { useLibraryConnections, useRules, type JobRef, type RuleResource } from './data';
import { RuleEditor, ruleBody } from './RuleEditor';

/** Auto-generate rules (03-ui.md §5.9): table, inline enable switch, editor, run now, delete. */
export function RulesPage() {
  const { t } = useTranslation();
  const queryClient = useQueryClient();
  const [, setSearch] = useSearchParams();
  const rules = useRules();
  const connections = useLibraryConnections();
  const [editing, setEditing] = useState<RuleResource | 'new' | null>(null);
  const [deleting, setDeleting] = useState<RuleResource | null>(null);
  const invalidate = () => void queryClient.invalidateQueries({ queryKey: keys.rules() });

  const toggle = useMutation({
    mutationFn: (rule: RuleResource) => api.put<RuleResource>(`/rules/${rule.id}`, { ...ruleBody(rule), enabled: !rule.enabled }),
    onSuccess: invalidate,
    onError: (error) => notifications.show({ color: 'red', title: t('recommendations:rules.toggleFailed'), message: error.message }),
  });
  const run = useMutation({
    mutationFn: (rule: RuleResource) => api.post<JobRef>(`/rules/${rule.id}/run`),
    onSuccess: (ref) => {
      trackJob(ref.id);
      notifications.show({
        title: t(ref.created ? 'recommendations:rules.run.queued' : 'recommendations:rules.run.already'),
        message: t('recommendations:generate.openJob'),
        style: { cursor: 'pointer' },
        onClick: () =>
          setSearch((current) => {
            const next = new URLSearchParams(current);
            next.set('job', String(ref.id));
            return next;
          }),
      });
      invalidate();
    },
    onError: (error) => notifications.show({ color: 'red', title: t('recommendations:rules.run.failed'), message: error.message }),
  });
  const remove = useMutation({
    mutationFn: (rule: RuleResource) => api.delete<null>(`/rules/${rule.id}`),
    onSuccess: (_, rule) => {
      notifications.show({ title: t('recommendations:rules.delete.done'), message: rule.name });
      setDeleting(null);
      invalidate();
    },
    onError: (error) => notifications.show({ color: 'red', title: t('recommendations:rules.delete.title'), message: error.message }),
  });

  const connectionName = (id: number) => connections.data?.find((c) => c.id === id)?.name ?? `#${id}`;
  const filters = (rule: RuleResource) => {
    const parts = [
      rule.connectionIds?.length ? t('recommendations:rules.filterParts.connections', { value: rule.connectionIds.map(connectionName).join(', ') }) : null,
      rule.languages?.length ? t('recommendations:rules.filterParts.languages', { value: rule.languages.join(', ') }) : null,
      rule.tags?.length ? t('recommendations:rules.filterParts.tags', { value: rule.tags.join(', ') }) : null,
      rule.qualityProfiles?.length ? t('recommendations:rules.filterParts.qualityProfiles', { value: rule.qualityProfiles.join(', ') }) : null,
    ].filter((part): part is string => part !== null);
    return parts.length ? (
      <Stack gap={0}>
        {parts.map((part) => (
          <Text key={part} size="xs">
            {part}
          </Text>
        ))}
      </Stack>
    ) : (
      <Text size="xs" c="var(--parlarr-text-secondary)">
        {t('recommendations:rules.any')}
      </Text>
    );
  };

  const columns: Column<RuleResource>[] = [
    {
      key: 'name',
      header: t('recommendations:rules.columns.name'),
      primary: true,
      render: (rule) => (
        <Text span fw={600} size="sm">
          {rule.name}
        </Text>
      ),
    },
    {
      key: 'enabled',
      header: t('recommendations:rules.columns.enabled'),
      width: 90,
      render: (rule) => (
        <Switch
          size="sm"
          checked={rule.enabled}
          disabled={toggle.isPending}
          onChange={() => toggle.mutate(rule)}
          aria-label={t('recommendations:rules.enable', { name: rule.name })}
        />
      ),
    },
    {
      key: 'triggers',
      header: t('recommendations:rules.columns.triggers'),
      render: (rule) => (
        <Group gap={4}>
          {rule.onImport && <Trigger label={t('recommendations:rules.triggers.onImport')} />}
          {rule.scheduled && <Trigger label={t('recommendations:rules.triggers.scheduled')} />}
        </Group>
      ),
    },
    {
      key: 'kinds',
      header: t('recommendations:rules.columns.kinds'),
      render: (rule) => rule.kinds.map((kind) => t(`recommendations:filters.kinds.${kind}`)).join(', '),
    },
    { key: 'filters', header: t('recommendations:rules.columns.filters'), render: filters },
    {
      key: 'scope',
      header: t('recommendations:rules.columns.scope'),
      render: (rule) => (rule.kinds.includes('series') ? t(`recommendations:rules.scope.${rule.episodeScope ?? 'new_only'}`) : '—'),
    },
    {
      key: 'layout',
      header: t('recommendations:rules.columns.layout'),
      lowPriority: true,
      render: (rule) => t(`recommendations:rules.layout.${rule.layout ?? 'default'}`),
    },
    {
      key: 'limits',
      header: t('recommendations:rules.columns.limits'),
      render: (rule) => (
        <Stack gap={0}>
          <Text size="xs">
            {rule.maxCostUsdPerItem == null
              ? t('recommendations:rules.limits.noPerItem')
              : t('recommendations:rules.limits.perItem', { cost: formatUsd(rule.maxCostUsdPerItem) })}
          </Text>
          <Text size="xs" c="var(--parlarr-text-secondary)">
            {t('recommendations:rules.limits.perRun', { count: rule.maxItemsPerRun ?? 20 })}
          </Text>
        </Stack>
      ),
    },
    {
      key: 'lastRun',
      header: t('recommendations:rules.columns.lastRun'),
      lowPriority: true,
      render: (rule) => (rule.lastRunAt ? <RelativeTime value={rule.lastRunAt} /> : t('recommendations:rules.never')),
    },
  ];

  return (
    <Page
      pageId="recommendations-rules"
      title={t('recommendations:titles.rules')}
      toolbar={
        <PageToolbar
          refreshing={rules.isFetching && !rules.isLoading}
          actions={[
            { key: 'add', label: t('recommendations:toolbar.addRule'), icon: IconPlus, onClick: () => setEditing('new') },
            { key: 'refresh', label: t('recommendations:toolbar.refresh'), icon: IconRefresh, onClick: () => void rules.refetch() },
          ]}
        />
      }
    >
      <DataTable
        caption={t('recommendations:rules.caption')}
        columns={columns}
        rows={rules.data}
        rowKey={(rule) => rule.id}
        loading={rules.isLoading}
        error={rules.error}
        onRetry={() => void rules.refetch()}
        rowActions={[
          { key: 'edit', label: t('recommendations:rules.actions.edit'), icon: IconEdit, onClick: (rule) => setEditing(rule) },
          { key: 'run', label: t('recommendations:rules.actions.run'), icon: IconPlayerPlay, onClick: (rule) => run.mutate(rule) },
          { key: 'delete', label: t('recommendations:rules.actions.delete'), icon: IconTrash, danger: true, onClick: (rule) => setDeleting(rule) },
        ]}
        empty={
          <EmptyState
            icon={IconRobot}
            title={t('recommendations:rules.empty.title')}
            description={t('recommendations:rules.empty.body')}
            action={{ label: t('recommendations:rules.empty.action'), onClick: () => setEditing('new') }}
          />
        }
      />
      {editing && <RuleEditor rule={editing === 'new' ? null : editing} onClose={() => setEditing(null)} />}
      <ConfirmModal
        opened={deleting !== null}
        title={t('recommendations:rules.delete.title')}
        message={t('recommendations:rules.delete.message', { name: deleting?.name ?? '' })}
        confirmLabel={t('recommendations:rules.delete.confirm')}
        danger
        loading={remove.isPending}
        onConfirm={() => deleting && remove.mutate(deleting)}
        onClose={() => setDeleting(null)}
      />
    </Page>
  );
}

function Trigger({ label }: { label: string }) {
  return (
    <Badge
      size="sm"
      radius="sm"
      variant="light"
      tt="none"
      fw={500}
      h={18}
      px={6}
      style={{ flexShrink: 0, color: 'var(--parlarr-accent)', background: 'var(--parlarr-bg-selected)' }}
      styles={{ label: { overflow: 'visible' } }}
    >
      {label}
    </Badge>
  );
}
