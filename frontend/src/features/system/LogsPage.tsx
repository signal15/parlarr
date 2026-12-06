import { ActionIcon, Anchor, Badge, Group, Select, Switch, Tabs, Text, TextInput, Tooltip, UnstyledButton } from '@mantine/core';
import { useDebouncedValue } from '@mantine/hooks';
import {
  IconAlertCircle,
  IconAlertTriangle,
  IconBug,
  IconChevronDown,
  IconChevronRight,
  IconDownload,
  IconFileText,
  IconInfoCircle,
  IconRefresh,
  IconSearch,
  IconX,
  type Icon,
} from '@tabler/icons-react';
import { keepPreviousData, useQuery, useQueryClient } from '@tanstack/react-query';
import { useEffect, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { useSearchParams } from 'react-router';
import { api, mediaUrl } from '../../api/client';
import { keys } from '../../api/keys';
import { CopyButtonIcon } from '../../components/CopyField';
import { DataTable, type Column } from '../../components/DataTable';
import { EmptyState } from '../../components/EmptyState';
import { Page } from '../../components/Page';
import { PageToolbar } from '../../components/PageToolbar';
import { RelativeTime } from '../../components/RelativeTime';
import { formatPattern } from '../../lib/dates';
import { formatBytes } from '../../lib/format';
import { useJobParam } from '../../lib/jobParam';
import { useUiSettings } from '../../lib/uiSettings';
import { toneStyle } from '../../theme/tone';
import type { ToneToken } from '../../theme/tokens';
import type { LogEntry, LogFile, LogPage } from './api';
import { useRowActionSize } from './parts';
import classes from './system.module.css';

export const AUTO_REFRESH_MS = 10_000;
const LEVELS = ['debug', 'info', 'warning', 'error'] as const;
const LEVEL_STYLE: Record<string, { tone: ToneToken; icon: Icon }> = {
  debug: { tone: 'neutral', icon: IconBug },
  info: { tone: 'info', icon: IconInfoCircle },
  warning: { tone: 'warning', icon: IconAlertTriangle },
  error: { tone: 'danger', icon: IconAlertCircle },
  critical: { tone: 'danger', icon: IconAlertCircle },
};

function LevelBadge({ level }: { level: string }) {
  const { t } = useTranslation();
  const { tone, icon: LevelIcon } = LEVEL_STYLE[level] ?? LEVEL_STYLE.info;
  return (
    <Badge size="sm" radius="sm" variant="light" tt="none" fw={500} h={18} px={6} style={toneStyle(tone)} leftSection={<LevelIcon size={12} aria-hidden />}>
      {t(`system:logs.levels.${level}`, { defaultValue: level })}
    </Badge>
  );
}

/** Log time with seconds, in the user's short date and time formats. */
function useLogTime() {
  const ui = useUiSettings();
  return (value: string) => {
    const time = new Intl.DateTimeFormat('en-US', {
      hour: ui.timeFormat === '12h' ? 'numeric' : '2-digit',
      minute: '2-digit',
      second: '2-digit',
      hourCycle: ui.timeFormat === '12h' ? 'h12' : 'h23',
    }).format(new Date(value));
    return `${formatPattern(value, ui.shortDateFormat)} ${time}`;
  };
}

function MessageCell({ entry, open, onToggle }: { entry: LogEntry; open: boolean; onToggle: () => void }) {
  const { t } = useTranslation();
  const [, openJob] = useJobParam();
  const expandable = Boolean(entry.exception || entry.requestId || entry.jobId != null);
  if (!expandable) return <Text size="sm" style={{ overflowWrap: 'anywhere' }}>{entry.message}</Text>;
  const Chevron = open ? IconChevronDown : IconChevronRight;
  return (
    <div>
      <UnstyledButton className={classes.logMessage} onClick={onToggle} aria-expanded={open}>
        <Chevron size={14} style={{ flex: 'none', marginTop: 3 }} aria-hidden />
        <Text component="span" size="sm" lineClamp={open ? undefined : 1} style={{ overflowWrap: 'anywhere' }}>
          {entry.message}
        </Text>
      </UnstyledButton>
      {open && (
        <div className={classes.logDetails}>
          <Group gap="lg" wrap="wrap">
            {entry.jobId != null && (
              <Text size="xs">
                {t('system:logs.job')}{' '}
                <Anchor component="button" type="button" size="xs" onClick={() => openJob(entry.jobId)}>
                  #{entry.jobId}
                </Anchor>
                {entry.stage && ` · ${t('system:logs.stage', { stage: entry.stage })}`}
              </Text>
            )}
            {entry.requestId && (
              <Group gap={4} wrap="nowrap">
                <Text size="xs">{t('system:logs.requestId')}</Text>
                <span className={classes.mono}>{entry.requestId}</span>
                <CopyButtonIcon value={entry.requestId} />
              </Group>
            )}
          </Group>
          {entry.exception && <pre className={classes.exception}>{entry.exception}</pre>}
        </div>
      )}
    </div>
  );
}

function EventsTab({ autoRefresh }: { autoRefresh: boolean }) {
  const { t } = useTranslation();
  const logTime = useLogTime();
  const [params, setParams] = useSearchParams();
  const level = params.get('level') ?? '';
  const jobId = params.get('jobId') ?? '';
  const page = Number(params.get('page') ?? 1) || 1;
  const pageSize = Number(params.get('pageSize') ?? 50) || 50;
  const [searchInput, setSearchInput] = useState(params.get('search') ?? '');
  const [search] = useDebouncedValue(searchInput.trim(), 300);
  const [expanded, setExpanded] = useState<Set<string>>(new Set());

  const set = (changes: Record<string, string | number | null>) =>
    setParams(
      (current) => {
        const next = new URLSearchParams(current);
        for (const [key, value] of Object.entries(changes)) {
          if (value === null || value === '') next.delete(key);
          else next.set(key, String(value));
        }
        if (!('page' in changes)) next.delete('page');
        return next;
      },
      { replace: true },
    );

  useEffect(() => {
    if (search !== (params.get('search') ?? '')) set({ search });
    // Only the debounced value drives the URL.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [search]);

  const query = { level: level || undefined, search: search || undefined, jobId: jobId || undefined, page, pageSize };
  const logs = useQuery({
    queryKey: keys.systemLogs(query),
    queryFn: ({ signal }) => api.get<LogPage>('/system/logs', query, signal),
    placeholderData: keepPreviousData,
    refetchInterval: autoRefresh ? AUTO_REFRESH_MS : false,
  });
  const filtered = Boolean(level || search || jobId);
  const rowKey = (entry: LogEntry) => `${entry.ts}|${entry.logger}|${entry.message}`;
  const toggle = (key: string) =>
    setExpanded((current) => {
      const next = new Set(current);
      if (!next.delete(key)) next.add(key);
      return next;
    });

  const columns: Column<LogEntry>[] = [
    {
      key: 'time',
      header: t('system:logs.columns.time'),
      width: 170,
      render: (e) => (
        <time dateTime={e.ts} style={{ whiteSpace: 'nowrap', fontVariantNumeric: 'tabular-nums' }}>
          {logTime(e.ts)}
        </time>
      ),
    },
    { key: 'level', header: t('system:logs.columns.level'), width: 100, render: (e) => <LevelBadge level={e.level} /> },
    {
      key: 'logger',
      header: t('system:logs.columns.logger'),
      lowPriority: true,
      width: 220,
      render: (e) => <span className={classes.mono}>{e.logger}</span>,
    },
    {
      key: 'message',
      header: t('system:logs.columns.message'),
      primary: true,
      render: (e) => <MessageCell entry={e} open={expanded.has(rowKey(e))} onToggle={() => toggle(rowKey(e))} />,
    },
  ];

  return (
    <>
      <Group gap="sm" mb="md" wrap="wrap" align="flex-end">
        <Select
          size="xs"
          w={150}
          label={t('system:logs.minLevel')}
          data={LEVELS.map((value) => ({ value, label: t(`system:logs.levels.${value}`) }))}
          value={level || null}
          placeholder={t('system:logs.allLevels')}
          onChange={(value) => set({ level: value })}
          clearable
        />
        <TextInput
          size="xs"
          w={{ base: '100%', xs: 260 }}
          label={t('system:logs.search')}
          leftSection={<IconSearch size={14} />}
          value={searchInput}
          onChange={(e) => setSearchInput(e.currentTarget.value)}
          placeholder={t('system:logs.searchPlaceholder')}
        />
        <TextInput
          size="xs"
          w={110}
          label={t('system:logs.jobId')}
          inputMode="numeric"
          value={jobId}
          onChange={(e) => set({ jobId: e.currentTarget.value.replace(/\D/g, '') })}
          rightSection={
            jobId ? (
              <ActionIcon size="sm" variant="subtle" color="gray" aria-label={t('system:logs.clearJob')} onClick={() => set({ jobId: null })}>
                <IconX size={12} />
              </ActionIcon>
            ) : null
          }
        />
      </Group>
      <div className={classes.logTable}>
        <DataTable
          caption={t('system:logs.caption')}
          columns={columns}
          rows={logs.data?.records}
          rowKey={rowKey}
          loading={logs.isPending}
          error={logs.error}
          onRetry={() => void logs.refetch()}
          paging={
            logs.data && {
              page,
              pageSize,
              totalRecords: logs.data.totalRecords,
              onPageChange: (next) => set({ page: next }),
              onPageSizeChange: (size) => set({ pageSize: size }),
            }
          }
          empty={
            filtered ? (
              <EmptyState
                icon={IconSearch}
                title={t('system:logs.noMatchTitle')}
                description={t('system:logs.noMatchBody')}
                action={{
                  label: t('common:actions.clearFilters'),
                  onClick: () => {
                    setSearchInput('');
                    set({ level: null, search: null, jobId: null });
                  },
                }}
              />
            ) : (
              <EmptyState icon={IconFileText} title={t('system:logs.emptyTitle')} description={t('system:logs.emptyBody')} />
            )
          }
        />
      </div>
    </>
  );
}

function FilesTab() {
  const { t } = useTranslation();
  const actionSize = useRowActionSize();
  const files = useQuery({
    queryKey: keys.systemLogFiles(),
    queryFn: ({ signal }) => api.get<LogFile[]>('/system/logs/files', undefined, signal),
  });
  const columns: Column<LogFile>[] = [
    { key: 'name', header: t('system:logs.columns.file'), primary: true, render: (f) => <span className={classes.mono}>{f.name}</span> },
    { key: 'size', header: t('system:logs.columns.size'), render: (f) => formatBytes(f.size) },
    { key: 'modified', header: t('system:logs.columns.modified'), render: (f) => <RelativeTime value={f.modifiedAt} /> },
    {
      key: 'download',
      header: t('common:table.rowActions'),
      width: 72,
      render: (f) => (
        <Tooltip label={t('system:download')}>
          <ActionIcon
            component="a"
            href={mediaUrl(`/system/logs/files/${encodeURIComponent(f.name)}`)}
            download={f.name}
            variant="subtle"
            color="gray"
            size={actionSize}
            aria-label={t('system:downloadOf', { name: f.name })}
          >
            <IconDownload size={18} />
          </ActionIcon>
        </Tooltip>
      ),
    },
  ];
  return (
    <DataTable
      caption={t('system:logs.filesCaption')}
      columns={columns}
      rows={files.data}
      rowKey={(f) => f.name}
      loading={files.isPending}
      error={files.error}
      onRetry={() => void files.refetch()}
      empty={<EmptyState icon={IconFileText} title={t('system:logs.noFilesTitle')} description={t('system:logs.noFilesBody')} />}
    />
  );
}

/** System → Logs (03-ui.md §5.12): events with filters and polling tail, and log file downloads. */
export function LogsPage() {
  const { t } = useTranslation();
  const [params, setParams] = useSearchParams();
  const tab = params.get('tab') === 'files' ? 'files' : 'events';
  const [autoRefresh, setAutoRefresh] = useState(false);
  const queryClient = useQueryClient();
  // The two-element prefix of keys.systemLogs reaches every page and filter of the viewer.
  const refresh = () =>
    void queryClient.invalidateQueries({ queryKey: tab === 'files' ? keys.systemLogFiles() : keys.systemLogs({}).slice(0, 2) });
  const toolbar = (
    <PageToolbar actions={[{ key: 'refresh', label: t('system:refresh'), icon: IconRefresh, onClick: refresh }]}>
      {tab === 'events' && (
        <Switch
          size="sm"
          label={t('system:logs.autoRefresh')}
          checked={autoRefresh}
          onChange={(e) => setAutoRefresh(e.currentTarget.checked)}
        />
      )}
    </PageToolbar>
  );
  return (
    <Page pageId="system-logs" title={t('nav:items.logs')} toolbar={toolbar}>
      <Tabs
        value={tab}
        onChange={(value) => setParams(value === 'files' ? { tab: 'files' } : {}, { replace: true })}
        keepMounted={false}
      >
        <Tabs.List mb="md">
          <Tabs.Tab value="events">{t('system:logs.events')}</Tabs.Tab>
          <Tabs.Tab value="files">{t('system:logs.files')}</Tabs.Tab>
        </Tabs.List>
        <Tabs.Panel value="events">
          <EventsTab autoRefresh={autoRefresh} />
        </Tabs.Panel>
        <Tabs.Panel value="files">
          <FilesTab />
        </Tabs.Panel>
      </Tabs>
    </Page>
  );
}
